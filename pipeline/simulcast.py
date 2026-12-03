# -*- coding: utf-8 -*-
"""S0b · 越洋（Simulcast）出赛马匹表：官方 CMS 采集。

**为什么不去 QIDS**：`info.cld.hkjc.com/graphql/base/` 的 `raceMeetingProfile(date, venueCode)`
只服务「当天」会议，对历史/未来日期一律返回空数组；`localSim=SIM` 的 `commonMeetings` 也是空
——越洋赛事根本不在 QIDS 里。真正的出口是站点内容 CMS（Sitecore Search）：

    POST https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey=...
    /sitecore/content/Sites/JCRW/Meetings/Simulcast/{season}/{YYYYMMDD_Sn}/Races/{..._Rn}/Entries

`Entries` 节点的 `entries` 字段是一段 TSV：英文原名 / 香港译名 / 練馬師英文 / 練馬師中文。
没有马号、档位、负磅、骑师——这些只有新闻站 docx 表有，两边互补，见 docs/SOURCES.md。
用法：
    python pipeline/simulcast.py --from 2026-11-01 --to 2026-11-30   # 区间回补
    python pipeline/simulcast.py --day 2026-12-06                     # 单日
    python pipeline/simulcast.py --day 2026-12-06 --ahead 14          # 顺带刷新未来 14 天

产物：data-src/simulcast_entries.csv（入库，按「赛期+组+场」整块覆盖，幂等）
     内容未变的块整块沿用旧行，`captured_at` 不跟着每次刷新往前跳——否则前瞻窗口内
     的场次每天都会产生一份「只有时间戳变化」的 diff。
"""
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import re
import sys
from datetime import date, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard  # noqa: E402

DATA_SRC = ROOT / "data-src"
OUT = DATA_SRC / "simulcast_entries.csv"
FIELDS = ["race_date", "group", "race_no", "seq", "name_en", "name_ch",
          "trainer_en", "trainer_ch", "origin", "meeting", "captured_at"]

KEY = "%7bCF83F525-0B06-44FE-B643-3258BCDA089A%7d"
CMS = f"https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey={KEY}"
SITE = "/sitecore/content/Sites/JCRW/Meetings/Simulcast"
# 站点要求的同源头；不是伪装，是 CMS 的 CORS/来源校验
HDR = {"Origin": "https://racing.hkjc.com", "Referer": "https://racing.hkjc.com/"}

Q_LIST = """query($p:String!,$l:String!){ item(path:$p, language:$l){
  children{ name displayName hasChildren } } }"""

Q_ENTRIES = """query($p:String!,$l:String!){ item(path:$p, language:$l){
  name displayName
  kids: children {
    name template{name}
    ... on Entries { entries { value } }
  } } }"""


def season_of(d: date) -> str:
    """2026-10-03 -> 26_27（HKJC 马季 7 月起算）。"""
    y = d.year if d.month >= 7 else d.year - 1
    return f"{str(y)[2:]}_{str(y + 1)[2:]}"


def cms(g: Guard, query: str, path: str, lang: str = "zh-HK"):
    for _ in range(3):
        r = g.post(CMS, json_body={"query": query, "variables": {"p": path, "l": lang}},
                   headers=HDR, timeout=60)
        if r.outcome != "net":
            break
    try:
        return (json.loads(r.text).get("data") or {}).get("item")
    except Exception:  # noqa: BLE001 - 非 JSON 多半是被拦，按空处理并留日志
        print(f"    ! {path}: {r.status} {r.text[:100]!r}", flush=True)
        return None


def children(g: Guard, path: str) -> list[dict]:
    it = cms(g, Q_LIST, path)
    return [c for c in (it.get("children") or []) if c] if it else []


def parse_tsv(raw: str) -> list[dict]:
    rows = []
    for line in (raw or "").splitlines():
        cols = [c.strip() for c in line.split("\t")]
        if len(cols) < 2 or not cols[0] or cols[0].startswith("馬名"):
            continue
        en = cols[0]
        m = re.search(r"\(([A-Za-z]{2,4})\)\s*$", en)
        rows.append({
            "seq": len(rows) + 1,
            "name_en": re.sub(r"\s*\([A-Za-z]{2,4}\)\s*$", "", en).strip(),
            "name_ch": cols[1] if len(cols) > 1 else "",
            "trainer_en": cols[2] if len(cols) > 2 else "",
            "trainer_ch": cols[3] if len(cols) > 3 else "",
            "origin": (m.group(1).upper() if m else ""),
        })
    return rows


def collect_meeting(g: Guard, season: str, name: str) -> list[dict]:
    """一个会议 → 每场一行块（race_date/group/race_no + 名单行）。"""
    rpath = f"{SITE}/{season}/{name}/Races"
    gm = re.search(r"(\d{8})(?:_S?(\d+))?$", name)
    if not gm:
        return []
    d8, group = gm.group(1), int(gm.group(2) or 1)
    iso = f"{d8[:4]}-{d8[4:6]}-{d8[6:]}"
    out = []
    for rc in children(g, rpath):
        rn = re.search(r"_R(\d+)$", rc["name"])
        if not rn:
            continue
        node = cms(g, Q_ENTRIES, f"{rpath}/{rc['name']}")
        kids = [k for k in (node.get("kids") or []) if k] if node else []
        ent = next((k for k in kids if (k.get("template") or {}).get("name") == "Entries"), None)
        rows = parse_tsv((ent or {}).get("entries", {}).get("value") if ent else "")
        if not rows:
            continue
        out.append({"date": iso, "group": group, "race_no": int(rn.group(1)),
                    "meeting": name, "rows": rows})
    return out


