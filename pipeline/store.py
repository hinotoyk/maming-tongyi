#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""store · 真源 `data/` 的唯一读写层（分桶 JSONL）

形态
    data/manifest.json               版本 / schema / 计数 / 桶清单 / 索引列定义 / 生成时间
    data/index/{horses,races,persons}.jsonl  列表索引（列式、一行一行；cols 记在 manifest）
    data/{horses,races,persons}/{p}.jsonl    一桶一文件，**一行一个实体**（紧凑 JSON）

为什么是 JSONL 而不是「一个桶一个 JSON 数组」
    · git diff 精确到行：改一匹马只动一行；JSON 数组用紧凑输出时整个桶是一行，改一匹等于重写整桶。
    · 追加便宜：新实体落在桶尾（写完仍按 uid 排序），不需要「读全桶数组 → append → 重写」。
    · 代价：不是合法 JSON，`json.load` 读不了，所以**所有读写都必须走本模块**，
      不允许在别的脚本里直接 open() 这些文件。

为什么真源不做「一实体一文件」
    · 28,195 个文件在 git 里是一次 168 MB 的目录树，clone/提交都慢；
      分桶后 43 个文件 61 MB，且 Cloudflare 免费档的 2 万文件上限不再是个坎（真要上时再说）。

为什么索引也是 JSONL
    索引是列式行（`["uid", "name", …, runs, curation]`），一匹马一行。写成 JSON 数组时
    「加一匹马」等于重写 2.8 MB 的整个 index/horses.json；写成 JSONL 只增一行。
    cols（表头）不进屋，记在 manifest 的 `index.{kind}.cols` —— 表头改了就是一次明确的
    manifest 变更，不需要每行重复一遍字段名。

口径约束（别在这里改业务规则）
    · 桶名规则 = `s5_export.bucket_of()`（uid 前两位小写，非 [a-z0-9] 换 `_`，人物是 `j_` / `t_`）。
    · 条目顺序 = uid 升序（稳定排序是 diff 精确的前提），写回时强制重排。
    · 人工结论（name-overrides / entity-merges / person-splits）属于 `data-src/`，不在这里读写。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

SCHEMA = "store/v1"
KINDS = ("horses", "races", "persons")
SINGULAR = {"horses": "horse", "races": "race", "persons": "person"}


# ── 路径与桶名 ────────────────────────────────────────────────────────
def bucket_of(uid: str) -> str:
    """uid → 桶名。与 s5_export.bucket_of 完全一致（那里是冻结口径，此处复刻一份避免反向依赖）。"""
    p = str(uid or "")[:2].lower()
    return "".join(ch if ("a" <= ch <= "z" or "0" <= ch <= "9") else "_" for ch in p) or "_"


def bucket_path(kind: str, p: str) -> Path:
    return DATA / kind / f"{p}.jsonl"


def index_path(kind: str) -> Path:
    return DATA / "index" / f"{kind}.jsonl"


def manifest_path() -> Path:
    return DATA / "manifest.json"


# ── 原子写 ────────────────────────────────────────────────────────────
def _atomic_write(path: Path, blob: bytes) -> bool:
    """写 `<name>.tmp` → os.replace。返回是否真的写了（内容相同则不写，避免 git 噪音）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_bytes() == blob:
        return False
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, path)
    return True


def write_blob(rel: str, blob: bytes) -> bool:
    """把一段现成字节原子写到 data/ 下的相对路径（派生索引搬运用）。内容相同则不写。"""
    return _atomic_write(DATA / rel, blob)


def dumps(obj) -> str:
    """紧凑 JSON —— 真源与产物的序列化口径统一在这里，别在别处自己 json.dumps。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# ── 读 ────────────────────────────────────────────────────────────────
def iter_bucket(kind: str, p: str) -> Iterator[dict]:
    path = bucket_path(kind, p)
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_bucket(kind: str, p: str) -> list[dict]:
    return list(iter_bucket(kind, p))


def buckets_on_disk(kind: str) -> list[str]:
    d = DATA / kind
    if not d.is_dir():
        return []
    return sorted(f.stem for f in d.glob("*.jsonl"))


