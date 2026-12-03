# -*- coding: utf-8 -*-
"""体积实验：把 public/data 的三种产物改成「字典 + 定长元组」编码，看能省多少。

只读 public/data，不写正式产物。输出对比表：原始 / 打包 / 各自 gzip。
参考实现在 ../yunji-web/front/public/race-bundle.js（场次字段去重 + 字符串字典 +
元组行 + 确定性输出）。

**方案已否决（2026-12-03）**：打包只压裸体积，不压传输量 ——
  分片 1.18~1.21x，但 gzip 基本持平；search/all.json 的 gzip 反而从 0.82 涨到 0.87 MB。
  收益抵不上解码复杂度与产物不可读的代价，s5 未采用，检索仍是 search/{all,rows}.json 明文。
  保留此脚本是为了「下次有人再问能不能压」时直接复算，不必重写。
  完整测算见同目录 size_attribution.py。
"""
from __future__ import annotations

import gzip
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = ROOT / "public" / "data"


def js(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def gz(b: bytes) -> int:
    return len(gzip.compress(b, 9))


class Dict0:
    """字符串字典（首见序）。返回序号。"""

    def __init__(self) -> None:
        self.v: list[str] = []
        self.i: dict[str, int] = {}

    def __call__(self, s):
        if s is None:
            return None
        if s not in self.i:
            self.i[s] = len(self.v)
            self.v.append(s)
        return self.i[s]

    def __len__(self) -> int:
        return len(self.v)


def pack_rows(items: list[dict]) -> dict:
    """行表：所有对象同键 → 只存一次键名，行变数组；高重复字符串进字典。"""
    keys = list(items[0])
    dic = Dict0()
    # 哪些字段低基数字符串 → 进字典
    lowcard = {}
    for k in keys:
        vals = {json.dumps(it.get(k), ensure_ascii=False) for it in items}
        if len(vals) <= max(64, len(items) // 50):
            lowcard[k] = True
    out = []
    for it in items:
        row = []
        for k in keys:
            v = it.get(k)
            if k in lowcard and isinstance(v, (str, type(None))):
                row.append(dic(v))
            else:
                row.append(v)
        out.append(row)
    return {"dict": dic.v, "keys": keys, "low": [k for k in keys if k in lowcard], "rows": out}


def pack_index(items: dict[str, list[dict]]) -> dict:
    """名称索引：uid 抽成一张表，值里的 uid 换成下标，kind 用 1 位数字。"""
    uidmap: dict[str, int] = {}
    uids: list[str] = []
    kinds = {"horse": 0, "race": 1, "person": 2}
    out = {}
    for key, bucket in items.items():
        out[key] = []
        for e in bucket:
            u = e["uid"]
            i = uidmap.get(u)
            if i is None:
                i = len(uids)
                uidmap[u] = i
                uids.append(u)
            out[key].append([i, e["m"]])
    return {"kinds": kinds, "uids": uids, "items": out}


def report(name: str, raw_obj, packed_obj) -> tuple[int, int]:
    raw = js(raw_obj).encode()
    pk = js(packed_obj).encode()
    print(f"{name:26} 原始 {len(raw)/1e6:6.2f}MB (gz {gz(raw)/1e6:5.2f})"
          f" → 打包 {len(pk)/1e6:6.2f}MB (gz {gz(pk)/1e6:5.2f})"
          f"  | 裸 {len(raw)/len(pk):4.1f}x  gz {gz(raw)/max(gz(pk),1):4.1f}x")
    return len(raw), len(pk)


def main() -> int:
    rows_doc = json.loads((DATA / "search" / "rows.json").read_text(encoding="utf-8"))
    all_doc = json.loads((DATA / "search" / "all.json").read_text(encoding="utf-8"))
    h0 = json.loads((DATA / "horses" / "shard-030.json").read_text(encoding="utf-8"))

    t_raw = t_pk = 0
    print("── 实验（只读 public/data）──")
    a, b = report("search/rows.json", rows_doc["items"], pack_rows(rows_doc["items"]))
    t_raw += a
    t_pk += b
    a, b = report("search/all.json", all_doc["items"], pack_index(all_doc["items"]))
    t_raw += a
    t_pk += b
    a, b = report("horses/shard-030.json", h0["items"], pack_rows(h0["items"]))
    t_raw += a
    t_pk += b

    print()
    print(f"三件合计 原始 {t_raw/1e6:.2f}MB → 打包 {t_pk/1e6:.2f}MB  裸 {t_raw/t_pk:.1f}x")

    # 全量按分片估算（分片结构与上面样例一致，按字节线性外推）
    total_raw = sum(p.stat().st_size for p in DATA.rglob("*.json") if "search/" not in str(p))
    shards = [p for p in DATA.rglob("*.json")
              if "search/" not in str(p) and p.name.startswith("shard-")]
    sample = [p for p in shards if p.stat().st_size > 100_000]
    ratio = []
    for p in sample[:6]:
        d = json.loads(p.read_text(encoding="utf-8"))
        raw = js(d["items"]).encode()
        pk = js(pack_rows(d["items"])).encode()
        ratio.append(len(raw) / len(pk))
    print(f"分片（{len(shards)} 个 / {total_raw/1e6:.1f}MB）抽样打包比 "
          f"{min(ratio):.2f}~{max(ratio):.2f}x → 预计 {(len(shards) and total_raw/sum(ratio)*len(ratio))/1e6:.1f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
