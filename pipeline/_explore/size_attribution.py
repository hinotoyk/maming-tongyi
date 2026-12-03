# -*- coding: utf-8 -*-
"""体积构成分析：public/data 全量按字段归因 + 三种改造方案的收益测算。

只读。回答两个问题：
  ① 63MB 里每一份字节是谁贡献的（字段级）；
  ② 分别做「合并 search 两份」「去冗余字段」「字典+元组打包」能省多少 ——
     裸体积（仓库/磁盘）与 gzip 体积（用户实际下载）分开算，因为两者结论不同。

**结论（2026-12-03 实测：61 文件 / 2812 场 / 21660 匹）**
  裸 65.6 MB，gzip 后只有 8.63 MB（7.6x）——GitHub Pages 按 gzip 传，裸体积不是用户成本。
  构成：horses 27.8（pedigree 9.67 / entries 8.68）· races 9.8（entries 8.46，占 86.7%）
       · persons 1.8 · search 两份合计 11.0。
  方案收益（看 gzip 列）：A 合并 search 省 14 KB · B 去冗余 horse_uid 省 2.4%
       · C 字典+元组 裸省 5.7 MB 但 gzip 不降反升（+0.2%）。
  → **编码格式不要动**；搜索页真实首屏成本是 all.json 的 0.82 MB(gz)，拆不拆看首屏体感，
    与全站总体积无关。s5 原先按裸字节和判 60 MB 告警 / 100 MB 失败，属度量错位，
    2026-12-03 已整体删除（体积只报数、不设阈值），本脚本留作将来真要动格式时的复算依据。
"""
from __future__ import annotations

import gzip
import json
import pathlib
import sys
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = ROOT / "public" / "data"


def js(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def gzs(b: bytes) -> int:
    return len(gzip.compress(b, 9))


def main() -> int:
    files = sorted(DATA.rglob("*.json"))
    raw_total = sum(p.stat().st_size for p in files)
    gz_total = 0
    for p in files:
        gz_total += gzs(p.read_bytes())

    # ── ① 字段归因 ──────────────────────────────────────────────
    field_bytes: dict[str, Counter] = defaultdict(Counter)
    entries_redundant = 0          # entries[].horse_uid 与父记录 uid 相同时的字节数
    entries_total = 0
    for p in files:
        kind = p.parent.name
        if kind not in ("horses", "races", "persons"):
            continue
        items = json.loads(p.read_text(encoding="utf-8"))["items"]
        for it in items:
            for k, v in it.items():
                field_bytes[kind][k] += len(js(v)) + len(k) + 4
            ents = it.get("entries") or []
            for e in ents:
                entries_total += len(js(e)) + 1
                if e.get("horse_uid") == it.get("uid"):
                    entries_redundant += len(js(e.get("horse_uid"))) + len("horse_uid") + 4

    print(f"public/data 共 {len(files)} 个文件")
    print(f"  裸体积 {raw_total/1e6:.1f} MB   gzip 后 {gz_total/1e6:.2f} MB"
          f"（{raw_total/gz_total:.1f}x，GitHub Pages 按 gzip 传输）")
    print()
    for kind in ("horses", "races", "persons"):
        tot = sum(field_bytes[kind].values())
        print(f"[{kind}] 合计 {tot/1e6:.1f} MB")
        for k, b in field_bytes[kind].most_common(8):
            print(f"    {k:14} {b/1e6:6.2f} MB  {b/tot:5.1%}")
        print()
    print(f"entries 数组合计 {entries_total/1e6:.1f} MB，其中 horse_uid 与父 uid 重复 "
          f"{entries_redundant/1e6:.2f} MB（可省）")

    # ── ② 方案测算 ──────────────────────────────────────────────
    print()
    print("── 方案测算（裸 / gzip）──")

    # A：合并 search 两份
    rows = json.loads((DATA / "search" / "rows.json").read_text(encoding="utf-8"))
    allx = json.loads((DATA / "search" / "all.json").read_text(encoding="utf-8"))
    uid2row = {r["uid"]: i for i, r in enumerate(rows["items"])}
    merged = {"keys": list(rows["items"][0]), "rows": rows["items"],
              "alias": {k: [[uid2row[e["uid"]], e["m"]] for e in v] for k, v in allx["items"].items()},
              "ped": allx["ped"]}
    a_raw = len(js(rows["items"]).encode()) + len(js(allx["items"]).encode())
    a_new = len(js(merged).encode())
    print(f"A 合并 search（rows+all → 一份，uid 换行下标）"
          f"  {a_raw/1e6:.2f} → {a_new/1e6:.2f} MB  | gz {gzs(js(rows['items']).encode())+gzs(js(allx['items']).encode()):,} → {gzs(js(merged).encode()):,}")

    # B：只去 entries 里的冗余 uid（不动格式）
    saved_b = 0
    gz_before = gz_after = 0
    for p in sorted((DATA / "horses").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        b0 = js(d).encode()
        for it in d["items"]:
            for e in it.get("entries") or []:
                if e.get("horse_uid") == it.get("uid"):
                    e.pop("horse_uid", None)
        b1 = js(d).encode()
        gz_before += gzs(b0)
        gz_after += gzs(b1)
        saved_b += len(b0) - len(b1)
    print(f"B 去 entries[].horse_uid（与父 uid 恒等）"
          f"  {saved_b/1e6:.2f} MB 省  | gz {gz_before:,} → {gz_after:,}"
          f"（{1-gz_after/max(gz_before,1):.1%}）")

    # C：字典 + 元组（含 B 的效果）
    from pack_experiment import pack_rows  # 同目录
    c_before = c_after = c_gz0 = c_gz1 = 0
    for p in sorted(list((DATA / "horses").glob("*.json")) + list((DATA / "races").glob("*.json"))):
        d = json.loads(p.read_text(encoding="utf-8"))
        b0 = js(d["items"]).encode()
        packed = pack_rows(d["items"])
        b1 = js(packed).encode()
        c_before += len(b0)
        c_after += len(b1)
        c_gz0 += gzs(b0)
        c_gz1 += gzs(b1)
    print(f"C 字典+元组打包（horses+races 分片，不含 B）"
          f"  {c_before/1e6:.1f} → {c_after/1e6:.1f} MB（{c_before/c_after:.1f}x）"
          f" | gz {c_gz0/1e6:.2f} → {c_gz1/1e6:.2f} MB（{1-c_gz1/c_gz0:+.1%}）")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    sys.exit(main())
