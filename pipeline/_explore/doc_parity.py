# -*- coding: utf-8 -*-
"""对账：doc_text 纯 Python 解析 vs soffice 转 docx 解析（同一批 .doc 缓存）。

口径：以 cache/docs/*/attach.converted/*.docx（soffice 产物）为参照，
逐份比「解析出的 (horse_en, horse_zh) 集合」。对不上就看差多少行、多/少哪些马。

用法：python pipeline/_explore/doc_parity.py [--show 12]
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

import common as C          # noqa: E402
import doc_text as D        # noqa: E402


def recs(blocks) -> list[tuple[str, str]]:
    out = []
    for ctx, table in blocks:
        _info, rs = C.parse_entry_rows(table, ctx)
        out.extend(((r.get("horse_en") or "").strip(), (r.get("horse_zh") or "").strip()) for r in rs)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=12, help="打印差异最大的 N 份")
    a = ap.parse_args()

    docs = sorted(p.parent for p in (ROOT / "cache" / "docs").glob("*/attach.doc"))
    same = 0
    new_n = old_n = 0
    diffs = []
    for d in docs:
        conv = next(iter((d / "attach.converted").glob("*.docx")), None)
        if conv is None:
            continue
        got = recs(D.blocks(d / "attach.doc"))
        want = recs(C.docx_tables_with_ctx(conv))
        new_n += len(got)
        old_n += len(want)
        sg, sw = set(got), set(want)
        if sg == sw:
            same += 1
        else:
            diffs.append((d.name, len(sg), len(sw), len(sg - sw), len(sw - sg)))
    n = same + len(diffs)
    print(f".doc {n} 份（有 soffice 参照产物的）")
    print(f"  行数：纯 Python {new_n} / soffice {old_n}（差 {new_n - old_n:+d}，{(new_n / max(old_n, 1) - 1):+.2%}）")
    print(f"  马名集合完全一致 {same} 份（{same / max(n, 1):.1%}）")
    print(f"  不一致 {len(diffs)} 份，按差异大小：")
    for name, g, w, extra, miss in sorted(diffs, key=lambda x: -(x[3] + x[4]))[: a.show]:
        print(f"    {name[:34]:34} 新{g:4} 旧{w:4} 多{extra:3} 少{miss:3}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
