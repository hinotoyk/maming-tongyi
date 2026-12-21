#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S5c · 跨站译名字典（供 yunji-web / kzn-web / deep-impact-global-stakes 等兄弟站消费）

产物（均由 s6c 原样复制进 `public/data/cross/`，随 Pages 发布）：

1. `data/cross/person-names.json`（schema `cross/person-names/v1`）
   用途：两站数据里的 `騎手` / `調教師` 存的是 netkeiba 原值（片假名写法 `Ｃ．ルメール`、
   英文短名 `M Glatt` 等），展示层按本字典把「原值 → 简体中文名（names.sc）」替换；
   查不到就回退原文，不改任何站内数据、不影响筛选/URL 内部值。

2. `data/cross/horse-names.json`（schema `cross/horse-names/v1`，2026-12-18 新增）
   用途：兄弟站的马名展示层（如 deep-impact-global-stakes 种公马树）按本字典把
   日文原名 / 英文名替换为简体译名（names.sc），并保留港译（names.hk）供对照。
   马名比人名更容易同名（如 `Silver State` 既有 2013 年日本的 シルバーステート，
   也有 2023 年爱尔兰的 Silver State），所以每条额外带 `birth_year` / `jbis_id`，
   消费端必须用这两项复核，判不了就回退原文。

结构：
    {
      "_meta": {"schema": "...", "updated": "YYYY-MM-DD", "count": N, "fold": "..."},
      "persons" | "horses": [
        {"uid": ..., ..., "aliases": [所有写法：original/en/hk/sc/variants...]}
      ]
    }

只读真源 `data/persons/*.jsonl` 与 `data/horses/*.jsonl`（s5 输出的最终实体）；
同一输入同一输出（按 uid 排序）。`aliases` 的匹配由消费端按 `_meta.fold` 归一化后
建立索引；`sc` 缺失的实体不输出。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import store as ST

FOLD = "NFKC + lower + 去空白 / . / ・ / · / •"
SCHEMA = "cross/person-names/v1"
REL = "cross/person-names.json"
SCHEMA_HORSE = "cross/horse-names/v1"
REL_HORSE = "cross/horse-names.json"


def _aliases(nm: dict) -> list[str]:
    """名称全部写法：original / en / hk / sc + variants[].value（去重、保序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for k in ("original", "en", "hk", "sc"):
        v = nm.get(k)
        if isinstance(v, str) and v and v not in seen:
            out.append(v)
            seen.add(v)
    for v in nm.get("variants") or []:
        val = (v or {}).get("value")
        if isinstance(val, str) and val and val not in seen:
            out.append(val)
            seen.add(val)
    return out


def export_persons(updated: str) -> int:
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
        role = p.get("role") or ""
        roles[role] = roles.get(role, 0) + 1
        out.append({
            "uid": p.get("uid"),
            "role": role,
            "hk": nm.get("hk"),
            "sc": sc,
            "en": nm.get("en"),
            "original": nm.get("original"),
            "aliases": _aliases(nm),
        })

    doc = {
        "_meta": {
            "schema": SCHEMA,
            "updated": updated,
            "count": len(out),
            "roles": dict(sorted(roles.items())),
            "fold": FOLD,
            "source": "maming-tongyi data/persons（names.original/en/hk/sc + variants）",
            "note": "跨站译名字典：消费端按 aliases 归一化建索引，值取 sc（简体）；未命中回退原文。",
        },
        "persons": out,
    }
    path = ST.DATA / REL
    C.write_json(path, doc, indent=0)
    print(f"→ {path}（{len(out)} 人 / {sum(len(x['aliases']) for x in out)} 条写法 / "
          f"{path.stat().st_size / 1024:.0f} KB）")
    return 0


def export_horses(updated: str) -> int:
    """马名跨站字典：全部有 sc 的马（curated 与 pending 一视同仁，公告港译即译名来源）。"""
    horses = sorted(ST.iter_all("horses"), key=lambda h: str(h.get("uid") or ""))
    if not horses:
        print("缺少马匹真源 data/horses/*.jsonl —— 先跑 python pipeline/s5_export.py")
        return 1

    out = []
    for h in horses:
        nm = h.get("names") or {}
        sc = nm.get("sc")
        if not sc:
            continue
        ped = h.get("pedigree") or {}
        out.append({
            "uid": h.get("uid"),
            "hk": nm.get("hk"),
            "sc": sc,
            "en": nm.get("en"),
            "original": nm.get("original"),
            "birth_year": h.get("birth_year"),
            "jbis_id": ped.get("jbis_id") or None,
            "origin": h.get("origin"),
            "aliases": _aliases(nm),
        })

    doc = {
        "_meta": {
            "schema": SCHEMA_HORSE,
            "updated": updated,
            "count": len(out),
            "fold": FOLD,
            "source": "maming-tongyi data/horses（names.original/en/hk/sc + birth_year + pedigree.jbis_id）",
            "note": "跨站马名字典：消费端按 aliases 归一化建索引，值取 sc（简体）、对照取 hk（港译繁体）；"
                    "同名马以 jbis_id / birth_year 复核，判不了回退原文。",
        },
        "horses": out,
    }
    path = ST.DATA / REL_HORSE
    C.write_json(path, doc, indent=0)
    print(f"→ {path}（{len(out)} 匹 / {sum(len(x['aliases']) for x in out)} 条写法 / "
          f"{path.stat().st_size / 1024:.0f} KB）")
    return 0


def main() -> int:
    man = ST.read_manifest() or {}
    updated = man.get("updated") or C.today()
    rc = export_persons(updated)
    if rc:
        return rc
    return export_horses(updated)


if __name__ == "__main__":
    sys.exit(main())
