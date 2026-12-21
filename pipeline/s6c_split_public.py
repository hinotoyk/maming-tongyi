#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S6c · 真源 `data/` → 部署产物 `public/data/`（拆分器）

这是「数据层 P4」的最后一步：真源是分桶 JSONL（43 个文件、git diff 精确到行），
部署形态仍是一实体一文件（详情页只下自己那一个文件，首屏不拉全量）。
两者之间只隔这一次机械拆分，不再有 SQLite、不再有 carry。

    真源   data/{horses,races,persons}/{p}.jsonl   一行一实体
    产物   public/data/{horses,races,persons}/{p}/{uid}.json

**并集从这一步消失了**：data/ 本身就是累积的（s6b 写入时与旧真源并集过），
所以拆分永远是「真源有什么就有什么」。这也是 P4 的核心收益——
2026-11-30 那类「旧产物补新数据 / 冷启动丢实体」的 carry 复杂度整段消失。
但两道闸必须留着，它们防的是另一件事（真源被误删 / 覆盖倒退）：

    · 断崖闸 shrink_guard  —— 真源实体数比现有产物掉超 20% 就拒绝
    · 覆盖闸 coverage_gate —— 真源最近公告日比已发布的 data_through 还早就拒绝

用法
    python pipeline/s6c_split_public.py                 # 正常拆分
    python pipeline/s6c_split_public.py --allow-shrink  # 有意删减时放行断崖闸
    python pipeline/s6c_split_public.py --allow-regress # 有意回退覆盖时放行覆盖闸
    python pipeline/s6c_split_public.py --dry-run       # 只报数，不动 public/data
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import s5_export as S5
import store as ST

OUT = C.PUBLIC_DATA
KINDS = (("horses", "horse"), ("races", "race"), ("persons", "person"))
FORMAT_REV = 2


def _count_public() -> dict[str, int]:
    """现有产物的实体文件数（断崖闸的比较对象）。"""
    return {k: sum(1 for _ in (OUT / k).rglob("*.json")) for k, _ in KINDS}


def _announce_dates() -> list[str]:
    """真源里全部公告日（覆盖闸用；只取赛事，公告本就是赛事级）。"""
    return sorted({str(e.get("announce_date")) for e in ST.iter_all("races") if e.get("announce_date")})


def split_entities(kind: str, singular: str) -> int:
    """一实体一文件：`{kind}/{p}/{uid}.json`。

    `_meta` 只写 schema / kind / uid / rev —— 不带时间戳：详情文件的字节必须只取决于数据本身，
    否则同一份真源连拆两次就是两万多个文件全变（git 里等于全站重写）。
    """
    n = 0
    for p in ST.buckets_on_disk(kind):
        d = OUT / kind / p
        d.mkdir(parents=True, exist_ok=True)
        for e in ST.iter_bucket(kind, p):
            uid = str(e["uid"])
            C.write_json(d / f"{uid}.json", {
                "_meta": {"schema": S5.ENTITY_SCHEMA, "kind": singular, "uid": uid, "rev": FORMAT_REV},
                "entity": e,
            }, indent=0)
            n += 1
    return n


def split_horse_index(cols: list[str], rows: list[list]) -> int:
    """马匹索引在产物侧是**一桶一文件**（`index/horses/{p}.json`）。

    前端只按桶取名、不列目录（静态站点列不了目录），manifest.buckets 给出桶清单。
    全量行序是 uid 升序，按桶切开后桶内仍是 uid 升序 —— 这就是 check_data C 断言的
    「按桶名升序拼接所有桶 = 全量 uid 升序」。
    """
    by_bucket: dict[str, list[list]] = {}
    for row in rows:
        by_bucket.setdefault(ST.bucket_of(str(row[0])), []).append(row)
    for p, rs in by_bucket.items():
        meta = {"schema": S5.INDEX_SCHEMA, "kind": "horse", "prefix": p,
                "count": len(rs), "cols": cols}
        C.write_json(OUT / "index" / "horses" / f"{p}.json", {"_meta": meta, "rows": rs}, indent=0)
    return len(by_bucket)


def write_index_flat(kind: str, singular: str, cols: list[str], rows: list[list]) -> None:
    meta = {"schema": S5.INDEX_SCHEMA, "kind": singular, "count": len(rows), "cols": cols}
    C.write_json(OUT / "index" / f"{kind}.json", {"_meta": meta, "rows": rows}, indent=0)


def count_roles(cols: list[str], rows: list[list]) -> dict[str, int]:
    """人物索引按 `role` **原值**计数（`jockey` / `trainer`）。

    首页要把骑手与练马师分开列，但它只读清单、不拉 1.3 MB 的人物索引（首页既有原则），
    所以在这里顺手数一遍，作为派生字段随产物 manifest 下发。键保留 role 原始值，
    前端映射成中文标签，口径变化时不必改管线。
    """
    if "role" not in cols:
        return {}
    i = cols.index("role")
    n: dict[str, int] = {}
    for row in rows:
        v = row[i] if i < len(row) else None
        if v:
            n[str(v)] = n.get(str(v), 0) + 1
    return dict(sorted(n.items()))


