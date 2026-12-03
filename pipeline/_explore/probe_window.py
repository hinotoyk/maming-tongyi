# -*- coding: utf-8 -*-
"""一次性探针：直接问 WP REST，某窗口内到底有几条公告。

用途：核对增量 pipeline 报「0 条」是真的没发，还是枚举/分类把它吞了。
全部出网走 netguard（AGENTS.md §2.9），单线程、≥2s。

用法：
    python pipeline/_explore/probe_window.py 2026-11-28 2026-12-03
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard  # noqa: E402

BASE = "https://racingnews.hkjc.com/chinese/wp-json/wp/v2/posts"
FIELDS = "_fields=id,date,link,title"


def main() -> int:
    since, until = sys.argv[1], sys.argv[2]
    url = (f"{BASE}?per_page=100&page=1&orderby=date&order=desc&{FIELDS}"
           f"&after={since}T00:00:00&before={until}T00:00:00")
    g = Guard(verbose=True)
    r = g.get(url, timeout=60)
    print(f"\nstatus={r.status} ok={r.ok}")
    print(f"x-wp-total={r.headers.get('x-wp-total')} "
          f"x-wp-totalpages={r.headers.get('x-wp-totalpages')}")
    if not r.ok:
        print(r.text[:500])
        return 1
    data = json.loads(r.text)
    print(f"本窗口 {since} ~ {until}（不含）共 {len(data)} 条")
    for p in data:
        title = p["title"]["rendered"] if isinstance(p["title"], dict) else p["title"]
        print(f"  {p['date']}  {title}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
