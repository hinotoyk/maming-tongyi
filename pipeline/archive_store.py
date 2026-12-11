#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""存档记录的累积层：`cache/archive.csv`（本机，不入库）∪ `data-src/archive.csv`（入库）。

为什么需要这一层：`entries[*].a` 完全由「哪个链接有回放地址」派生，而那份记录原先只在
`cache/` 里 —— 换机器、CI 冷启动就是另一份。2026-12-11 CI 首跑时它只有 23 条（本机 59 条），
并集按「标量取本次 CSV」把 `race.source.article.archive_url` 整批写成空串，真源里
`entries[*].a` 从 2,057 掉到 847，`au/gb/fr` 等 12 个马匹桶被重写。

把记录**入库**，并在读取时做「按链接去重、取最新快照」的合并，两台机器就天然收敛：
多的不会被少的覆盖、重复的按 `snapshot_ts` 取新、`a` 的值不会在两个机器之间来回摆。

去重键是 `(target_url, target_kind)`；排序键是 `(有 snapshot_url, snapshot_ts)` 取大。
只存可追溯的列，`http_status/sha1/bytes/error` 这些抓取过程留在 `cache/` 里。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C

REPO = C.DATA_SRC / "archive.csv"

# 只保留「这条链接有哪份副本」需要的列；抓取中间过程（http/sha1/bytes/error）不进仓库
FIELDS = ["target_url", "target_kind", "entity_type", "entity_uid", "status",
          "capture_method", "snapshot_ts", "snapshot_url"]


def _key(r: dict) -> tuple[str, str]:
    return (str(r.get("target_url") or "").strip(), str(r.get("target_kind") or "").strip())


def _rank(r: dict) -> tuple[int, str]:
    """谁更好：有 `snapshot_url` 的优先，其次 `snapshot_ts` 越新越好（14 位时间戳可直接比大小）。"""
    return (1 if (r.get("snapshot_url") or "").strip() else 0,
            str(r.get("snapshot_ts") or "").strip())


def merge(*tables: list[dict]) -> list[dict]:
    """按 `(target_url, target_kind)` 去重，每组留最「好」的那条（新快照赢，旧的不倒退）。"""
    best: dict[tuple[str, str], dict] = {}
    for rows in tables:
        for r in rows or []:
            k = _key(r)
            if not k[0]:
                continue
            cur = best.get(k)
            if cur is None or _rank(r) > _rank(cur):
                best[k] = {f: r.get(f) for f in FIELDS}
    return [best[k] for k in sorted(best)]


def load() -> dict[str, str]:
    """本机 + 仓库两份合并后的 `{target_url: snapshot_url}`，s5 组装 `entries[*].a` 用它。"""
    rows = merge(
        C.read_csv(C.ARCHIVE_CSV) if C.ARCHIVE_CSV.exists() else [],
        C.read_csv(REPO) if REPO.exists() else [],
    )
    # 同一 `url` 可能以 `article` / `attachment` 两种 kind 各存一行，这里再按 url 收敛一次，
    # 规则与 `merge()` 相同（有快照优先、快照越新越优先），保证「取最新」而不是「后写的赢」。
    best: dict[str, tuple[tuple[int, str], str]] = {}
    for r in rows:
        snap = str(r.get("snapshot_url") or "").strip()
        if not snap:
            continue
        url = str(r.get("target_url") or "").strip()
        rank = _rank(r)
        cur = best.get(url)
        if cur is None or rank > cur[0]:
            best[url] = (rank, snap)
    return {u: v[1] for u, v in best.items()}


_ENT_CACHE: list[dict] | None = None


def _from_entities() -> list[dict]:
    """从真源 `entries[*].a` 反推记录，补上没有来路的快照。

    为什么需要这条路：CI 的 `cache/archive.csv` 不在仓库里，它抓到的快照只体现在真源的 `a`
    上。换机器时表里没有那条记录，`check_data` 的「可追溯」断言会立刻红 —— 但那不是数据错，
    是表缺。回放地址本身编码了 `时间戳 + 原链接`，直接还原成一行即可，不需要重抓。

    结果在进程内缓存：`s2b` 每 20 个目标就 `absorb()` 一次，真源要 76MB，不缓存会把
    整份真源读上几十遍（真源在 `s2b` 之后才由 `s5` 改写，所以进程内不会变）。
    """
    global _ENT_CACHE
    if _ENT_CACHE is not None:
        return _ENT_CACHE
    import store as ST

    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for h in ST.iter_all("horses"):
        for e in h.get("entries") or []:
            snap = e.get("a")
            if not isinstance(snap, str) or not snap.startswith("https://web.archive.org/web/"):
                continue
            rest = snap[len("https://web.archive.org/web/"):]
            ts, _, url = rest.partition("/")
            if not ts or not url:
                continue
            kind = "attachment" if "res.hkjc.com" in url else "article"
            if (url, kind) in seen:
                continue
            seen.add((url, kind))
            rows.append({"target_url": url, "target_kind": kind, "entity_type": "",
                         "entity_uid": "", "status": "success",
                         "capture_method": "from-entity", "snapshot_ts": ts,
                         "snapshot_url": snap})
    _ENT_CACHE = rows
    return rows


def absorb() -> int:
    """把本机 `cache/archive.csv` 的新记录并进 `data-src/archive.csv`，返回入库行数。

    三个来源：仓库里的旧表 ∪ 本机 cache ∪ **真源里出现过的 a**（见 `_from_entities()`）。
    内容没变就整份不重写 —— 否则每轮都产生一次「只有时间戳」的噪声提交。
    """
    local = C.read_csv(C.ARCHIVE_CSV) if C.ARCHIVE_CSV.exists() else []
    old = C.read_csv(REPO) if REPO.exists() else []
    rows = merge(old, local, _from_entities())
    if rows == [{f: r.get(f) for f in FIELDS} for r in old]:
        return len(rows)
    C.write_csv(REPO, rows, FIELDS)
    return len(rows)


if __name__ == "__main__":
    n = absorb()
    got = load()
    print(f"累积存档：{n} 行 → {REPO}")
    print(f"可回放链接 {len(got)} 个（本机 {len(C.read_csv(C.ARCHIVE_CSV)) if C.ARCHIVE_CSV.exists() else 0} 行）")
