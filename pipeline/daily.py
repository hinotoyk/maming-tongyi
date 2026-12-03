# -*- coding: utf-8 -*-
"""增量编排：两条管道各走各的日期游标，每次前进一天。

为什么是两条独立管道：新闻站公告（docx / 内联表）与官方 CMS 的越洋排位表是两套系统，
发布节奏也不同（CMS 早 3–5 天，新闻赛前 1–2 天才发），互相等只会互相拖慢。所以各自的
游标存在 `data-src/state/cursors.json`，互不影响；出问题也只回退一条。

游标语义：`last_date` = **已经处理完的最后一天**。下一次从 `last_date + 1` 开始，
一天一次。要一次补多天用 `--days N`（例如手动触发补 11-25 到 11-30）。

**只处理已经结束的 UTC 日**（`today() - 1`）：GitHub 的 cron 实测会迟到 14–21 小时，
跑的时刻常常还落在「当天」中途。此时若把窗口开到当天，当天剩下的公告就再没人抓了
（2026-12-01 实测：16:16 HKT 开跑，当天 16:28 之后 6 篇全丢，游标照样前推）。
所以窗口上限压到昨天，宁可晚一天，不可缺一天。

追平之后仍会**幂等重抓最近 `--recap` 天**：定时任务整轮没跑（GitHub 停摆、额度用尽）
时，靠这层把空洞补回来。s0 按 id 合并、s1 按窗口合并、s2 跳过已有公告，重复抓是安全的。

用法：
    python pipeline/daily.py                      # 两条管道各前进一天（默认）
    python pipeline/daily.py --pipeline news      # 只跑新闻管道
    python pipeline/daily.py --days 7             # 一次补 7 天
    python pipeline/daily.py --recap 3            # 追平后回溯重抓最近 3 天（默认 2）
    python pipeline/daily.py --date 2026-11-28    # 指定某天（不读游标，也不写游标）
    python pipeline/daily.py --fast                # 只抓解析，不跑 JBIS/建库/导出

产物：data-src/state/cursors.json（入库）、data-src/*.csv、public/data/*
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIPE = ROOT / "pipeline"
STATE = ROOT / "data-src" / "state" / "cursors.json"

DEFAULTS = {"news": "2026-11-24", "simulcast": "2026-11-30"}


def today() -> date:
    return date.today()


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("cursors.json 解析失败，按默认值重建")
    return {k: {"last_date": v, "runs": 0} for k, v in DEFAULTS.items()}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def snapshot(st: dict) -> str:
    """游标状态指纹（不含 updated_at），用来判断这一轮到底有没有推进。"""
    return json.dumps({k: v for k, v in st.items() if k != "updated_at"},
                      sort_keys=True, ensure_ascii=False)


def run(step: str, *args: str, timeout: int = 3600) -> None:
    cmd = [sys.executable, str(PIPE / step), *args]
    print(f"\n$ {' '.join(cmd[1:])}", flush=True)
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(ROOT), timeout=timeout)
    print(f"  ↳ exit={p.returncode} {time.time() - t0:.0f}s", flush=True)
    if p.returncode != 0:
        raise SystemExit(f"阶段失败：{step} exit={p.returncode}")


def pending(cursor: str, end: date, days: int) -> list[date]:
    """从游标次日起、最多 days 天，且不越过 end（end 已是「最后一个结束的日」）。"""
    start = date.fromisoformat(cursor) + timedelta(days=1)
    if start > end:
        return []
    return [start + timedelta(days=i) for i in range(min(days, (end - start).days + 1))]


def finished_day() -> date:
    """最后一个已经完整结束的 UTC 日。

    用 UTC 而不是本地时区：GH runner 是 UTC，公告的 `date` 也是站点本地时间（HKT），
    差 8 小时只会让边界更保守（多等 8 小时），不会把未结束的一天当成已结束。
    """
    return today() - timedelta(days=1)


def news_chain(fast: bool) -> None:
    run("s1_classify.py")
    run("s2_fetch_docs.py")
    run("s3_parse.py")
    run("s3b_identity.py")
    if fast:
        print("  --fast：跳过 JBIS / 建库 / 导出")
        return
    run("s4_names.py", "--jbis-limit", "60")
    run("build_db.py")
    run("s5_export.py")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="两条管道按日游标增量跑")
    ap.add_argument("--pipeline", choices=["both", "news", "simulcast"], default="both")
    ap.add_argument("--days", type=int, default=1, help="本次最多前进几天（默认 1）")
    ap.add_argument("--date", default=None, help="指定单日（不读写游标）")
    ap.add_argument("--ahead", type=int, default=21, help="CMS 管道顺带刷新未来 N 天")
    ap.add_argument("--recap", type=int, default=2,
                    help="新闻管道追平后仍回溯重抓最近 N 天（幂等，默认 2）")
    ap.add_argument("--fast", action="store_true", help="新闻管道只跑到解析，不做 JBIS/建库/导出")
    ap.add_argument("--verify", action="store_true", help="跑完执行 check_data --partial")
    a = ap.parse_args(argv)

    st = load_state()
    before = snapshot(st)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    did: list[str] = []

    if a.pipeline in ("both", "news"):
        cur = a.date or st.get("news", {}).get("last_date", DEFAULTS["news"])
        end = finished_day()
        days = [date.fromisoformat(a.date)] if a.date else pending(cur, end, a.days)
        lo = days[0] if days else None
        hi = days[-1] if days else None
        if days:
            why = "指定日" if a.date else f"{len(days)} 天"
        else:
            # 已追平：不前进游标，但把最近 --recap 天再抓一遍（s0 按 id 合并、
            # s1 按窗口合并、s2 跳过已有公告，重复抓安全），兜住定时任务整轮没跑的空洞。
            lo = end - timedelta(days=max(a.recap, 1) - 1)
            hi = end
            why = "回溯"
            print(f"新闻管道已追平：游标 {cur} ≥ 已结束的 {end}，回溯重抓 {lo}~{hi}")
        if lo and hi:
            run("s0_enumerate_all.py", "--since", lo.isoformat(),
                "--until", (hi + timedelta(days=1)).isoformat(), "--merge")
            news_chain(a.fast)
            if days and not a.date:
                st.setdefault("news", {})["last_date"] = hi.isoformat()
                st["news"]["runs"] = st["news"].get("runs", 0) + 1
                save_state(st)
            did.append(f"news {lo}~{hi}（{why}）")

    if a.pipeline in ("both", "simulcast"):
        cur = a.date or st.get("simulcast", {}).get("last_date", DEFAULTS["simulcast"])
        # 这条不用 finished_day()：CMS 是**赛前**发布（早 3–5 天），当天的会议本来就在
        # `--ahead` 窗口里；窗口宽 21 天，某天漏了下一轮的前瞻刷新会自己补上。
        days = [date.fromisoformat(a.date)] if a.date else pending(cur, today(), a.days)
        if days:
            for i, d in enumerate(days):
                extra = ["--ahead", str(a.ahead)] if i == len(days) - 1 and a.ahead else []
                run("simulcast.py", "--day", d.isoformat(), *extra, timeout=1800)
            if not a.date:
                st.setdefault("simulcast", {})["last_date"] = days[-1].isoformat()
                st["simulcast"]["runs"] = st["simulcast"].get("runs", 0) + 1
                save_state(st)
            did.append(f"simulcast {days[0]}~{days[-1]}（{len(days)} 天）")
        elif a.ahead:
            # 游标已追平：排位表是**赛前**发布的，每次仍要刷新今天起 N 天，否则越洋赛马日永远进不来
            run("simulcast.py", "--day", today().isoformat(), "--ahead", str(a.ahead), timeout=1800)
            did.append(f"simulcast 前置刷新 {today()} +{a.ahead}天")
        else:
            print(f"CMS 管道已追平：游标 {cur} = 今天 {today()}")

    if a.verify:
        print("\n== 体检（不阻断）==")
        subprocess.run([sys.executable, str(PIPE / "check_data.py"), "--partial"], cwd=str(ROOT))

    # updated_at 只在游标真动过之后才前进：否则「什么都没发生」的一轮也会改写
    # cursors.json，工作流照样提交一次、照样重建一次站点（纯噪声提交的来源之一）。
    moved = snapshot(st) != before
    st["updated_at"] = stamp
    if not a.date and moved:
        save_state(st)
    print("\n== 本轮 ==")
    for line in did or ["（无待处理日）"]:
        print("  " + line)
    print(f"游标：news={st.get('news', {}).get('last_date')} "
          f"simulcast={st.get('simulcast', {}).get('last_date')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