def iter_all(kind: str) -> Iterator[dict]:
    """遍历某类的全部实体（桶按名字序，桶内按文件顺序 = uid 序）。"""
    for p in buckets_on_disk(kind):
        yield from iter_bucket(kind, p)


def read_one(kind: str, uid: str) -> dict | None:
    """按 uid 取单实体。走桶文件线性找 —— 桶最多 5 千条，比维护一份 uid→行号索引省心。"""
    for e in iter_bucket(kind, bucket_of(uid)):
        if e.get("uid") == uid:
            return e
    return None


def count(kind: str) -> int:
    d = DATA / kind
    if not d.is_dir():
        return 0
    n = 0
    for f in d.glob("*.jsonl"):
        with f.open("rb") as fh:
            n += sum(1 for line in fh if line.strip())
    return n


# ── 写 ────────────────────────────────────────────────────────────────
def _bucket_blob(entities: Iterable[dict]) -> bytes:
    """桶内容：按 uid 升序、一行一实体、行尾 \\n（末行也要，POSIX 文本）。"""
    rows = sorted(entities, key=lambda e: str(e.get("uid", "")))
    out = "".join(dumps(e) + "\n" for e in rows)
    return out.encode("utf-8")


def write_kind(kind: str, entities: Iterable[dict], prune: bool = True) -> dict:
    """把某类的全量实体写回 data/{kind}/，只重写内容变了的桶。

    prune=True 时删掉不再有实体的桶（真源要能表达「这桶空了」；
    产物侧的「只增不删」由 s5/s6c 的并集逻辑负责，不在这里）。
    返回 {"written": n, "skipped": n, "removed": n, "count": n}
    """
    groups: dict[str, list[dict]] = {}
    seen: dict[str, str] = {}
    for e in entities:
        uid = str(e.get("uid") or "")
        if not uid:
            raise ValueError(f"{kind}: 实体缺 uid，不能入真源")
        if uid in seen:
            raise ValueError(f"{kind}: uid 重复 {uid}（{seen[uid]} vs 当前）")
        seen[uid] = bucket_of(uid)
        groups.setdefault(bucket_of(uid), []).append(e)

    written = skipped = 0
    for p, rows in groups.items():
        if _atomic_write(bucket_path(kind, p), _bucket_blob(rows)):
            written += 1
        else:
            skipped += 1

    removed = 0
    if prune:
        keep = set(groups)
        for p in buckets_on_disk(kind):
            if p not in keep:
                bucket_path(kind, p).unlink(missing_ok=True)
                removed += 1
        # 旧形态（`{p}.json` 数组）在迁移期可能残留在同一目录里：
        # 它不再是真源，留着会让「文件数 / 体积 / 谁是真的」全部失真，这里一并清掉。
        for f in (DATA / kind).glob("*.json"):
            f.unlink()
            removed += 1

    return {"written": written, "skipped": skipped, "removed": removed, "count": len(seen)}


def write_index_rows(kind: str, rows: Iterable[list]) -> bool:
    """写列表索引（行序即产物行序，不重排 —— 顺序是 s5 算出来的业务顺序，别在这里动）。"""
    blob = "".join(dumps(r) + "\n" for r in rows).encode("utf-8")
    wrote = _atomic_write(index_path(kind), blob)
    # 迁移期残留：旧形态是 `index/{kind}.json` 一个数组，留着会让人误以为它还是真源
    legacy = DATA / "index" / f"{kind}.json"
    if legacy.is_file():
        legacy.unlink()
    return wrote


def iter_index_rows(kind: str) -> Iterator[list]:
    path = index_path(kind)
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_index_rows(kind: str) -> list[list]:
    return list(iter_index_rows(kind))


def write_manifest(doc: dict) -> bool:
    return _atomic_write(manifest_path(), (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def read_manifest() -> dict | None:
    p = manifest_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


# ── 体检用 ────────────────────────────────────────────────────────────
def fingerprint(kind: str) -> str:
    """桶文件的合并指纹：用于「这次写和上次一样吗」的粗判（manifest 里记一份）。"""
    h = hashlib.sha1()
    for p in buckets_on_disk(kind):
        h.update(bucket_path(kind, p).read_bytes())
    return h.hexdigest()[:12]
