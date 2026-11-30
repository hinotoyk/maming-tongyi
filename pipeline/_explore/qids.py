"""带重试的 QIDS 调用小工具（只给探索脚本用）。

TLS 握手偶发被重置（curl-35），netguard 的 max_retries=1 不够，这里在调用方
按「失败就等更久再试」的方式补，不改进 netguard 的正式策略。
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
from netguard import Guard  # noqa: E402

QS = {q["name"]: q["text"] for q in
      json.loads((ROOT / "cache/_probe_new/graphql_queries_all.json").read_text(encoding="utf-8"))}
URL = "https://info.cld.hkjc.com/graphql/base/"
HDR = {"Origin": "https://racing.hkjc.com", "Referer": "https://racing.hkjc.com/"}


def call(g: Guard, name: str, variables: dict, attempts: int = 6, base_wait: float = 6.0):
    """返回 (data_dict|None, note)。NET 失败按 6/9/12s 递增等待后重试。"""
    last = ""
    for i in range(attempts):
        r = g.post(URL, json_body={"query": QS[name], "variables": variables},
                   headers=HDR, timeout=60)
        if r.outcome != "net":
            try:
                d = json.loads(r.text)
            except Exception:
                return None, f"{r.status} 非JSON {len(r.body)}B {r.text[:80]!r}"
            if d.get("errors"):
                return d, "gql-error: " + json.dumps(d["errors"], ensure_ascii=False)[:160]
            return d, "ok"
        last = r.signal or "net"
        time.sleep(base_wait * (i + 1))
    return None, f"net-fail after {attempts}: {last}"
