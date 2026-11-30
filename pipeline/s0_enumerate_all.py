# -*- coding: utf-8 -*-
"""S0-1 · 枚举香港赛马会赛马新闻（中文站）文章标题。

为什么不按关键词搜：WP 的 `search` 参数匹配正文，命中数会虚高，且无法保证覆盖
各种异写（「出賽名單」「排位」等）。全量枚举 194 页约 8 分钟，口径确定。

用法：
    python pipeline/s0_enumerate_all.py                          # 全量重建
    python pipeline/s0_enumerate_all.py --since 2026-11-25       # 增量：该日之后发布的
    python pipeline/s0_enumerate_all.py --since 2026-11-25 --until 2026-11-26 --merge

增量口径：WP 的 `after` / `before` 按**发布时间**过滤（不是赛期），一页 100 条，
赛马日前后一天通常 1–3 页。`--merge` 与已有 `all_titles.json` 按文章 id 合并；
文件不存在时自动退化为全量，避免增量跑出个残文件。

产物：cache/all_titles.json（gitignore，可随时重跑）

限速：HKJC 全域 ≥2s/请求（AGENTS.md §2.5），出网一律走 netguard（§2.9）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard  # noqa: E402

CACHE = ROOT / "cache"
OUT = CACHE / "all_titles.json"

BASE = "https://racingnews.hkjc.com/chinese/wp-json/wp/v2/posts"
FIELDS = "_fields=id,date,link,title"
RETRY = 4


def page_url(page: int, since: str | None, until: str | None) -> str:
    url = f"{BASE}?per_page=100&page={page}&orderby=id&order=asc&{FIELDS}"
    if since:
        url += f"&after={since}T00:00:00"
    if until:
        url += f"&before={until}T00:00:00"
    return url


def fetch(g: Guard, page: int, since: str | None, until: str | None):
    """取一页，返回 (rows, total_pages)。失败抛最后一次异常。"""
    last = None
    for _ in range(RETRY):
        r = g.get(page_url(page, since, until), timeout=60)
        if r.ok:
            try:
                data = json.loads(r.text)
            except json.JSONDecodeError as e:      # 不是 JSON 基本等于被拦了
                last = e
                continue
            tp = r.headers.get("x-wp-totalpages") or r.headers.get("X-WP-TotalPages")
            return data, int(tp or 1)
        last = RuntimeError(f"page {page}: {r.status} {r.outcome} {r.signal}")
    raise last  # type: ignore[misc]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S0 · 枚举赛马新闻标题")
    ap.add_argument("--since", default=None, help="只取该日期（含）之后发布的，YYYY-MM-DD")
    ap.add_argument("--until", default=None, help="只取该日期（不含）之前发布的，YYYY-MM-DD")
    ap.add_argument("--merge", action="store_true", help="与已有 all_titles.json 合并（按 id 去重）")
    a = ap.parse_args(argv)

    CACHE.mkdir(parents=True, exist_ok=True)
    old: list[dict] = []
    if a.merge and OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("已有 all_titles.json 解析失败，按全量重跑", flush=True)
            old = []
    elif a.merge:
        print("没有 all_titles.json，--merge 退化为全量", flush=True)

    g = Guard(verbose=False)
    first, pages = fetch(g, 1, a.since, a.until)
    print(f"pages: {pages}  since={a.since or '-'} until={a.until or '-'}", flush=True)

    rows = list(first)
    failed: list[int] = []
    for p in range(2, pages + 1):
        try:
            data, _ = fetch(g, p, a.since, a.until)
            rows.extend(data)
        except Exception as e:  # noqa: BLE001
            failed.append(p)
            print(f"page {p} failed: {e}", flush=True)
        if p % 25 == 0:
            print(f"page {p} rows {len(rows)}", flush=True)

    if a.merge and old:
        by_id = {r["id"]: r for r in old}
        before = len(by_id)
        for r in rows:
            by_id[r["id"]] = r
        rows = sorted(by_id.values(), key=lambda r: r["id"])
        print(f"合并：旧 {before} + 本次 {len(rows) - before} = {len(rows)}")
    else:
        rows.sort(key=lambda r: r["id"])

    OUT.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    span = ((rows[0]["date"][:10], max(r["date"] for r in rows)[:10]) if rows else ("-", "-"))
    print(f"done rows: {len(rows)}  span: {span[0]} ~ {span[1]}")
    if failed:
        print(f"WARNING failed pages: {failed}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
