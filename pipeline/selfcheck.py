#!/usr/bin/env python3
"""开跑前的依赖自检：把管线里每个模块 import 一遍，缺包立刻报出来。

存在的理由很具体：CI 的「安装依赖」只装 requirements.txt，而 common.py 的 zhconv
是硬依赖（简体列必须逐字派生）——漏写进 requirements 时，s0/s1 都跑得好好的，
直到 s2 才在导入时炸掉。第一轮无缓存跑一次要 60 分钟，5 秒钟能查出来的事不该等那么久。

    python pipeline/selfcheck.py

退出码 1 = 有模块导入失败（缺包 / 语法错），0 = 通过。
"""
from __future__ import annotations

import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent


def modules() -> list[str]:
    """管线模块（跳过下划线开头的探索脚本，它们不进正式链路）。"""
    return sorted(p.stem for p in HERE.glob("*.py") if not p.stem.startswith("_"))


def main() -> int:
    sys.path.insert(0, str(HERE))
    failed: list[tuple[str, str]] = []
    for name in modules():
        if name == "selfcheck":
            continue
        try:
            __import__(name)
        except Exception as e:                       # noqa: BLE001 —— 要的就是全捕获
            failed.append((name, f"{type(e).__name__}: {e}"))
    total = len(modules()) - 1
    if failed:
        print(f"✗ {len(failed)}/{total} 个模块导入失败：")
        for name, err in failed:
            print(f"  · {name} —— {err}")
        print("\n缺包就补进 requirements.txt；本地 pip install -r requirements.txt 可复现。")
        return 1
    print(f"✓ {total} 个模块全部可导入")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
