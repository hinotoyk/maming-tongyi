"""官网越洋排位表 vs 新闻站公告：逐场对照（v2）。

输入：
    cache/_probe_sim/simulcast_entries.json   官网 CMS 采集（本仓库）
    cache/races.csv + cache/entries.csv       新闻站已入库的解析产物
    cache/_new_tables_probe.json              已发现但尚未入库的新公告（探索产物）
输出：
    cache/_probe_sim/compare.csv              逐场明细
    cache/_probe_sim/by_meeting.csv           按赛马日汇总

匹配三档：
    1) 精确：(赛期, 组, 场) 命中新闻侧记录；
    2) 马名：新闻侧 race_date/session 缺失时（S3 的 no-race-date），按马名重合 ≥60% 反查；
    3) 未命中：记为仅官网有。
"""
from __future__ import annotations

import csv
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
SIM = ROOT / "cache/_probe_sim/simulcast_entries.json"
NEW = ROOT / "cache/_new_tables_probe.json"
OUT1 = ROOT / "cache/_probe_sim/compare.csv"
OUT2 = ROOT / "cache/_probe_sim/by_meeting.csv"

CN = "零一二三四五六七八九十"
CN_D = {"○": "0", "零": "0", "一": "1", "二": "2", "三": "3", "四": "4",
        "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}


def cn_val(t: str) -> int:
    """一 / 十 / 十一 / 二十八 -> int"""
    if t == "十":
        return 10
    if t.startswith("十"):
        return 10 + CN.index(t[1])
    if "十" in t:
        a, b = t.split("十")
        return CN.index(a) * 10 + (CN.index(b) if b else 0)
    return CN.index(t)


def parse_session(s: str) -> tuple[int, int] | None:
    m = re.search(r"第([一二三四五六七八九十]+)組\s*第([一二三四五六七八九十]+)場", s or "")
    return (cn_val(m.group(1)), cn_val(m.group(2))) if m else None


def parse_cn_date(s: str) -> str | None:
    m = re.search(r"([○零一二三四五六七八九]{4})年([一二三四五六七八九十]+)月([一二三四五六七八九十]+)日", s or "")
    if not m:
        return None
    y = "".join(CN_D[c] for c in m.group(1))
    return f"{y}-{cn_val(m.group(2)):02d}-{cn_val(m.group(3)):02d}"


def load_news():
    """返回 [{date, group, race_no, uid, n, names, src}]。"""
    races = list(csv.DictReader(open(ROOT / "cache/races.csv", encoding="utf-8-sig")))
    ents = list(csv.DictReader(open(ROOT / "cache/entries.csv", encoding="utf-8-sig")))
    names: dict[str, set[str]] = {}
    for e in ents:
        if e.get("horse_en"):
            names.setdefault(e["race_uid"], set()).add(e["horse_en"].strip().lower())

    out = []
    for r in races:
        gsn = parse_session(r.get("session", ""))
        out.append({
            "date": r.get("race_date") or "",
            "group": gsn[0] if gsn else None,
            "race_no": gsn[1] if gsn else None,
            "uid": r["race_uid"],
            "n": int(r.get("entries_count") or len(names.get(r["race_uid"], []))),
            "names": names.get(r["race_uid"], set()),
            "src": "已入库",
            "announce": r.get("announce_date", ""),
        })

    # 新公告（未入库）：只有 场次/日期/行数，没有马名
    if NEW.exists():
        for a in json.loads(NEW.read_text(encoding="utf-8")):
            for t in a.get("detail", []):
                gsn = parse_session(t.get("info", ""))
                d = parse_cn_date(t.get("info", ""))
                if not gsn or not d:
                    continue
                out.append({"date": d, "group": gsn[0], "race_no": gsn[1], "uid": a["uid"],
                            "n": int(t.get("rows") or 0), "names": set(),
                            "src": "新公告未入库", "announce": ""})
    return out


def main() -> int:
    sim = json.loads(SIM.read_text(encoding="utf-8"))
    news = load_news()

    exact: dict[tuple[str, int, int], dict] = {}
    loose: list[dict] = []
    for r in news:
        if r["date"] and r["group"]:
            exact.setdefault((r["date"], r["group"], r["race_no"]), r)
        else:
            loose.append(r)

    used: set[str] = set()
    rows = []
    for s in sim:
        key = (s["date"], s["group"], s["race_no"])
        off_names = {(x["name_en"] or "").strip().lower() for x in s["rows"]}
        hit, how = exact.get(key), "赛期+场次"
        if hit is None and off_names:
            best, score = None, 0.0
            for r in loose:
                if not r["names"] or r["uid"] in used:
                    continue
                ov = len(off_names & r["names"]) / max(len(off_names), 1)
                if ov > score:
                    best, score = r, ov
            if best is not None and score >= 0.6:
                hit, how = best, f"马名重合{score:.0%}"
        if hit:
            used.add(hit["uid"])
            inter = len(off_names & hit["names"]) if hit["names"] else None
            rows.append(dict(date=s["date"], group=s["group"], race_no=s["race_no"],
                             official=s["entries_count"], news=hit["n"],
                             diff=s["entries_count"] - hit["n"],
                             matched_by=how, news_src=hit["src"],
                             news_uid=hit["uid"],
                             overlap=(f"{inter / max(len(off_names), 1):.0%}"
                                      if inter is not None else "无马名可比"),
                             status="双方都有"))
        else:
            rows.append(dict(date=s["date"], group=s["group"], race_no=s["race_no"],
                             official=s["entries_count"], news=0, diff=s["entries_count"],
                             matched_by="", news_src="", news_uid="",
                             overlap="", status="仅官网有"))

    OUT1.parent.mkdir(parents=True, exist_ok=True)
    with OUT1.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # 按赛马日汇总
    agg: dict[tuple[str, int], dict] = {}
    for r in rows:
        a = agg.setdefault((r["date"], r["group"]),
                           dict(date=r["date"], group=r["group"], races=0, off=0, nws=0, hit=0))
        a["races"] += 1
        a["off"] += r["official"]
        a["nws"] += r["news"]
        a["hit"] += 1 if r["news"] else 0
    with OUT2.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["date", "group", "races", "hit", "off", "nws"])
        w.writeheader()
        for a in sorted(agg.values(), key=lambda x: (x["date"], x["group"])):
            w.writerow(a)

    both = [r for r in rows if r["news"]]
    miss = [r for r in rows if not r["news"]]
    print(f"官网场次 {len(rows)}：新闻命中 {len(both)}，仅官网 {len(miss)}")
    print(f"官网行数 {sum(r['official'] for r in rows)} / 新闻行数 {sum(r['news'] for r in both)}")
    over = [r for r in both if r["diff"] > 0]
    print(f"行数一致 {len(both) - len(over)} 场；官网多出 {len(over)} 场"
          f"（多 {sum(r['diff'] for r in over)} 行）")
    under = [r for r in both if r["diff"] < 0]
    print(f"官网少于新闻 {len(under)} 场: "
          f"{[(r['date'], r['group'], r['race_no'], r['diff']) for r in under]}")
    print("\n== 仅官网有的场次 ==")
    for r in miss:
        print(f"  {r['date']} S{r['group']} R{r['race_no']:<2} {r['official']:>2} 匹")
    print("\n== 按赛马日 ==")
    for a in sorted(agg.values(), key=lambda x: (x["date"], x["group"])):
        print(f"  {a['date']} S{a['group']}  场次 {a['hit']}/{a['races']}  "
              f"行 {a['off']}/{a['nws']}")
    print(f"\n明细 -> {OUT1.relative_to(ROOT)}, {OUT2.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
