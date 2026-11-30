# -*- coding: utf-8 -*-
"""探索 · 增量探测香港赛马会「出賽馬匹名單」新增公告。

口径与 S1 一致：标题含「出賽馬匹名單」。以 cache/all_titles.json 的最大 id 为水位，
从 WP REST API 按 id 倒序翻页，只取 id > 水位的文章，遇到水位即停。

只出网、只报告，不写 data-src/，不改任何正式产物。
用法：python pipeline/_explore/check_new_entries.py [--max-pages 20]
产物：cache/_new_entries_probe.json（可清理）
"""
from __future__ import annotations

import argparse
import html as H
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard, RiskControlStop  # noqa: E402

CACHE = ROOT / "cache"
ALL_TITLES = CACHE / "all_titles.json"
INDEX = ROOT / "data-src" / "hkjc_entries_index.csv"
OUT = CACHE / "_new_entries_probe.json"

BASE = "https://racingnews.hkjc.com/chinese/wp-json/wp/v2/posts"
FIELDS = "_fields=id,date,link,title"
KEYWORD = "出賽馬匹名單"


def clean(t: str) -> str:
    return H.unescape(re.sub(r"<[^>]+>", "", t)).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-pages", type=int, default=20)
    a = ap.parse_args()

    old = json.loads(ALL_TITLES.read_text(encoding="utf-8"))
    known_ids = {r["id"] for r in old}
    known_urls = {r["link"].replace("http://", "https://") for r in old}
    water = max(known_ids)
    print(f"水位：max id={water}  缓存 {len(old)} 篇  "
          f"{min(r['date'] for r in old)[:10]} ~ {max(r['date'] for r in old)[:10]}",
          flush=True)

    g = Guard(verbose=True)
    fresh: list[dict] = []
    hit_water = False
    pages_used = 0
    for p in range(1, a.max_pages + 1):
        url = f"{BASE}?per_page=100&page={p}&orderby=id&order=desc&{FIELDS}"
        r = g.get(url, timeout=60)
        if not r.ok:
            print(f"第 {p} 页失败：{r.outcome}/{r.signal} status={r.status}", flush=True)
            break
        pages_used = p
        try:
            data = json.loads(r.text)
        except json.JSONDecodeError:
            print(f"第 {p} 页不是 JSON，疑似限速壳页", flush=True)
            break
        if not data:
            break
        older = 0
        for it in data:
            if it["id"] <= water:
                older += 1
                continue
            fresh.append(it)
        print(f"  第 {p} 页 {len(data)} 条，其中新 {len(data) - older} 条", flush=True)
        if older:
            hit_water = True
            break

    rows = []
    for it in sorted(fresh, key=lambda x: x["id"], reverse=True):
        title = clean(it["title"]["rendered"])
        link = it["link"].replace("http://", "https://")
        rows.append({
            "id": it["id"],
            "date": it["date"][:10],
            "title": title,
            "url": link,
            "is_entries": KEYWORD in title,
            "dup_url": link in known_urls,
        })

    entries = [r for r in rows if r["is_entries"]]
    announcement_only = [r for r in rows if "宣佈" in r["title"] and not r["is_entries"]]

    print("\n" + "=" * 60)
    print(f"探测页数 {pages_used}，碰到水位：{'是' if hit_water else '否（可加大 --max-pages）'}")
    print(f"新增文章 {len(rows)} 篇" + (f"（其中 URL 已存在 {sum(r['dup_url'] for r in rows)} 条）"
                                  if any(r["dup_url"] for r in rows) else ""))
    print(f"其中「出賽馬匹名單」类：{len(entries)} 篇")
    if rows:
        print(f"日期跨度 {min(r['date'] for r in rows)} ~ {max(r['date'] for r in rows)}")
    print("-" * 60)
    for r in entries:
        flag = "dup" if r["dup_url"] else "NEW"
        print(f"  [{flag}] {r['date']}  {r['id']:>7}  {r['title'][:64]}")
    if announcement_only:
        print(f"\n另有「宣佈」字样但非名单类 {len(announcement_only)} 篇（不入选）：")
        for r in announcement_only[:10]:
            print(f"    {r['date']}  {r['title'][:64]}")
    print("-" * 60)
    others = [r for r in rows if not r["is_entries"] and r not in announcement_only]
    if others:
        print(f"其余新文章 {len(others)} 篇，日期分布：")
        for r in others[:15]:
            print(f"    {r['date']}  {r['title'][:60]}")

    by_date: dict[str, int] = {}
    for r in entries:
        by_date[r["date"]] = by_date.get(r["date"], 0) + 1
    if by_date:
        print("\n按发布日：")
        for d in sorted(by_date, reverse=True):
            print(f"  {d}  {by_date[d]} 篇")

    if rows:
        OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n明细已写 {OUT.relative_to(ROOT)}")
    else:
        print("\n本轮没取到新文章，保留上一次的明细文件不动")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RiskControlStop as e:
        print(e, file=sys.stderr)
        sys.exit(2)
