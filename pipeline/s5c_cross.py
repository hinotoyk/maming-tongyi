#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S5c · 跨站译名字典（供 yunji-web / kzn-web 等兄弟站消费）

产物：`data/cross/person-names.json`（由 s6c 原样复制进 `public/data/cross/`，随 Pages 发布）

用途：两站数据里的 `騎手` / `調教師` 存的是 netkeiba 原值（片假名写法 `Ｃ．ルメール`、
英文短名 `M Glatt` 等），展示层按本字典把「原值 → 简体中文名（names.sc）」替换；
查不到就回退原文，不改任何站内数据、不影响筛选/URL 内部值。

结构：
    {
      "_meta": {"schema": "cross/person-names/v1", "updated": "YYYY-MM-DD",
                "count": N, "roles": {...}, "fold": "NFKC+lower+去空白/./・/·/•"},
      "persons": [
        {"uid": ..., "role": "jockey|trainer", "hk": ..., "sc": ...,
         "en": ..., "original": ..., "aliases": [所有写法：original/en/hk/sc/variants...]}
      ]
    }

只读真源 `data/persons/*.jsonl`（s5 输出的最终人物）；同一输入同一输出（按 uid 排序）。
`aliases` 的匹配由消费端按 `_meta.fold` 归一化后建立索引；`sc` 缺失的人物不输出。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import store as ST

SCHEMA = "cross/person-names/v1"
REL = "cross/person-names.json"


def main() -> int:
    man = ST.read_manifest() or {}
    updated = man.get("updated") or C.today()
    persons = sorted(ST.iter_all("persons"), key=lambda p: str(p.get("uid") or ""))
    if not persons:
        print("缺少人物真源 data/persons/*.jsonl —— 先跑 python pipeline/s5_export.py")
        return 1

    out = []
    roles: dict[str, int] = {}
    for p in persons:
        nm = p.get("names") or {}
        sc = nm.get("sc")
        if not sc:
            continue
        aliases: list[str] = []
        seen: set[str] = set()
        for k in ("original", "en", "hk", "sc"):
            v = nm.get(k)
            if isinstance(v, str) and v and v not in seen:
                aliases.append(v)
                seen.add(v)
        for v in nm.get("variants") or []:
            val = (v or {}).get("value")
            if isinstance(val, str) and val and val not in seen:
                aliases.append(val)
                seen.add(val)
        role = p.get("role") or ""
        roles[role] = roles.get(role, 0) + 1
        out.append({
            "uid": p.get("uid"),
            "role": role,
            "hk": nm.get("hk"),
            "sc": sc,
            "en": nm.get("en"),
            "original": nm.get("original"),
            "aliases": aliases,
        })

    doc = {
        "_meta": {
            "schema": SCHEMA,
            "updated": updated,
            "count": len(out),
            "roles": dict(sorted(roles.items())),
            "fold": "NFKC + lower + 去空白 / . / ・ / · / •",
            "source": "maming-tongyi data/persons（names.original/en/hk/sc + variants）",
            "note": "跨站译名字典：消费端按 aliases 归一化建索引，值取 sc（简体）；未命中回退原文。",
        },
        "persons": out,
    }
    C.write_json(ST.DATA / REL, doc, indent=0)
    print(f"→ {ST.DATA / REL}（{len(out)} 人 / {sum(len(x['aliases']) for x in out)} 条写法 / "
          f"{(ST.DATA / REL).stat().st_size / 1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