def load_existing() -> dict[tuple[str, int, int], list[dict]]:
    if not OUT.exists():
        return {}
    keep: dict[tuple[str, int, int], list[dict]] = {}
    with OUT.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            try:
                k = (r["race_date"], int(r["group"]), int(r["race_no"]))
            except (KeyError, ValueError):
                continue
            keep.setdefault(k, []).append(r)
    return keep


def write_all(blocks: dict[tuple[str, int, int], list[dict]]) -> None:
    DATA_SRC.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for k in sorted(blocks):
            w.writerows(blocks[k])


# captured_at 是「这行最后一次抓到的时间」，不是内容。它不进指纹，否则每天的前瞻刷新
# 都会把整块重写一遍、产生一份只有时间戳变化的 diff（2026-12-01/02 两次「空更新」提交
# 就是这么来的，还连带触发了一次 28k 页的站点重建）。
CONTENT_FIELDS = [f for f in FIELDS if f != "captured_at"]


def signature(block: list[dict]) -> tuple[str, ...]:
    return tuple("\x1f".join(str(r.get(f, "")) for f in CONTENT_FIELDS) for r in block)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S0b · 越洋出赛马匹表（官方 CMS）")
    ap.add_argument("--from", dest="d1", default=None, help="起始赛期 YYYY-MM-DD")
    ap.add_argument("--to", dest="d2", default=None, help="结束赛期 YYYY-MM-DD（含）")
    ap.add_argument("--day", default=None, help="只跑某一天")
    ap.add_argument("--ahead", type=int, default=0, help="额外刷新未来 N 天（默认 0）")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    a = ap.parse_args(argv)

    if a.day:
        d1 = d2 = date.fromisoformat(a.day)
    elif a.d1:
        d1 = date.fromisoformat(a.d1)
        d2 = date.fromisoformat(a.d2) if a.d2 else d1
    else:
        ap.error("需要 --day 或 --from")

    lo, hi = d1.strftime("%Y%m%d"), d2.strftime("%Y%m%d")
    seasons = sorted({season_of(d1), season_of(d2)})
    g = Guard(verbose=False)

    picked: list[tuple[str, str]] = []
    for season in seasons:
        names = [c["name"] for c in children(g, f"{SITE}/{season}")]
        got = [n for n in names if re.match(r"^\d{8}", n) and lo <= n[:8] <= hi]
        print(f"赛季 {season}：{len(names)} 个会议，区间内 {len(got)} 个", flush=True)
        picked += [(season, n) for n in sorted(got)]

    blocks: dict[tuple[str, int, int], list[dict]] = {}
    stamp = date.today().isoformat()
    total = 0
    for season, name in picked:
        got = collect_meeting(g, season, name)
        for b in got:
            k = (b["date"], b["group"], b["race_no"])
            blocks[k] = [dict(r, race_date=b["date"], group=b["group"], race_no=b["race_no"],
                              meeting=b["meeting"], captured_at=stamp) for r in b["rows"]]
            total += len(b["rows"])
        print(f"  {name}: {len(got)} 场", flush=True)

    if a.ahead:
        nxt = (d2 + timedelta(days=1)).strftime("%Y%m%d")
        far = (d2 + timedelta(days=a.ahead)).strftime("%Y%m%d")
        season = season_of(d2 + timedelta(days=a.ahead))
        names = [c["name"] for c in children(g, f"{SITE}/{season}")]
        fut = [n for n in names if re.match(r"^\d{8}", n) and nxt <= n[:8] <= far]
        print(f"前瞻 {a.ahead} 天（{nxt}~{far}）：{len(fut)} 个会议", flush=True)
        for name in sorted(fut):
            got = collect_meeting(g, season, name)
            for b in got:
                k = (b["date"], b["group"], b["race_no"])
                blocks[k] = [dict(r, race_date=b["date"], group=b["group"], race_no=b["race_no"],
                                  meeting=b["meeting"], captured_at=stamp) for r in b["rows"]]
                total += len(b["rows"])
            print(f"  {name}: {len(got)} 场", flush=True)

    merged = load_existing()
    added = changed = same = 0
    for k, block in blocks.items():
        old = merged.get(k)
        if old is None:
            added += 1
        elif signature(old) == signature(block):
            same += 1
            continue          # 内容没变：整块沿用旧行，captured_at 保持上次真正抓到的时间
        else:
            changed += 1
        merged[k] = block
    rows_total = sum(len(v) for v in merged.values())
    print(f"本次 {len(blocks)} 场 / {total} 行：新增 {added} · 变更 {changed} · 未变 {same}")
    print(f"合并后 {len(merged)} 场 / {rows_total} 行")
    if a.dry_run:
        print("--dry-run：未写文件")
        return 0
    if added == 0 and changed == 0 and OUT.exists():
        print("内容无变化，未写文件")
        return 0
    write_all(merged)
    print(f"→ {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
