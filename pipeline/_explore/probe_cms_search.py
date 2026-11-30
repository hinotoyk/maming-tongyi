"""用 CMS extendedSearch 反向发现会议节点路径（不需要事先知道内容树结构）。"""
from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
from netguard import Guard  # noqa: E402

QS = {q["name"]: q["text"] for q in
      json.loads((ROOT / "cache/_probe_new/graphql_queries_all.json").read_text(encoding="utf-8"))}
KEY = "%7bCF83F525-0B06-44FE-B643-3258BCDA089A%7d"
BASE = f"https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey={KEY}"
HDR = {"Origin": "https://racing.hkjc.com", "Referer": "https://racing.hkjc.com/"}


def call(g: Guard, name: str, variables: dict, unwrap: str = "extendedSearch"):
    for i in range(4):
        r = g.post(BASE, json_body={"query": QS[name], "variables": variables}, headers=HDR, timeout=60)
        if r.outcome != "net":
            break
        time.sleep(4 * (i + 1))
    try:
        d = json.loads(r.text)
    except Exception:
        print(f"  {name}: {r.status} 非JSON {len(r.body)}B {r.text[:120]!r}")
        return None
    if d.get("errors"):
        print(f"  {name}: gql-error {json.dumps(d['errors'], ensure_ascii=False)[:200]}")
        return None
    return d.get("data") or {}


def main() -> int:
    g = Guard(verbose=False)
    roots = ["/sitecore/content", "/sitecore/content/Sites/JCRW", ""]
    for root in roots:
        print(f"== root={root!r} ==")
        data = call(g, "SearchMeetingsInDateRange", {
            "path": root, "language": "zh-HK", "fieldsEqual": None,
            "from": "2026-11-20", "to": "2026-12-10",
            "racesFolderTemplateIDs": None,
        })
        if not data:
            continue
        res = (data.get("extendedSearch") or {}).get("results") or {}
        items = [x.get("meeting") for x in (res.get("items") or []) if x.get("meeting")]
        print(f"  命中 {len(items)} 个 MeetingDate")
        for it in items[:12]:
            print(f"    {it.get('displayName'):18} {it.get('path')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
