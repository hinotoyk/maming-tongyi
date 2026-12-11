#!/usr/bin/env python3
"""S2b · 提交 Internet Archive，落 cache/archive.csv（对外只给回放地址）

输入  cache/docs/manifest.csv（S2 产物；文章 URL + 附件 URL）
输出  cache/archive.csv（表结构与 db/schema.sql 的 archive 表一一对应）

口径（SCHEMA.md §6 / IMPL.md §6，都是实测）：
  · **有密钥走 SPN2**（`IA_ACCESS_KEY`/`IA_SECRET_KEY` 环境变量，archive.org/account/s3.php 生成）：
    `POST https://web.archive.org/save` + `Accept: application/json` 拿 `job_id`，
    再轮询 `/save/status/{job_id}` 到 success 取 14 位时间戳。鉴权头 `Authorization: LOW key:secret`。
    这是批量路线：提交即返回、配额与并发都高一个量级，不会像匿名那样一路 429。
  · 无密钥退回匿名口径：只能 `GET https://web.archive.org/save/{url}`，**302 同步返回快照**；
    `POST /save` 匿名直接 401，不许用。
  · 先 CDX 探测：已有快照就记 `cdx_existing`，不再提交（少发一个请求比调间隔更有效）。
  · 间隔 ≥10s、单线程、串行；走 Guard（web.archive.org：10s 起 / 上限 180s / 熔断 3 次）。
    鉴权后仍走同一道闸，间隔只能由人 `netguard.py tune` 或风控信号决定，脚本自己不许调。
  · 429 会带 Retry-After，可能是几分钟到几小时：照它睡，别按 10s 硬撞。509 = SPN2 活跃会话超配额。
  · 401 = 密钥无效/未授权 → **整批停**，绝不记成「未存档」。
  · 5xx / 超时 / spn2 超时 → pending，下轮重试（最多 3 次）；4xx / blocked-url → failed 并保留原链接。

用法
  python pipeline/s2b_archive.py --kind article --limit 20
  python pipeline/s2b_archive.py --region 日本
  python pipeline/s2b_archive.py --prune-docs --dry-run   # 先看哪些原件已可清
  python pipeline/s2b_archive.py --prune-docs             # 真删（只删 success 的）
  python pipeline/netguard.py report        # 跑完必做：IA 是最容易被 429 的站
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import archive_store as A
from netguard import Guard, RiskControlStop

ARCHIVE_FIELDS = [
    "target_url", "target_kind", "entity_type", "entity_uid", "status", "capture_method",
    "job_id", "snapshot_ts", "snapshot_url", "http_status", "mimetype", "sha1", "bytes",
    "submitted_at", "checked_at", "error",
]
ATTEMPTS = C.CACHE / "archive_attempts.json"

# 存档只做「往后」，不追历史：**announce_date >= 2026-12-11 的公告才提交 IA**。
#
# 为什么改口径（2026-12-11）：历史目标共 1,152 个（658 正文 + 577 附件），按 20/晚 要跑
# 58 个晚上才补完，而这批老公告的回放价值递减、官网链接仍可访问。页面对没有 `a` 的名单行
# 本来就渲染「原站 ↗ · 未存档」（src/pages/horse/index.astro:179、race/index.astro:165），
# 出处照样可查，所以停掉历史提交不会让任何一行变成「没有出处」。
#
# 已经存下的 83 条照旧保留（`a` 只增不减，见 docs/SCHEMA.md §4.2）。
# 真要重开历史补存档：`--since all`（或 --since 2026-10-01 指定起点）。
ARCHIVE_SINCE = "2026-12-11"
TS_RE = re.compile(r"/web/(\d{14})/")
SPN2_SAVE = "https://web.archive.org/save"
SPN2_STATUS = "https://web.archive.org/save/status/"



def cdx_probe(g: Guard, url: str) -> str | None:
    """CDX 查已有快照，命中返回 14 位时间戳。命中就不提交（幂等，省一次 save）。"""
    q = ("https://web.archive.org/cdx/search/cdx?url=" + quote(url, safe="")
         + "&output=json&limit=-1&filter=statuscode:200&fl=timestamp")
    r = g.get(q, want_body=True, timeout=60)
    if not r.ok:
        return None
    try:
        rows = r.body.decode("utf-8", "ignore").strip().splitlines()
    except Exception:
        return None
    if len(rows) < 2:
        return None
    m = re.search(r"(\d{14})", rows[-1])
    return m.group(1) if m else None


def _flush(old: dict, attempts: dict, absorb: bool = True) -> None:
    """写本机表 + 入库的累积表。

    累积表 `data-src/archive.csv` 是「这条链接有哪份副本」的**唯一长期载体**：
    `cache/archive.csv` 随机器走，换机器就丢，而 `entries[*].a` 全靠这份记录派生
    （2026-12-11 实测：CI 23 条 vs 本机 59 条，a 被写成 2,057 → 847）。合并规则见
    `archive_store.merge()`：按链接去重、取最新快照，多的不会被少的覆盖。

    `absorb=False` 给 `--dry-run` 用：试跑会把「探测不到 → pending/dry-run」这类过程态
    也记进本机表，但不该污染入库的累积表（否则仓库里会多出一堆永远 pending 的行）。
    """
    C.write_csv(C.ARCHIVE_CSV, list(old.values()), ARCHIVE_FIELDS)
    C.write_json(ATTEMPTS, attempts)
    if absorb:
        A.absorb()


def save_page(g: Guard, url: str) -> tuple[str | None, int, str]:
    """GET /save/{url}，跟随 302，从最终地址取 ts。返回 (ts, http_status, error)。"""
    r = g.get("https://web.archive.org/save/" + url, timeout=90)
    if r.status == 401:
        return None, 401, "401-需登录（整批停、切 SPN2，不许记成未存档）"
    if r.status == 429:
        ra = r.headers.get("retry-after", "")
        return None, 429, f"429-retry-after={ra or '未给'}"
    if not r.ok:
        return None, r.status, f"{r.outcome}/{r.signal or r.status}"
    m = TS_RE.search(r.effective or "")
    if m:
        return m.group(1), r.status, ""
    # 少数情况最终地址里没有 ts：退一步用 CDX 拿最新快照（多一个请求，但结论可靠）
    ts = cdx_probe(g, url)
    return ts, r.status, "" if ts else "saved-but-no-ts"


def spn2_creds() -> tuple[str, str] | None:
    """IA 的 S3 风格密钥（archive.org/account/s3.php）。只走环境变量，不入库（红线 7）。"""
    ak = os.environ.get("IA_ACCESS_KEY", "").strip()
    sk = os.environ.get("IA_SECRET_KEY", "").strip()
    return (ak, sk) if ak and sk else None


def _ia_headers(creds: tuple[str, str]) -> dict[str, str]:
    """SPN2 要 Accept: application/json 才回 JSON；鉴权头是 Authorization: LOW key:secret。"""
    return {"Accept": "application/json", "Authorization": f"LOW {creds[0]}:{creds[1]}"}


def spn2_submit(g: Guard, url: str, creds: tuple[str, str]) -> tuple[str | None, str]:
    """POST /save 提交抓取作业，返回 (job_id, error)。提交即返回，抓取在 IA 侧排队。

    **必须是 form-encoded**（`url=...`），不是 JSON：JSON body 会被当成空表单，回一个
    2 字节的 `{}` 200，看着成功其实没提交（2026-12-10 实测踩到）。
    """
    form = urlencode({"url": url, "capture_all": "1"}).encode("utf-8")
    r = g.post(SPN2_SAVE, data=form, content_type="application/x-www-form-urlencoded",
               headers=_ia_headers(creds), timeout=90)
    if r.status == 401:
        return None, "401-密钥无效或未授权（整批停）"
    if r.status == 429:
        # 429 的正文是唯一能区分「IP 级限流」和「密钥没被认」的线索，留 160 字符进 error
        hint = r.body.decode("utf-8", "ignore").strip().replace("\n", " ")[:160]
        return None, (f"429-retry-after={r.headers.get('retry-after', '') or '未给'}"
                      f"|body={hint}")
    if r.status == 509:
        return None, "509-活跃会话超配额"
    if not r.ok:
        return None, f"{r.status}-{r.outcome}/{r.signal or ''}"
    raw = r.body.decode("utf-8", "ignore").strip()
    try:
        j = json.loads(raw)
    except Exception:
        return None, f"{r.status}-submit-bad-json:{raw[:80]}"
    job = str(j.get("job_id") or "").strip()
    if not job:
        return None, f"{r.status}-submit-no-job:{str(j.get('message') or raw)[:80]}"
    return job, ""


def spn2_wait(g: Guard, job: str, creds: tuple[str, str],
              timeout: float = 180.0) -> tuple[str | None, str]:
    """轮询 /save/status/{job_id} 到 success，返回 (14 位时间戳, error)。

    轮询本身也是请求，一样过闸门（netguard 里按 web.archive.org 的间隔走），所以首查等 8s、
    再按 1.5 倍放大到 20s 封顶，尽量少查。
    """
    deadline = time.time() + timeout
    delay = 8.0
    while time.time() < deadline:
        r = g.get(SPN2_STATUS + job, headers=_ia_headers(creds), timeout=60)
        if not r.ok:
            return None, f"{r.status}-status/{r.outcome}{r.signal or ''}"
        try:
            j = json.loads(r.body.decode("utf-8", "ignore"))
        except Exception:
            return None, "status-bad-json"
        st = str(j.get("status") or "").lower()
        if st == "success":
            ts = str(j.get("timestamp") or "").strip()
            return (ts, "") if ts else (None, "success-but-no-ts")
        if st in ("failed", "error", "blocked"):
            return None, f"spn2-{st}:{str(j.get('message') or '')[:100]}"
        time.sleep(delay)
        delay = min(20.0, delay * 1.5)
    return None, "spn2-timeout"


def _status_of(err: str) -> int:
    m = re.match(r"(\d{3})", err)
    return int(m.group(1)) if m else 0


def archive_one(g: Guard, url: str, creds: tuple[str, str] | None
                ) -> tuple[str | None, int, str, str, str]:
    """提交一个目标，返回 (ts, http_status, capture_method, error, job_id)。

    有密钥走 SPN2（作业队列 + 状态轮询），没密钥退回匿名 GET /save 跟 302 拿 ts。
    两条口径写同一个 archive.csv：`capture_method` 分别是 spn2 / save_get / cdx_existing。
    """
    if creds:
        job, err = spn2_submit(g, url, creds)
        if not job:
            return None, _status_of(err), "spn2", err, ""
        ts, werr = spn2_wait(g, job, creds)
        return ts, 200, "spn2", werr, job
    ts, status, err = save_page(g, url)
    return ts, status, "save_get", err, ""


def targets_from_manifest(region: str | None, kind: str) -> list[dict]:
    out: list[dict] = []
    for m in C.read_csv(C.DOCS / "manifest.csv"):
        if m.get("status") != "ok":
            continue
        if region and m.get("region") != region:
            continue
        if kind in ("article", "all") and m.get("article_url"):
            out.append({"url": m["article_url"], "kind": "article",
                        "entity_type": "race", "entity_uid": m["race_uid"],
                        "announce_date": m.get("announce_date") or "",
                        "sha1": "", "bytes": m.get("article_bytes") or ""})
        if kind in ("attachment", "all") and m.get("attach_url") and m.get("source_kind") in ("docx", "doc"):
            path = C.DOCS / m["race_uid"] / f"attach.{m['attach_kind']}"
            sha1 = ""
            if path.exists():
                import hashlib

                sha1 = hashlib.sha1(path.read_bytes()).hexdigest()
            out.append({"url": m["attach_url"], "kind": "attachment",
                        "entity_type": "race", "entity_uid": m["race_uid"],
                        "announce_date": m.get("announce_date") or "",
                        "sha1": sha1, "bytes": m.get("attach_bytes") or ""})
    return out


def prune_docs(dry_run: bool = False) -> int:
    """删掉已经拿到存档地址的公告原件（红线 7：原件只作解析中间件，对外只给回放地址）。

    只按 archive.csv 的结论动刀：文章必须 success，公告若带 docx/doc 附件则附件也必须
    success；任一未存档就整条留着，绝不出现「本地没了、网上也没有」的断链。
    """
    if not (C.DOCS / "manifest.csv").exists():
        print("缺少 cache/docs/manifest.csv（先跑 pipeline/s2_fetch_docs.py）")
        return 1
    ok = {(r["target_url"], r["target_kind"]) for r in C.read_csv(C.ARCHIVE_CSV)
          if r.get("status") == "success"}
    keep: list[str] = []
    prune: list[str] = []
    for m in C.read_csv(C.DOCS / "manifest.csv"):
        if m.get("status") != "ok":
            continue
        uid = m["race_uid"]
        archivable = [(m.get("article_url") or "", "article")]
        if m.get("attach_url") and m.get("source_kind") in ("docx", "doc"):
            archivable.append((m["attach_url"], "attachment"))
        need = [t for t in archivable if t[0]]
        if need and all(t in ok for t in need):
            prune.append(uid)
        else:
            keep.append(uid)

    freed = files = 0
    for uid in prune:
        d = C.DOCS / uid
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if p.is_file():
                try:
                    freed += p.stat().st_size
                    files += 1
                except OSError:
                    pass
        if not dry_run:
            import shutil

            shutil.rmtree(d, ignore_errors=True)
    verb = "可清理" if dry_run else "已清理"
    print(f"{verb} {len(prune)} 个公告原件目录（{files} 个文件，{freed / 2 ** 20:.1f} MB）；"
          f"未存档保留 {len(keep)} 个")
    if keep[:5]:
        print("  保留示例：" + "、".join(keep[:5]))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S2b · 提交 Internet Archive")
    ap.add_argument("--kind", choices=["article", "attachment", "all"], default="all")
    ap.add_argument("--region", default=None, help="只提交该地区的公告（如 日本）")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true", help="只探测 CDX，不提交")
    ap.add_argument("--since", default=ARCHIVE_SINCE,
                    help=f"只存档该日（含）之后发布的公告，默认 {ARCHIVE_SINCE}；"
                         f"传 all 关闭此限制（补历史存档时才用）")
    ap.add_argument("--prune-docs", action="store_true",
                    help="只清理已存档的公告原件，不发请求（配合 --dry-run 先看清单）")
    a = ap.parse_args(argv)

    if a.prune_docs:
        return prune_docs(a.dry_run)

    if not (C.DOCS / "manifest.csv").exists():
        # 没抓到任何公告（缓存被清 / 当天无新增）不算失败：daily 链路里紧跟 S2，空手放行。
        print("cache/docs/manifest.csv 不存在：本批没有可提交的公告，跳过")
        return 0

    rows = targets_from_manifest(a.region, a.kind)
    # 存档只做往后：历史公告不再占用配额（口径见文件头 ARCHIVE_SINCE 注释）。
    since = "" if str(a.since).strip().lower() in ("all", "", "0") else str(a.since).strip()
    if since:
        before = len(rows)
        rows = [t for t in rows if (t.get("announce_date") or "") >= since]
        print(f"只存档 {since} 起的公告：{len(rows)} 个目标，历史 {before - len(rows)} 个不再提交"
              f"（页面直挂官网链接并标「未存档」）")
    # 「已存档就跳过」要认**累积表**，不能只认本机 cache：别的机器（CI / 另一台开发机）已经
    # 存过的文档，本机 cache 里没有记录，只读 cache 会把它们重抓一遍 —— 表现为每轮 20 个
    # 「成功」但 `a` 只是换了个更新的快照，白白消耗 IA 配额、还制造只有时间戳的提交。
    old = {(r["target_url"], r["target_kind"]): r
           for r in A.merge(C.read_csv(C.ARCHIVE_CSV) if C.ARCHIVE_CSV.exists() else [],
                            C.read_csv(A.REPO) if A.REPO.exists() else [])}
    attempts = C.read_json(ATTEMPTS, {}) or {}
    todo = []
    for t in rows:
        prev = old.get((t["url"], t["kind"]))
        if prev and prev.get("status") == "success":
            continue
        if attempts.get(t["url"], 0) >= a.max_attempts:
            continue
        todo.append(t)
    if a.limit:
        todo = todo[: a.limit]

    print(f"待提交 {len(todo)} 个（已有记录 {len(old)}，成功 "
          f"{sum(1 for r in old.values() if r.get('status') == 'success')}）")
    creds = spn2_creds()
    print(f"存档口径：{'SPN2（已鉴权）' if creds else '匿名 GET /save（未配置 IA_ACCESS_KEY）'}")
    if not todo:
        return 0

    g = Guard()
    done = success = failed = pending = 0
    try:
        for n, t in enumerate(todo, 1):
            ts = cdx_probe(g, t["url"])
            rec = {
                "target_url": t["url"], "target_kind": t["kind"],
                "entity_type": t["entity_type"], "entity_uid": t["entity_uid"],
                "status": "pending", "capture_method": "", "job_id": "",
                "snapshot_ts": "", "snapshot_url": "",
                "http_status": "", "mimetype": "", "sha1": t["sha1"], "bytes": t["bytes"],
                "submitted_at": C.now_iso(), "checked_at": C.now_iso(), "error": "",
            }
            if ts:
                rec.update(status="success", capture_method="cdx_existing", snapshot_ts=ts,
                           snapshot_url=f"https://web.archive.org/web/{ts}/{t['url']}")
                success += 1
            elif a.dry_run:
                rec.update(status="pending", error="dry-run")
                pending += 1
            else:
                ts, status, method, err, job = archive_one(g, t["url"], creds)
                rec["http_status"] = status
                rec["capture_method"] = method
                rec["job_id"] = job
                if ts:
                    rec.update(status="success", capture_method=method, snapshot_ts=ts,
                               snapshot_url=f"https://web.archive.org/web/{ts}/{t['url']}")
                    success += 1
                elif status == 401:
                    rec["error"] = err
                    old[(t["url"], t["kind"])] = rec
                    _flush(old, attempts)
                    print(f"\n{err}\n→ 整批停止。鉴权被拒，先核 IA_ACCESS_KEY / IA_SECRET_KEY，"
                          f"不许绕过（红线 7）。", file=sys.stderr)
                    return 4
                elif status == 429 or status == 509 or (status and 500 <= status < 600):
                    rec.update(status="pending", error=err)
                    pending += 1
                    m_ra = re.search(r"retry-after=(\d+)", err)
                    time.sleep(min(600.0, float(m_ra.group(1)) if m_ra else 60.0))
                elif status == 200 or status == 0:
                    # 提交被接受但没拿到 job/快照、或网络层空转：都算可重试，不判死
                    rec.update(status="pending", error=err)
                    pending += 1
                else:
                    rec.update(status="failed", error=err)
                    failed += 1

            attempts[t["url"]] = attempts.get(t["url"], 0) + 1
            old[(t["url"], t["kind"])] = rec
            done += 1
            if done % 20 == 0:
                _flush(old, attempts, absorb=not a.dry_run)
                print(f"  … {done}/{len(todo)}｜成功 {success} 失败 {failed} 待重试 {pending}"
                      f"｜间隔 {g.interval('web.archive.org'):.0f}s", flush=True)
    except RiskControlStop as e:
        print(str(e), file=sys.stderr)
        _flush(old, attempts, absorb=not a.dry_run)
        return 2

    _flush(old, attempts, absorb=not a.dry_run)
    total_ok = sum(1 for r in old.values() if r.get("status") == "success")
    ratio = total_ok / len(old) if old else 0
    print(f"\n本次 {done} 个：成功 {success} / 失败 {failed} / 待重试 {pending}")
    print(f"累计成功率 {ratio:.1%}（判据 ≥90%）→ {C.ARCHIVE_CSV}")
    print("跑完记得：python pipeline/netguard.py report")
    return 0 if ratio >= 0.9 else 3


if __name__ == "__main__":
    sys.exit(main())