def build_manifest(man: dict, ent_counts: dict[str, int], prev: dict | None,
                   roles: dict[str, int] | None = None) -> dict:
    """真源 manifest → 产物 manifest。

    · 计数沿用 s5 的全部维度（names / aliases / pedigree），实体三项以真源磁盘为准；
    · carry 恒为 0（并集已上移到真源层，产物这一侧没有补录这个概念）；
    · roles 是**产物侧的派生字段**（人物按角色计数），不是真源字段：拿到值才写，
      所以它自然参与下面的 body 比较 —— 角色数变了才算内容变；
    · 与 s5 同一口径的时间戳抑制：内容一字未变就沿用上次的 generated_at / updated，
      否则「什么都没发生」也会让 manifest 每天变一次，工作流天天留一个空提交。
    """
    out = {
        "v": S5.SCHEMA,
        "_meta": {"rev": FORMAT_REV},
        "generated_at": C.now_iso(),
        "updated": C.today(),
        "counts": dict(man.get("counts") or {}) | ent_counts,
        "carry": {k: 0 for k, _ in KINDS},
        "curation": man.get("curation"),
        "buckets": man.get("buckets") or {},
        "formats": {"index": S5.INDEX_SCHEMA, "entity": S5.ENTITY_SCHEMA},
        "search": {"all": "search/all.json"},
        "edit": "edit/names.json",
        "index_total": man.get("index_total"),
    }
    if roles:
        out["roles"] = dict(roles)
    if prev:
        body = {k: v for k, v in out.items() if k not in ("generated_at", "updated")}
        old = {k: v for k, v in prev.items() if k not in ("generated_at", "updated")}
        if S5._digest(body) == S5._digest(old):
            out["generated_at"] = prev.get("generated_at") or out["generated_at"]
            out["updated"] = prev.get("updated") or out["updated"]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S6c · 真源 data/ → 部署产物 public/data/")
    ap.add_argument("--allow-shrink", action="store_true", help="放行断崖闸（有意删减时用）")
    ap.add_argument("--allow-regress", action="store_true", help="放行覆盖闸（有意回退时用）")
    ap.add_argument("--dry-run", action="store_true", help="只报数，不动 public/data")
    a = ap.parse_args(argv)

    man = ST.read_manifest()
    if not man:
        print("缺少 data/manifest.json —— 先跑 python pipeline/s5_export.py")
        return 1

    counts = {k: int((man.get("counts") or {}).get(k) or 0) for k, _ in KINDS}
    # 真源计数以磁盘为准，不信 manifest（manifest 可能是上一版写的）
    disk = {k: ST.count(k) for k, _ in KINDS}
    if disk != counts:
        print(f"· 提示：真源实际计数 {disk} 与 manifest {counts} 不一致，以磁盘为准")
        counts = disk

    # ── 闸门（都在动 public/data 之前）──────────────────────────────────
    # shrink_guard 返回「拒绝文案 / None」，它本身没有 allow 开关 —— 有意删减由这里放行。
    gate_msg = S5.shrink_guard(OUT, counts, None, 0.8, False)
    if gate_msg and not a.allow_shrink:
        print(gate_msg)
        return 1
    if gate_msg and a.allow_shrink:
        print(f"· 断崖闸已放行（--allow-shrink）：{gate_msg.splitlines()[0]}")

    cov = S5.coverage_gate(_announce_dates(), a.allow_regress)
    if cov:
        print(cov)
        return 1

    prev = _count_public()
    # 上一版 manifest：只为了「内容没变就沿用时间戳」，必须在 rmtree 之前读
    prev_man = C.read_json(OUT / "manifest.json", default=None) or None
    print(f"真源 → 产物：马 {counts['horses']:,} / 赛 {counts['races']:,} / 人 {counts['persons']:,}")
    print(f"现有产物：马 {prev['horses']:,} / 赛 {prev['races']:,} / 人 {prev['persons']:,}")
    if a.dry_run:
        print("（--dry-run：未写入）")
        return 0

    # ── 落盘：全量重建（真源是准，删了就删）────────────────────────────
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    for kind, singular in KINDS:
        n = split_entities(kind, singular)
        print(f"{singular:6s} {n:>6,} 个实体文件 → {OUT / kind}")
        if n != counts[kind]:
            print(f"  ✗ 拆分计数 {n} ≠ 真源计数 {counts[kind]}")
            return 1

    # 索引 / 检索 / 编辑台：真源里已经算好，原样重建（不再重算，避免两套口径）
    idx_meta = man.get("index") or {}
    # 人物按角色计数：产物 manifest 的派生字段（首页分段列骑手 / 练马师用）
    roles: dict[str, int] | None = None
    for kind, singular in KINDS:
        spec = idx_meta.get(kind) or {}
        cols = spec.get("cols")
        rows = ST.read_index_rows(kind)
        if not cols:
            print(f"  · 警告：真源 manifest 缺 index.{kind}.cols（索引表头无从得知）")
            continue
        if kind == "horses":
            n = split_horse_index(cols, rows)
            print(f"索引   马 {len(rows):,} 行 → {n} 个桶文件 → {OUT / 'index' / 'horses'}")
        else:
            write_index_flat(kind, singular, cols, rows)
            if kind == "persons":
                roles = count_roles(cols, rows)
                print(f"索引   人 {len(rows):,} 行 → {OUT / 'index' / kind}.json（"
                      + " / ".join(f"{k} {v:,}" for k, v in roles.items()) + "）")
    for rel in ("index/recent.json", "search/all.json", "edit/names.json",
                "cross/person-names.json", "cross/horse-names.json"):
        src = ST.DATA / rel
        if not src.is_file():
            print(f"  · 警告：真源缺 {rel}（检索/编辑台/首页会退化）")
            continue
        dst = OUT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())

    C.write_json(OUT / "manifest.json",
                 build_manifest(man, counts, prev_man, roles=roles))

    # 覆盖声明只在整份产物落盘之后写（与 s5 同一口径）
    S5.write_published(_announce_dates())

    total = sum(f.stat().st_size for f in OUT.rglob("*.json"))
    n_files = sum(1 for _ in OUT.rglob("*.json"))
    print(f"→ {OUT}（{n_files:,} 个文件 / {total / 1e6:.1f} MB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
