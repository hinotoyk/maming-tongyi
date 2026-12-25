#!/usr/bin/env python3
"""S5 · 组装实体 → 真源 `data/`（分桶 JSONL；站点产物由 s6c_split_public 拆出来）

输入  cache/*.csv（S3 / S4 的事实：races / entries / names / aliases / persons / horses /
      pedigree / jbis / jbis_profile / archive）+ cache/docs/manifest.csv + 覆盖层
      —— 经 `pipeline/facts.py` 一次性读成内存事实，**不再经过 sqlite**
输出（真源，入库）
  data/manifest.json                     版本 / 计数 / 桶清单 / 索引列定义 / carry
  data/horses|races|persons/{p}.jsonl    一桶一文件、一行一实体（按 uid 升序）
  data/index/{horses,races,persons}.jsonl 列表索引（列式，一行一行）
  data/index/recent.json                 赛事索引前 RECENT_N 行（首页用）
  data/search/all.json                   名称检索索引
  data/edit/names.json                   编辑台扁平行（马/赛事/骑/练混排，四栏名 + 简称 + 状态）
  data-src/state/cursors.json            已发布覆盖（news.last_date = 处理到哪天（本机游标高水位）/
                                         news.data_through = 真源内 max(announce_date) 供核对）

部署产物 `public/data/{kind}/{p}/{uid}.json` 由 `s6c_split_public.py` 从 data/ 拆出来，
本脚本一个字节都不写 public/。

口径（SCHEMA.md §4.2）：
  · 真源是分桶 JSONL：桶内一行一实体、按 uid 升序；改一匹马只动一行（git diff 精确到行）。
  · 桶名 p = uid[:2] 小写、非 [a-z0-9] → `_`（人物 j- / t- → j_ / t_），按 p 升序。
  · 实体里**没有任何时间戳**：同一份输入连跑两次，除 manifest.generated_at 外字节一致。
  · `sc` 在这一步现算（不落库），永远跟着 hk 走。
  · `curation` 的覆盖范围必须进 manifest —— 哪些地区校过、哪些没校，公开可查。
  · **并集（只增不删）**：落盘前先把上一版 data/ 读进内存，与本次 CSV 结果按 uid 取
    并集——只在本次 → 用本次的；只在旧真源 → 整条带过来；两边都有 → 标量字段一律取本次的、
    entries 按业务键（horse: race_uid / race: horse_uid）取并集、person.horses 取并集。
    旧真源来自另一台机器、另一份 cache/docs，比当前 CSV 旧是常态；全量重建会让旧缓存**静默**
    覆盖新数据。`carry` 记补录量。真要删数据用 `--no-carry`（唯一能删东西的开关）。
  · 断崖闸（shrink_guard）不在这一步：它判的是「真源 vs 已发布产物」，属于 s6c 的活。
    这里只留覆盖闸（公告日不许倒退），因为它防的是「真源被一份更旧的 CSV 覆盖」。
  · 详情 rev 2 起带**显示用名冗余**（race.entries.hn/jn/tn、horse.entries.rn/ad、
    person.horse_names）：赛事页/人物页不必为每个关联实体再发一次请求。权威值仍在
    被引用的实体里，schema 仍是 entity/v4，只把 `_meta.rev` 提到 2。
  · 并集之后这些冗余名**一律重算**（包括 horse 的首场字段 age/rating/lb/no/draw/gear/
    jockey_uid/trainer_uid/race_uid），否则会出现「entries 里有这场、首场字段指着旧的」。

用法
  python pipeline/s5_export.py                # 正常组装（与旧真源取并集）
  python pipeline/s5_export.py --no-carry     # 关闭并集：真的删数据时才用
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import facts as FT
import store as ST

# ── 已发布覆盖（data-src/state/cursors.json，入库）──────────────────────
# 这个文件回答「仓库里的产物覆盖到哪天」，不是「本机抓到哪天」——后者在
# cache/state/cursors.json（不入库，与 cache/docs 一起随 actions/cache 走）。
# 两者共用一个文件时有过一次死锁：本地跑得比 CI 远、却不敢推游标，一推 CI 就拿自己
# 那份只到 12-07 的 cache/docs 全量重导，12-08 之后的实体消失且游标已越过、永久空洞。
PUBLISHED = C.DATA_SRC / "state" / "cursors.json"
# 本机进度：与 cache/docs 同生共死（都在 actions/cache 里），是「这台机器确实处理到哪天」
# 的证据。比从产物反推准：处理过的一天可能整天没有新赛事（排位表 / 更新通知去重后为 0）。
LOCAL = C.CACHE / "state" / "cursors.json"
COVERAGE_NOTE = ("news.last_date = 已发布处理到的日期（取本机 cache/state/cursors.json 的高水位）；"
                 "news.data_through = 产物里最近一条公告日（库内 max(announce_date)，仅供核对）。"
                 "本机抓取进度见 cache/state/cursors.json（不入库）。")

# 分页顺序不再由导出侧算「加权轮转」：v4 的翻页顺序 = 索引行序（马匹按桶名 + uid，
# 赛事按 race_date 倒序，人物按 role + uid），前端直接按索引切片，不再复制一份 rows.json。
# 例外：/horses/ 页面逻辑装配全量索引后按「生年倒序 → 同生年按地区拼音分组 → uid」重排
# （front/pages/horses.ts，SCHEMA §4.2）；索引存储序不动。
SCHEMA = "names/v4"
INDEX_SCHEMA = "index/v4"
ENTITY_SCHEMA = "entity/v4"
EDIT_SCHEMA = "edit/v4"
# 编辑台的扁平行（edit/names.json）仍是「五条队列加权轮转」的旧顺序：
# 维护队列（curated 马）在前，其余马、赛事、骑手、练马师依次在后，每轮按 3/2/1/1/1 交错。
# 为什么不改成一类接一类：/edit/ 的表是混排的干活界面，逐类铺完要翻 100 多页才见到骑手；
# 交错能让第一页里四类都露脸。这份顺序只在编辑页内部使用，列表页翻页读的是 index/，
# 两者互不影响，所以这里的 WEIGHTS 不再需要与前端任何常量对齐。
WEIGHTS = (3, 2, 1, 1, 1)
# 编辑行的字段表：字段名就是页面 `Row` 类型的键名，顺序固定（改成别的顺序 = 前端错位）
EDIT_COLS = ["k", "uid", "cn", "f", "o", "e", "h", "s", "w", "a", "c", "cc", "st", "cls"]

# 详情文件的修订号：schema 仍是 entity/v4（下面这些字段全是**新增**，老读者按名取值不受影响），
# 但 `_meta.rev` 从 1 提到 2，前端/排查据此区分「带显示名冗余的产物」与初版。
ENTITY_REV = 2
RECENT_N = 20
ROLE_CN = {"jockey": "骑手", "trainer": "练马师"}
COUNTRY_CN = {
    "JPN": "日本", "USA": "美国", "CAN": "加拿大", "GBR": "英国", "IRL": "爱尔兰",
    "FRA": "法国", "DEU": "德国", "ITA": "意大利", "ESP": "西班牙", "AUS": "澳洲",
    "NZL": "新西兰", "ZAF": "南非", "BRA": "巴西", "ARG": "阿根廷", "CHL": "智利",
    "PER": "秘鲁", "URY": "乌拉圭", "KOR": "韩国", "SGP": "新加坡", "HKG": "中国香港",
    "CHN": "中国内地", "ARE": "阿联酋", "TUR": "土耳其", "SWE": "瑞典", "DNK": "丹麦",
    "NOR": "挪威", "FIN": "芬兰", "POL": "波兰", "CZE": "捷克", "HUN": "匈牙利",
    "AUT": "奥地利", "CHE": "瑞士", "BEL": "比利时", "NLD": "荷兰", "RUS": "俄罗斯",
    "IND": "印度", "MYS": "马来西亚",
    "HRV": "克罗地亚", "SAU": "沙特阿拉伯", "MAR": "摩洛哥",
}
SEX_CN = {"M": "雄", "F": "雌", "G": "骟"}


def primary_name(names: dict) -> str:
    """主名：港译 → 原文 → 英文 → 「—」。

    必须与 src/lib/data.ts 的 `primaryName()` 逐字一致（`names.hk || names.original ||
    names.en || '—'`）；索引里存的是这一条，页面就不再自己算主名，两边不会分叉。
    """
    return names.get("hk") or names.get("original") or names.get("en") or "—"


def bucket_of(uid: str) -> str:
    """uid → 桶名 p：取前两位小写，非 [a-z0-9] 一律换成 `_`。

    人物 uid 是 `j-xxx` / `t-xxx`，所以桶是 `j_` / `t_`（不能用 `-` 当目录名，部分工具会误判成选项）。
    uid 不足两位就给实际长度（`""` → `_`），不补位：桶名只是分片键，不是 uid 的一部分。
    """
    p = str(uid or "")[:2].lower()
    return "".join(ch if ("a" <= ch <= "z" or "0" <= ch <= "9") else "_" for ch in p) or "_"


def _digest(body) -> str:
    """内容的稳定指纹：排序序列化后取前 16 位。
    用来判断「这个文件跟上一次是不是真的同一个东西」，好让 _meta.updated 只在
    内容变化时前进（否则每天固定重写全部产物，git 里全是噪声）。"""
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def shrink_guard(out, merged_counts: dict[str, int], carry: dict[str, int] | None = None,
                 floor: float = 0.8, carry_off: bool = False) -> str | None:
    """**产物**断崖式缩水就拒绝导出。返回错误文案，None = 放行。

    为什么判的是「并集后的产物计数」而不是「库内计数」：导出本身已经不再按库全量重写，
    而是与上一版产物取并集（只增不删）。判库内计数会把两件完全不同的事混在一起：
      · 库缩了、产物不缩（CI 冷启动、cache/docs 空）——carry 已经兜住，**不该拦**；
      · 产物真会缩（--no-carry、并集源 public/data 丢失）——这才是 2026-11-30 那类事故。
    11-30 事故的保护目标现在由 carry 承担（并集后产物仍有 2,813 场），所以这道闸必须
    挪到并集之后、看最终产物。判库内计数的旧写法会把第一种情况误杀（库里 10 场 → 判 −99%），
    从而永远走不到 carry——闸在你最需要它放行的时候失效。

    阈值取 0.8：正常去重最狠的一次是 −3.2%（2,883 → 2,791 场），离 20% 还很远；
    真要做大规模删减，用 --allow-shrink 显式放行。
    """
    prev = C.read_json(out / "manifest.json", default=None)
    if not isinstance(prev, dict):
        return None                                  # 首次导出，没有可比基线
    old = prev.get("counts") or {}
    bad = []
    for key, label in (("races", "赛事"), ("horses", "马匹"), ("persons", "人物")):
        before, after = old.get(key), merged_counts.get(key)
        if not isinstance(before, int) or before <= 0 or not isinstance(after, int):
            continue
        if after < before * floor:
            bad.append(f"  · {label}：{before:,} → {after:,}（−{100 - after * 100 / before:.0f}%）")
    if not bad:
        return None
    carry = carry or {}
    if carry_off:
        note = "  并集补录：关（--no-carry）——补录必然为 0，产物只跟着当前库走"
    else:
        note = (f"  并集补录：马 {carry.get('horses', 0)} · 赛 {carry.get('races', 0)} · "
                f"人 {carry.get('persons', 0)}"
                + ("（全 0 = 旧产物里没有可补的实体）"
                   if not any(carry.get(k) for k in ("horses", "races", "persons")) else
                   "（补录已经算进上面的数字，仍缩水说明库和旧产物同时少了）"))
    return ("✗ 拒绝导出：本次**产物**比上次 manifest 少了 20% 以上，这次是真的会删数据\n"
            + "\n".join(bad)
            + "\n" + note
            + "\n  排查：\n"
              "    · --no-carry 是否被误开？（它会关掉并集，产物只跟着当前库走）\n"
              "    · public/data 是否被清空/丢失？（并集源没了，carry 只能是 0）\n"
              "    · 确认是有意删减（去重、清洗）再加 --allow-shrink 重跑。")


def local_cursor_news() -> str | None:
    """本机 `cache/state/cursors.json` 的 news.last_date；读不到就不是一份证据（返回 None）。

    冷启动（全新 checkout、缓存没恢复）时这个文件不存在，绝不能拿「库内公告日」顶替成
    「处理到哪天」——那会让覆盖声明跟着库一起倒退。
    """
    doc = C.read_json(LOCAL, default=None)
    v = ((doc.get("news") or {}).get("last_date") if isinstance(doc, dict) else None)
    try:
        date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return str(v)


def _fmt_days(days: list[str], cap: int = 10) -> str:
    """日子列表：超过 cap 天只列前 cap 天 + 总数（缺口几十天时不该糊满一屏）。"""
    if len(days) <= cap:
        return "、".join(days)
    return "、".join(days[:cap]) + f" 等 {len(days)} 天"


def _hole_hint(dates: list[str]) -> None:
    """最近 30 天里「夹在中间的无公告日」：只打印一行提示，绝不因此返回非零。

    为什么要提示而不拒绝：上游确实有整天没有公告的日子（非赛马日）。把它当错误会天天
    误报，久了这道闸就会被 `--allow-*` 绕过、失去意义。首尾不完整不算空洞（窗口切出来的）。
    """
    if len(dates) < 2:
        return
    have = set(dates)
    today = date.today()
    start = today - timedelta(days=29)
    present = sorted(d for d in have if date.fromisoformat(d) >= start)
    if len(present) < 2:
        return
    lo, hi = date.fromisoformat(present[0]), date.fromisoformat(present[-1])
    holes = [(lo + timedelta(days=i)).isoformat() for i in range(1, (hi - lo).days)
             if (lo + timedelta(days=i)).isoformat() not in have]
    if holes:
        print(f"  · 提示：最近 30 天有 {len(holes)} 个无公告日"
              f"（上游可能整天无公告，不阻断）：{_fmt_days(holes)}")


def coverage_gate(dates: list[str], allow_regress: bool) -> str | None:
    """覆盖不倒退闸。返回拒绝文案，None = 放行。

    比较的是**同一种量**：已发布的 `news.data_through`（产物里最近一条公告日） vs 本次
    库内的 `max(announce_date)`。此前错拿 `news.last_date`（处理到哪天）来比，处理过但
    整天没有新赛事的那几天（排位表 / 更新通知去重后为 0）会被误判成「数据少了」，
    正常导出被自己的闸拦下——两件事必须分开存、分开比。

    为什么必须在 rmtree 之前：导出是「按当前库全量重写 public/data」，库里真的缺了那几天，
    实体就会跟着消失，没有第二次机会。
    """
    prev = C.read_json(PUBLISHED, default=None)
    prev_news = (prev.get("news") or {}) if isinstance(prev, dict) else {}
    prev_pub = prev_news.get("last_date") or "—"
    prev_dt = prev_news.get("data_through")
    try:
        prev_day = date.fromisoformat(str(prev_dt))
    except (TypeError, ValueError):
        prev_day = None                      # 文件缺失 / 结构不对 → 没有基线，跳过闸

    _hole_hint(dates)                        # 提示与拦停是两件事，先提示

    new_cov = max(dates) if dates else None
    if new_cov is None or prev_day is None:
        return None                          # 库内还没数据：交给 shrink_guard 判空库
    new_day = date.fromisoformat(new_cov)
    if new_day >= prev_day or allow_regress:
        return None

    have = set(dates)
    missing = [d.isoformat() for d in
               (new_day + timedelta(days=i) for i in range(1, (prev_day - new_day).days + 1))
               if d.isoformat() not in have]
    return ("✗ 拒绝导出：本次产物里最近一条公告只到 "
            f"{new_cov}，低于已发布的 data_through {prev_dt}\n"
            f"  已发布覆盖：处理到 {prev_pub} / 公告至 {prev_dt}\n"
            f"  · 缺 {_fmt_days(missing)}（这 {len(missing)} 天在库内没有任何公告）\n"
            "  本机的 cache/docs 不完整。先补历史再导出：\n"
            f"      python pipeline/daily.py --pipeline news --days {(prev_day - new_day).days}\n"
            "  确认是要主动回退覆盖范围（删数据），加 --allow-regress 重跑。")


def write_published(dates: list[str]) -> None:
    """把「已发布覆盖」写回 data-src/state/cursors.json —— 高水位，只增不减。

    `last_date` = 处理到哪天，取 `max(旧 published, 本机 cache/state cursor)`：
    本机游标与 cache/docs 同生共死，是「确实处理过」的证据；冷启动读不到就沿用旧值，
    绝不拿 `data_through` 顶替（那会让覆盖声明倒退）。
    `data_through` = 产物里最近一条公告日，仅供核对，不当作处理进度。
    runs / simulcast 原样保留（simulcast 不进这张库，由它自己的实现管）。
    除 published_at / updated_at 外一字未变就整份不重写——否则每天一次纯噪声提交。
    """
    doc = C.read_json(PUBLISHED, default=None)
    old = doc if isinstance(doc, dict) else {}
    old_news = old.get("news") if isinstance(old.get("news"), dict) else {}
    old_date = old_news.get("last_date") or None

    data_through = max(dates) if dates else (old_news.get("data_through") or None)
    local = local_cursor_news()
    if local:
        new_date = max(str(old_date), local) if old_date else local
    elif old_date:
        new_date = old_date                 # 冷启动：没有新证据，声明原地不动
    else:
        new_date = data_through             # 首次导出唯一的可用值
    if not new_date:
        return                               # 既没处理进度也没数据：不造一个空声明出来

    advanced = new_date != old_date
    today = C.today()
    # 没前进时沿用旧值；旧文件里还没有 published_at（首次迁移成新结构）就退回它自己的
    # updated_at 日期，而不是硬写「今天发布」——那会凭空造出一条没发生过的发布记录。
    keep_pub = old_news.get("published_at") or str(old.get("updated_at") or "")[:10] or today
    new = {
        "news": {"last_date": new_date, "data_through": data_through,
                 "runs": old_news.get("runs", 0),
                 "published_at": today if advanced else keep_pub},
        "simulcast": old.get("simulcast") if isinstance(old.get("simulcast"), dict) else {},
        "updated_at": C.now_iso() if advanced else old.get("updated_at", today),
        "_meta": {"schema": "coverage/v1", "note": COVERAGE_NOTE},
    }

    def core(d: dict) -> str:
        """去掉两个时间戳后的稳定序列化，用来判断「这份声明实质变了没有」。"""
        d = json.loads(json.dumps(d, ensure_ascii=False))
        d.pop("updated_at", None)
        for k in ("news", "simulcast"):
            if isinstance(d.get(k), dict):
                d[k].pop("published_at", None)
                d[k].pop("updated_at", None)
        return json.dumps(d, sort_keys=True, ensure_ascii=False)

    if core(new) == core(old):
        return
    C.write_json(PUBLISHED, new)
    print(f"已发布覆盖：处理到 {old_date or '—'} → {new_date}，公告至 {data_through or '—'}"
          + ("" if advanced else "（处理进度未前进，仅同步文件结构）"))


# ── 并集（只增不删）─────────────────────────────────────────────────────
# 为什么要并集：输入 cache/*.csv 由 cache/docs（gitignore，每台机器各一份）解析而来。
# 同一份真源会被「不同机器、不同完整度的 cache」反复组装：CI 的缓存可能比本地旧，本地也可能比
# CI 旧。如果每次都按当前 CSV 全量重写，旧缓存会把新数据**静默**覆盖掉——`shrink_guard`
# 阈值是 −20%，单日增量只占 0.04%，永远不触发。并集之后，旧真源里多出来的实体只可能被
# `--no-carry` 显式删掉，「静默丢数据」这件事从机制上不再可能。
KINDS = (("horses", "horse"), ("races", "race"), ("persons", "person"))


def merged_uids(p: Path | None = None) -> set[str]:
    """`entity-merges.json` 里所有被并掉的 uid（`merge` 数组）。

    并集会把旧产物里的实体整条带回来，其中包括这些「归一之前的旧写法」。它们本该只作为
    `name` 的非主名行存在，再变回独立实体会让同一个人出现两条、各自分掉一半名单，
    所以载入旧产物时就跳过它们（不是靠导出后再删）。
    """
    doc = C.read_json(p or (C.DATA_SRC / "entity-merges.json"), default=None)
    out: set[str] = set()
    if not isinstance(doc, dict):
        return out
    for ent in (doc.get("entries") or {}).values():
        if isinstance(ent, dict):
            out.update(u for u in (ent.get("merge") or []) if isinstance(u, str) and u)
    return out


def union_entries(db_es: list[dict], prev_es: list[dict], key: str, label: str) -> list[dict]:
    """entries 按业务键取并集：同键取 DB 那条，只有一边有就保留。

    同键出现两次在正常产物里不可能（DB 侧有主键、旧产物侧是上次导出按 key 唯一写出的）。
    真出现就留 DB 那条并告警一次：悄悄去重会把上游的归一问题藏起来。
    """
    out: dict[str, dict] = {}
    for e in db_es:
        out[str(e.get(key) or "")] = e
    dup_db = len(db_es) - len(out)
    dup_prev = len(prev_es) - len({str(e.get(key) or "") for e in prev_es})
    if dup_db or dup_prev:
        print(f"  · 警告：{label} 的 entries 里 {key} 有重复（本次 {dup_db} / 旧 {dup_prev}），"
              f"同键只留 DB 那条")
    # 先放 DB 的（dict 插入序 = DB 顺序），再补旧产物独有的
    for e in prev_es:
        out.setdefault(str(e.get(key) or ""), e)
    return list(out.values())


def _race_entries_key(e: dict) -> tuple:
    """赛事 entries 的排序键 = 鞍号 `no` 升序。

    不用「鞍号 + horse_uid」当键：同一场里鞍号重复是真实存在的（实测 173 组，其中 1822 行
    鞍号为空全挤在 NULL 那一组），加第二键会把这些行的相对顺序打乱、整份产物跟着漂。
    SQL 的 `ORDER BY saddle_no` 把 NULL 排最前，这里照抄，靠稳定排序保住其余同键的原有顺序。
    """
    n = e.get("no")
    if n is None:
        return (0, 0.0)
    try:
        return (1, float(n))
    except (TypeError, ValueError):
        return (2, str(n))


def _carry_archive(cur: dict, old: dict) -> int:
    """`source.{article,attachment}.archive_url` 只增不减：本次没有存档就沿用上一版的。返回沿用条数。

    为什么必须单独特判：`archive.csv` 在 `cache/` 里（不入库），换机器或 CI 冷启动时它可能
    是空的、或只有几十条。按「标量一律取 DB」处理，就会把**已有**的归档地址整批写成空串；
    而 `entries[*].a` 是从 race 的 `archive_url` 派生的 —— 2026-12-11 CI 首跑就是这么把真源里
    2,057 条 `a` 砍到 847 条的（本地 archive.csv 59 条 vs CI 23 条）。

    只在**同一篇公告**（`url` 相同）时才沿用：同一场赛事可能有多篇公告，把另一篇的快照贴到
    这场上会让出处指错地方，那种情况宁可留空、由页面显示「原件未存档」。
    """
    cs = cur.get("source") or {}
    os_ = old.get("source") or {}
    kept = 0
    for kind in ("article", "attachment"):
        c = cs.get(kind) or {}
        o = os_.get(kind) or {}
        if c.get("archive_url") or not o.get("archive_url"):
            continue
        if (c.get("url") or "") != (o.get("url") or ""):
            continue
        c["archive_url"] = o["archive_url"]
        cs[kind] = c
        kept += 1
    if kept:
        cur["source"] = cs
    return kept


def retired_horse_uids(prev: dict[str, dict]) -> set[str]:
    """旧真源里应被跳过的占位马 uid（`unk-*`）。

    `unk-` 是解析名单时没拿到产地/出处时造的临时 uid（`origin_meta("")`）。2026-12-25 起
    `s3_parse.resolve_unknown_horses` 已把它们按同名并回正规实体，或按赛区补成 `hk-` / `sin-`；
    并集若把旧产物里的 `unk-*` 整条搬回来，脏实体和带脚注符号的旧马名（如 `美麗同享 @`）就会重新出现，
    旧赛事 entries / announcements / 人物关联里的 `unk-*` 引用也会跟着留下。载入旧产物时统一跳过。
    """
    return {uid for uid in prev if str(uid).startswith("unk-")}


def _filter_announcements(anns: list | None, retired: set[str]) -> list:
    """去掉公告分组里指向已退役占位马的名单行；整组空了就丢弃该组。"""
    out: list = []
    for a in anns or []:
        if not isinstance(a, dict):
            continue
        aes = [e for e in (a.get("entries") or [])
               if isinstance(e, dict) and str(e.get("horse_uid") or "") not in retired]
        if not aes:
            continue
        out.append(dict(a, entries=aes))
    return out


def merge_horses(db: list[dict], prev: dict[str, dict],
                 retired: set[str] | None = None) -> tuple[list[dict], int]:
    """马匹并集：标量字段一律取 DB，entries 按 `race_uid` 取并集。返回 (列表, 补录数)。

    旧产物里的 `unk-*` 占位马不补录（见 `retired_horse_uids`）。
    """
    retired = retired or set()
    got = {h["uid"]: h for h in db}
    carried = 0
    for uid in sorted(prev):
        if uid in retired:
            continue
        old = prev[uid]
        cur = got.get(uid)
        if cur is None:
            got[uid] = old                           # 整条带过来，派生字段稍后统一重算
            carried += 1
            continue
        es = union_entries(cur.get("entries") or [], old.get("entries") or [],
                           "race_uid", f"马 {uid}")
        es.sort(key=lambda e: str(e.get("race_uid") or ""))
        cur["entries"] = es
    return sorted(got.values(), key=lambda h: str(h["uid"])), carried


def _carry_announcements(cur: dict, old: dict, retired: set[str] | None = None) -> None:
    """按 doc_url 合并上一版的 announcements：本次有该篇就用本次的，旧版独有的整组带过来。

    本轮 cache/docs 完整度可能不如上一版（见模块头），旧版里某篇公告的名单组不能因为
    本次没解析到就消失。`cur` 完全没有分组时（旧 cache 没 doc_entries.csv）直接沿用旧版。
    """
    old_as = old.get("announcements")
    if not isinstance(old_as, list) or not old_as:
        return
    old_as = _filter_announcements(old_as, retired or set())
    cur_as = cur.get("announcements")
    if not isinstance(cur_as, list) or not cur_as:
        cur["announcements"] = old_as
        return
    have = {str(a.get("doc_url") or "") for a in cur_as if isinstance(a, dict)}
    extra = [a for a in old_as
             if isinstance(a, dict) and str(a.get("doc_url") or "") not in have]
    if not extra:
        return
    cur["announcements"] = sorted(list(cur_as) + extra,
                                  key=lambda a: (str(a.get("announce_date") or ""),
                                                 str(a.get("doc_url") or "")))


def merge_races(db: list[dict], prev: dict[str, dict],
                retired: set[str] | None = None,
                merged_away: set[str] | None = None) -> tuple[list[dict], int, int]:
    """赛事并集：标量字段取 DB，entries 按 `horse_uid` 取并集、按鞍号升序。

    唯一的例外是 `source.*.archive_url` —— 它只增不减（见 `_carry_archive`）。
    旧产物里的 `unk-*` 名单行跳过；旧赛事若只剩这类行（如 2022 年 3 场纯名单公告）
    说明新解析已判它为空壳，不再补录。被本次 dedupe 合并掉的旧 uid 也跳过。
    返回 (列表, 补录数, 沿用存档条数)。
    """
    retired = retired or set()
    merged_away = merged_away or set()
    got = {r["uid"]: r for r in db}
    carried = 0
    kept_arch = 0
    for uid in sorted(prev):
        if uid in merged_away:
            continue
        old = prev[uid]
        old_es = [e for e in (old.get("entries") or [])
                  if str(e.get("horse_uid") or "") not in retired]
        cur = got.get(uid)
        if cur is None:
            if not old_es:
                continue
            old = dict(old, entries=old_es)
            if old.get("announcements"):
                old["announcements"] = _filter_announcements(old.get("announcements"), retired)
            got[uid] = old
            carried += 1
            continue
        kept_arch += _carry_archive(cur, old)
        # 已有赛事：旧独有名单行只在「来自本次没有的那篇旧公告」时才带回。
        # 否则就是同一篇公告被重新解析后按新口径剔掉的行（後備名單 / 退出 / 分段标题），
        # 无脑并集会把它们搬回来，还会让 announcements 不覆盖并集 entries（check_data H 报错）。
        cur_uids = {str(e.get("horse_uid") or "") for e in cur.get("entries") or []}
        extra = [e for e in old_es if str(e.get("horse_uid") or "") not in cur_uids]
        if extra:
            new_docs = {str(a.get("doc_url") or "") for a in (cur.get("announcements") or [])
                        if isinstance(a, dict)}
            keep_uids: set[str] = set()
            for a in old.get("announcements") or []:
                if not isinstance(a, dict):
                    continue
                du = str(a.get("doc_url") or "")
                if du and du not in new_docs:
                    keep_uids.update(str(e.get("horse_uid") or "")
                                     for e in a.get("entries") or [] if isinstance(e, dict))
            extra = [e for e in extra if str(e.get("horse_uid") or "") in keep_uids]
        else:
            extra = []
        es = union_entries(cur.get("entries") or [], extra,
                           "horse_uid", f"赛事 {uid}")
        es.sort(key=_race_entries_key)
        cur["entries"] = es
        _carry_announcements(cur, old, retired)
    # 顺序：race_date 倒序 + uid 升序（NULL 日期的排最后，与 SQL 的 DESC 一致）。
    # 两次稳定排序：先 uid 升序，再按日期倒序，同日内自然是 uid 升序。
    out = sorted(got.values(), key=lambda r: str(r["uid"]))
    out.sort(key=lambda r: str(r.get("race_date") or ""), reverse=True)
    return out, carried, kept_arch


def prune_carried_orphans(races: list[dict], horses: list[dict], persons: list[dict],
                          fresh_horses: set[str], fresh_persons: set[str]) -> int:
    """裁掉并集从旧真源带回来、但本轮解析已不再产出的孤儿实体。返回裁掉的实体数。

    旧版解析把後備名單/分段标题/表头当成马或人物（`WORLD FAMOUS (FR)`、`t-109`、`j-jockey`）。
    新解析已不再产出，但并集仍会把它们整条搬回来，挂在旧人物的 `horses` 或旧赛事的关联里。
    只裁「旧版独有」的实体：本轮产出的实体（含历史种子、人工覆盖）一律不动。
    """
    ref_h: set[str] = set()
    ref_p: set[str] = set()
    for r in races:
        groups = [r.get("entries") or []]
        groups += [a.get("entries") or [] for a in (r.get("announcements") or [])
                   if isinstance(a, dict)]
        for es in groups:
            for e in es:
                hu = str(e.get("horse_uid") or "")
                if hu:
                    ref_h.add(hu)
                for k in ("jockey_uid", "trainer_uid"):
                    pu = e.get(k)
                    if pu:
                        ref_p.add(str(pu))
    for h in horses:
        for e in h.get("entries") or []:
            for k in ("jockey_uid", "trainer_uid"):
                pu = e.get(k)
                if pu:
                    ref_p.add(str(pu))

    gone_h = {str(h["uid"]) for h in horses
              if str(h["uid"]) not in fresh_horses and str(h["uid"]) not in ref_h}
    if gone_h:
        horses[:] = [h for h in horses if str(h["uid"]) not in gone_h]
        for p in persons:
            if gone_h & {str(u) for u in (p.get("horses") or [])}:
                p["horses"] = [str(u) for u in (p.get("horses") or [])
                               if str(u) not in gone_h]
    gone_p = {str(p["uid"]) for p in persons
              if str(p["uid"]) not in fresh_persons
              and not (p.get("horses") or [])
              and str(p["uid"]) not in ref_p}
    if gone_p:
        persons[:] = [p for p in persons if str(p["uid"]) not in gone_p]
    # 马匹 entries 引用的赛事必须还在最终赛事列表里（被合并/剔除的旧 race 不能留在马匹页）
    race_uids = {str(r["uid"]) for r in races}
    for h in horses:
        es = h.get("entries") or []
        kept_es = [e for e in es if str(e.get("race_uid") or "") in race_uids]
        if len(kept_es) != len(es):
            h["entries"] = kept_es
    return len(gone_h) + len(gone_p)


def _merged_away_uids() -> set[str]:
    """已被 s3b 归一掉的人物 uid（identity_map.csv 的 old_uid）。

    这些 uid 是「改名/合并前的旧身份」：s3b 已经把它们并进主 uid，产物里不该再有独立实体。
    如果旧真源里还留着它们，并集补录会把它们整条搬回来，于是同港译出现两页
    （check_data 报「同港译多实体未处理」，而 s3b 根本看不到它们、也进不了复核队列）。
    """
    path = C.CACHE / "identity_map.csv"
    if not path.exists():
        return set()
    return {str(r.get("old_uid") or "").strip() for r in C.read_csv(path)
            if str(r.get("old_uid") or "").strip()}


def merged_away_race_uids() -> set[str]:
    """被 s3_parse 的 dedupe_same_race 并进主记录的旧 race_uid（cache/race_merges.csv）。

    并集若把旧产物里的碎片场次带回来，比赛列表会多出一场只有 1 匹马的假赛事
    （如 2024 打吡第三階段报名公告），所以旧产物里这些 uid 不再补录。
    """
    path = C.CACHE / "race_merges.csv"
    if not path.exists():
        return set()
    return {str(r.get("old_uid") or "").strip() for r in C.read_csv(path)
            if str(r.get("old_uid") or "").strip()}


def merge_persons(db: list[dict], prev: dict[str, dict],
                  retired: set[str] | None = None) -> tuple[list[dict], int]:
    """人物并集：标量字段取 DB，关联马匹取 `sorted(set(旧 ∪ 新))`。

    已被归一的旧 uid 不补录（见 `_merged_away_uids`）；已退役的占位马 uid 从关联里滤掉。
    """
    retired = retired or set()
    got = {p["uid"]: p for p in db}
    gone = _merged_away_uids()
    carried = 0
    for uid in sorted(prev):
        if uid in gone:
            continue
        old = prev[uid]
        old_horses = [str(u) for u in (old.get("horses") or []) if str(u) not in retired]
        cur = got.get(uid)
        if cur is None:
            got[uid] = dict(old, horses=old_horses)
            carried += 1
            continue
        cur["horses"] = sorted({str(u) for u in (cur.get("horses") or [])}
                               | set(old_horses))
    return sorted(got.values(), key=lambda p: (str(p.get("role") or ""), str(p["uid"]))), carried


def link_counterparts(persons: list[dict]) -> None:
    """同港译跨角色互链：一个人可能既是骑手又是练马师（Donnacha O'Brien）。

    按 P0 的口径不并成一条（role 是 person 的主键维度），但两页要互链。
    并集之后人物集合变了，必须整批重算——抽成函数是为了「DB 侧」与「并集侧」共用同一份逻辑，
    两处各写一遍迟早会分叉。结果排序，不迭代无序 set。
    """
    def key_of(p: dict) -> str | None:
        hk = (p.get("names") or {}).get("hk")
        if not hk:
            return None
        try:
            return C.norm_key(C.simplified(hk))
        except Exception:
            return C.norm_key(hk)

    hk_role: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for p in persons:
        k = key_of(p)
        if k:
            hk_role[k][p["role"]].append(p["uid"])
    for p in persons:
        k = key_of(p)
        other = "trainer" if p["role"] == "jockey" else "jockey"
        p["counterpart"] = (sorted(u for u in hk_role[k].get(other, []) if u != p["uid"])
                            if k else [])


def refresh_derived(races: list[dict], horses: list[dict], persons: list[dict],
                    archive_of: dict[str, str | None],
                    article_of: dict[str, str | None] | None = None,
                    archive_url: dict[str, str] | None = None) -> None:
    """并集之后，用合并好的三个列表**重建**所有显示用冗余字段。

    为什么必须重算：并集改动了 entries/horses，旧的 `rn/ad/a`（马匹侧）与 `hn/jn/tn`
    （赛事侧）还是各自按原来那一半算出来的，留着就自相矛盾——典型症状是「entries 里有这场，
    而首场字段（race_uid / age / rating…）还指着上一版的另一场」。
    映射一律按 uid 升序构建、结果排序后写出：同一份输入连跑两次，字节必须完全一致。
    """
    by_uid = lambda items: sorted(items, key=lambda x: str(x["uid"]))  # noqa: E731
    horse_label = {h["uid"]: primary_name(h.get("names") or {}) for h in by_uid(horses)}
    person_label = {p["uid"]: primary_name(p.get("names") or {}) for p in by_uid(persons)}
    race_label = {r["uid"]: primary_name(r.get("names") or {}) for r in by_uid(races)}
    race_announce = {r["uid"]: r.get("announce_date") for r in by_uid(races)}

    # 公告存档地址：DB 的 archive 表优先（本地新算的值不许被旧值冲掉）；库里没有的（被并集
    # 带回来的那场、或库里没存档但旧产物有的）退回旧产物 race 自带的 source.article.archive_url。
    arch = dict(archive_of)
    for r in by_uid(races):
        if arch.get(r["uid"]):
            continue
        url = ((r.get("source") or {}).get("article") or {}).get("archive_url")
        arch[r["uid"]] = url or None

    def person_label_of(uid: str | None) -> str | None:
        return person_label.get(uid) if uid else None

    for r in races:
        # 地区是场地的纯函数：并集带回来的旧行也按场地重算，否则一份产物里
        # 新算的行与旧行会各说各话（「英國新市場馬場 · 日本」就是这么来的）。
        vc = C.venue_country_of(r.get("venue"))
        if vc:
            r["venue_country"] = vc
        r["entries"] = [dict(e, hn=horse_label.get(e.get("horse_uid")) or "—",
                             jn=person_label_of(e.get("jockey_uid")),
                             tn=person_label_of(e.get("trainer_uid")))
                        for e in r.get("entries") or []]

    for h in horses:
        es = sorted(h.get("entries") or [], key=lambda e: str(e.get("race_uid") or ""))
        out = []
        for e in es:
            ru = e.get("race_uid")
            # 每条名单的出处（ad 公告日 / au 原站 / a 存档）在 DB 组装时已按该条自己的
            # doc_url 落好；并集带回来的旧行也带着上一版的出处。这里只补缺，不再拿
            # 「该场主公告」整批覆盖 —— 覆盖会把只在 報名名單 里出现的马指到 最後宣佈
            # 那篇（点原站查无此马，如 試金石 / BASANITE）。
            au = e.get("au") or (article_of or {}).get(ru)
            ad = e.get("ad") or race_announce.get(ru)
            a = archive_url.get(au) if (archive_url and au) else None
            if a is None and e.get("au") == au:
                a = e.get("a")
            out.append(dict(e, a=a,
                            rn=race_label.get(ru) or "—",
                            ad=ad, au=au))
        h["entries"] = out
        # 首场字段 = entries[0]（按 race_uid 升序的第一条）。并集后 entries 变了，必须重取，
        # 否则会出现「entries 里有这场，首场字段却指着旧的」。
        first = h["entries"][0] if h["entries"] else {}
        for k in ("age", "rating", "lb", "no", "draw", "gear",
                  "jockey_uid", "trainer_uid", "race_uid"):
            h[k] = first.get(k)

    for p in persons:
        hs = sorted({str(u) for u in (p.get("horses") or [])})
        p["horses"] = hs
        p["horse_names"] = [horse_label.get(u) or "—" for u in hs]
    link_counterparts(persons)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S5 · 导出列表索引 + 一实体一文件 + manifest + 搜索索引")
    ap.add_argument("--quiet", action="store_true", help="只打印结果行")
    ap.add_argument("--char-shards", action="store_true",
                    help="额外生成按首字分片的 search/name-*.json（体积翻倍，默认关）")
    ap.add_argument("--allow-shrink", action="store_true",
                    help="允许**产物**比上次 manifest 少 20%% 以上（去重/清洗时用）")
    ap.add_argument("--allow-regress", action="store_true",
                    help="允许已发布覆盖倒退（主动删数据时用；默认拒绝）")
    ap.add_argument("--no-carry", action="store_true",
                    help="关闭并集补录：按当前 CSV 全量重写真源 data/，旧真源里多出来的实体会被删除。"
                         "只在**有意删数据**时用（修好解析后重导、删掉一场错误的赛事、清理脏实体）；"
                         "误用会让真源比 CSV 还旧，且下一轮正常导出也补不回来（旧真源已经没了）")
    a = ap.parse_args(argv)
    char_shards = a.char_shards

    # 事实全部来自 CS(V) —— 一次装载，s5 不再碰 sqlite（见 facts.py 的说明）
    F = FT.load()
    if not F.races:
        print("缺少 cache/races.csv（先跑 python pipeline/s3_parse.py）")
        return 1

    # 先查覆盖闸，再动 data/。**断崖闸不在这里**：它判的是「真源 vs 已发布产物」，
    # 属于 s6c 的活；这里挡的是「真源被一份更旧的 CSV 覆盖」。
    # 并集模式（默认）会把上一版的赛事整场带过来，产物覆盖不会因本机 cache 较旧而倒退；
    # 只有 `--no-carry` 才真的按当前 CSV 全量重写，才需要这道闸。
    cov_dates = F.announce_dates()
    if a.no_carry:
        err = coverage_gate(cov_dates, a.allow_regress)
        if err:
            print(err)
            return 1
    names = F.names

    # 血统：JBIS 结果留在 cache/jbis.csv（原件不入库）
    jbis = F.jbis

    # 公告页 / 附件的存档地址：有回放地址就用，没有就留空
    archive = F.archive
    doc_meta = F.doc_meta

    # 赛事公告的存档地址：entries[*].a 用。空串（没存档）一律写 null ——
    # 空串会被前端当成「有地址」，与「没存档」分不开。
    # 按**每场**的 article_url 算（同 §race.source，见下面 races 的注释）；老行没有
    # article_url 时才退回公告级 manifest。
    race_archive: dict[str, str | None] = {}
    race_article: dict[str, str | None] = {}
    for r in sorted(F.races, key=lambda x: x["race_uid"]):
        url = r["article_url"] or (doc_meta.get(r["race_uid"]) or {}).get("article_url") or ""
        race_archive[r["race_uid"]] = archive.get(url) or None
        race_article[r["race_uid"]] = url or None

    # 每条名单出自哪一篇公告（entries.csv 的 doc_url → 该篇的公告日）。
    # 同一场赛事被两篇公告覆盖时（報名馬匹名單 + 最後宣佈、獲選名單更新版等）会并成一场，
    # 而 race.article_url 只留主记录那一篇。出处必须落回名单真正出现的那篇，否则马匹页
    # 「原站」点过去找不到这匹马 —— 实测 11,356 条名单的 doc_url ≠ 该场 article_url
    # （例：試金石 / BASANITE 只在 2017-10-30 報名名單，不在 2017-11-02 最後宣佈）。
    doc_date: dict[str, str] = {}
    for m in doc_meta.values():
        u = (m.get("article_url") or "").strip()
        if u and m.get("announce_date"):
            doc_date.setdefault(u, str(m["announce_date"]))
    entry_doc: dict[tuple[str, str], str] = {}

    # ── 显示用冗余（entity/v4 rev 2）──────────────────────────────────
    # 赛事页要显示每匹马的**马名**、骑师名、练马师名；马匹页要显示每场的赛事名与公告日。
    # 这些值的权威副本仍在 horses / races / persons 三个列表里，详情只是各带一份显示用副本，
    # 省掉「列表页为每个关联实体再发一次请求」（一场 18 匹就是 54 次额外请求）。
    # 映射一律按 uid 升序构建、只读已装载的事实，不迭代无序 set：
    # 同一份 CSV 连跑两次，这些字段的字节必须完全相同。
    horse_label = {r["horse_uid"]: primary_name(names.get(("horse", r["horse_uid"])) or {})
                   for r in F.horses}
    person_label = {r["person_uid"]: primary_name(names.get(("person", r["person_uid"])) or {})
                    for r in sorted(F.persons, key=lambda x: x["person_uid"])}
    race_label = {r["race_uid"]: primary_name(names.get(("race", r["race_uid"])) or {})
                  for r in sorted(F.races, key=lambda x: x["race_uid"])}
    race_announce = {r["race_uid"]: r["announce_date"] for r in F.races}

    def person_label_of(uid: str | None) -> str | None:
        """骑师/练马师的显示名：无 uid 或该 uid 不在 person 里 → null（不是空串）。

        person_label 里查得到就照主名规则给（该人物没有任何名栏时是 `—`），
        查不到则是「引用了一个不存在的人」，这种多半是归一改 uid 时漏改，写 null 让页面显示「—」。
        """
        return person_label.get(uid) if uid else None

    entries_by_race: dict[str, list[dict]] = defaultdict(list)
    entries_by_horse: dict[str, list[dict]] = defaultdict(list)
    for e in F.entries:
        # 键名与键序都照旧（产物的字节取决于键序，别顺手重排）
        row = {
            "no": e["no"], "draw": e["draw"], "gear": e["gear"],
            "horse_uid": e["horse_uid"], "jockey_uid": e["jockey_uid"], "trainer_uid": e["trainer_uid"],
            "lb": e["lb"], "claim": e["claim"],
            "rating": e["rating"], "sex": e["sex"], "age": e["age"],
            "race_uid": e["race_uid"],
        }
        entries_by_race[e["race_uid"]].append(row)
        entries_by_horse[e["horse_uid"]].append(row)
        du = (e.get("doc_url") or "").strip()
        if du:
            entry_doc[(e["race_uid"], e["horse_uid"])] = du

    def entry_source(race_uid: str, horse_uid: str) -> tuple[str | None, str | None, str | None]:
        """(存档地址 a, 公告日 ad, 原站 au)：取自这条名单自己的那篇公告。

        doc_url 缺了/不在目录里才退回该场主记录的 article_url / announce_date（旧行为）。
        """
        du = entry_doc.get((race_uid, horse_uid)) or ""
        au = du or race_article.get(race_uid)
        ad = (doc_date.get(du) if du else None) or race_announce.get(race_uid)
        a = (archive.get(au) or None) if au else race_archive.get(race_uid)
        return a, ad, au

    doc_by_url = F.doc_by_url

    def announcement_entries(rows: list[dict]) -> list[dict]:
        """一篇公告里的原始名单行（字段与并集 entries 同一形状 + hn/jn/tn 显示名）。"""
        out = []
        for e in sorted(rows, key=_race_entries_key):
            out.append({
                "no": e["no"], "draw": e["draw"], "gear": e["gear"],
                "horse_uid": e["horse_uid"], "jockey_uid": e["jockey_uid"], "trainer_uid": e["trainer_uid"],
                "lb": e["lb"], "claim": e["claim"],
                "rating": e["rating"], "sex": e["sex"], "age": e["age"],
                "race_uid": e["race_uid"],
                "hn": horse_label.get(e["horse_uid"]) or "—",
                "jn": person_label_of(e["jockey_uid"]),
                "tn": person_label_of(e["trainer_uid"]),
            })
        return out

    def announcements_of(uid: str) -> list[dict]:
        """该场并入的各篇公告：按公告日升序（报名表 → 正式出赛表），各带原表名单与出处。

        数据来自 cache/doc_entries.csv（并集前的逐篇原始行）；旧 cache 没有这份文件时返回空，
        页面会退回原来的并集单表，不至于整块空掉。
        """
        groups: dict[str, list[dict]] = {}
        for e in F.doc_entries_by_race.get(uid, []):
            du = (e.get("doc_url") or "").strip()
            if du:
                groups.setdefault(du, []).append(e)
        out: list[dict] = []
        for du, rows in groups.items():
            dm = doc_by_url.get(du) or {}
            att = (dm.get("attach_url") or "").strip()
            out.append({
                "doc_url": du,
                "announce_date": (dm.get("announce_date") or "").strip() or race_announce.get(uid) or "",
                "title": (dm.get("title") or "").strip(),
                "source": {
                    "article": {"url": du, "archive_url": archive.get(du, "")},
                    "attachment": {"url": att, "archive_url": archive.get(att, "") if att else ""},
                },
                "entries": announcement_entries(rows),
            })
        out.sort(key=lambda a: (a["announce_date"], a["doc_url"]))
        return out

    races = []
    for r in F.races:
        meta = doc_meta.get(r["race_uid"], {})
        # 出处顺序：先认这一场自己落的 article_url（越洋「賽馬日」一篇公告拆出好几场，
        # 只有正赛的 uid 等于公告 uid，按 uid 去查 manifest 会让其余场次全空 —— 2026-12 实测
        # 2590/2813 场没有出处），再退回公告级 meta（老行没有 article_url 时的兜底）。
        art_url = r["article_url"] or meta.get("article_url", "") or ""
        att_url = r["attach_url"] or meta.get("attach_url", "") or ""
        src = {
            "article": {"url": art_url, "archive_url": archive.get(art_url, "")},
            "attachment": {"url": att_url, "archive_url": archive.get(att_url, "")},
        }
        races.append({
            "uid": r["race_uid"],
            "names": names[("race", r["race_uid"])],
            "announce_date": r["announce_date"],
            "race_date": r["race_date"], "race_time": r["race_time"], "session": r["session"],
            "grade": r["grade"], "grade_cn": r["grade_cn"],
            "venue": r["venue"],
            # 地区按**本场场地**重算，不沿用 CSV 里的值：那列旧行是「公告地区桶」回填的，
            # 越洋公告一场公告好几个国家，会把「英國新市場馬場」标成日本（2026-12 修）。
            # 场地认不出时才退回 CSV 值（那本来就是地区桶回填的结果）。
            "venue_country": C.venue_country_of(r["venue"]) or r["venue_country"],
            "course": r["course"],
            "distance": r["distance"], "surface": r["surface"],
            # entries 末尾追加三个显示用名：hn 马名 / jn 骑师名 / tn 练马师名。
            # 逐条复制一份再补键，不从共享的 entry 行里就地改 —— 同一行对象马匹页也在用，
            # 就地改会让马匹详情的 entries 多出这三个不该有的键。
            "entries": [dict(e, hn=horse_label.get(e["horse_uid"]) or "—",
                             jn=person_label_of(e["jockey_uid"]),
                             tn=person_label_of(e["trainer_uid"]))
                        for e in entries_by_race.get(r["race_uid"], [])],
            "source": src,
            # 各篇并入公告按时间顺序列出（並集 entries 保留；页面按公告分表展示/可折叠）
            **({"announcements": announcements_of(r["race_uid"])}
               if F.doc_entries_by_race.get(r["race_uid"]) else {}),
        })

    horses = []
    # 血统：pedigree.csv 一行一格 → 每匹一棵 {父:[[..]]×5, 母:[[..]]×5}
    ped_nodes = F.ped_nodes
    ped_meta = F.ped_meta

    def pedigree_of(h: dict) -> dict | None:
        uid = h["horse_uid"]
        jb = jbis.get(uid) or {}
        meta = ped_meta.get(uid)
        if not (meta and jb.get("jbis_id")):
            return None
        sides = ped_nodes.get(uid) or {"父": {}, "母": {}}
        if not any(sides.get("父")) and not any(sides.get("母")):
            return None
        tree = {}
        for side in ("父", "母"):
            rows = []
            for depth in range(1, 6):
                slot = sides.get(side, {}).get(depth) or {}
                rows.append([slot.get(i) for i in range(2 ** (depth - 1))] if slot else [])
            tree[side] = rows

        def nm(side: str, depth: int, idx: int) -> str | None:
            rows = tree.get(side) or []
            node = rows[depth - 1][idx] if depth <= len(rows) and idx < len(rows[depth - 1]) else None
            return (node or {}).get("n")

        return {
            "source": "JBIS",
            "jbis_id": jb["jbis_id"],
            "birth_date": h["birth_date"],
            "birth_year": h["birth_year"],
            "color": h["color"],
            "fno": meta["fno"] or None,
            "cross": meta["cross"] or None,
            "sire": nm("父", 1, 0),
            "dam": nm("母", 1, 0),
            "siresire": nm("父", 2, 0),
            "damsire": nm("母", 2, 0),
            "tree": tree,
            "fetched_at": (jb.get("fetched_at") or "")[:10],
        }

    for h in F.horses:
        uid = h["horse_uid"]
        raw_es = sorted(entries_by_horse.get(uid, []), key=lambda e: e["race_uid"])
        first = raw_es[0] if raw_es else {}
        # entries[*].a = 该条名单出处公告的存档地址（无则 null）；rev 2 再追加 rn = 该场赛事显示名、
        # ad = 该篇公告日（YYYY-MM-DD）、au = 该篇公告原站地址。其余键名/顺序不变，新键只往末尾加。
        # 出处按**每条名单自己的公告**（doc_url）取，不是按场取 —— 同一场并了两篇公告时，
        # 只在早那篇（報名/補充報名）出现的马不能指到后那篇（最後宣佈）去。
        es = []
        for e in raw_es:
            arc, ad, au = entry_source(e["race_uid"], uid)
            es.append(dict(e, a=arc,
                           rn=race_label.get(e["race_uid"]) or "—",
                           ad=ad, au=au))
        ped = pedigree_of(h)
        horses.append({
            "uid": uid,
            "names": names[("horse", uid)],
            "origin": h["country_code"] or "",
            "country": COUNTRY_CN.get(h["country_code"], h["country_code"] or "—"),
            "sex": h["sex"], "sex_cn": SEX_CN.get(h["sex"] or "", ""),
            "birth_date": h["birth_date"], "birth_year": h["birth_year"], "color": h["color"],
            "age": first.get("age"), "rating": first.get("rating"), "lb": first.get("lb"),
            "no": first.get("no"), "draw": first.get("draw"), "gear": first.get("gear"),
            "pedigree": ped,
            "curation": h["curation"],
            "status": "curated" if h["curation"] == "curated" else "pending",
            "jockey_uid": first.get("jockey_uid"), "trainer_uid": first.get("trainer_uid"),
            "race_uid": first.get("race_uid"),
            "entries": es,
        })

    # 历史马种子（data-src/legacy-horse-seed.csv）：无公告记录的历史马直接并入。
    # 已在当前结果里的 uid 不重复加；实体本身不存出处，出处留档在种子 CSV 与 data-src/README。
    legacy_csv = C.DATA_SRC / "legacy-horse-seed.csv"
    if legacy_csv.exists():
        have_uid = {h["uid"] for h in horses}
        added_legacy = 0
        with legacy_csv.open(encoding="utf-8-sig", newline="") as fh_legacy:
            for r in csv.DictReader(fh_legacy):
                uid = (r.get("uid") or "").strip()
                if not uid or uid in have_uid:
                    continue
                try:
                    by = int(str(r.get("birth_year") or "").strip()) or None
                except ValueError:
                    by = None
                origin = (r.get("origin") or "JPN").strip() or "JPN"
                # 维护范围仍只覆盖日本籍（SCHEMA §1.2）：非日本种子只补事实与港译，curation 记 pending
                cur = "curated" if origin == "JPN" else "pending"
                horses.append({
                    "uid": uid,
                    "names": {"original": (r.get("original") or "").strip(),
                              "en": (r.get("en") or "").strip(),
                              "hk": (r.get("hk") or "").strip(),
                              "sc": (r.get("sc") or "").strip(),
                              "own": None, "alias": [], "variants": []},
                    "origin": origin,
                    "country": (r.get("country") or "日本").strip() or "日本",
                    "sex": (r.get("sex") or "").strip() or None,
                    "sex_cn": (r.get("sex_cn") or "").strip(),
                    "birth_date": None, "birth_year": by, "color": None,
                    "age": None, "rating": None, "lb": None, "no": None, "draw": None, "gear": None,
                    "pedigree": None,
                    "curation": cur, "status": "curated" if cur == "curated" else "pending",
                    "jockey_uid": None, "trainer_uid": None, "race_uid": None,
                    "entries": [],
                })
                have_uid.add(uid)
                added_legacy += 1
        if added_legacy:
            print(f"  历史马种子：并入 {added_legacy} 匹（data-src/legacy-horse-seed.csv）")

    # 马匹人工覆盖层（data-src/horse-overrides.json）：按 uid 覆盖实体字段（names 只改给出的子栏）。
    # 在并集之前套用 → 本轮结果带上覆盖值，并集时「两边都有取本次」，cache 再旧也盖不掉。
    ov_path = C.DATA_SRC / "horse-overrides.json"
    if ov_path.exists():
        ov_doc = json.loads(ov_path.read_text(encoding="utf-8"))
        ov_by_uid = {h["uid"]: h for h in horses}
        ov_n = 0
        for uid, patch in (ov_doc.get("entries") or {}).items():
            if uid.startswith("_") or not isinstance(patch, dict):
                continue
            target = ov_by_uid.get(uid)
            if target is None:
                continue
            for fld, val in patch.items():
                if fld.startswith("_"):
                    continue
                if fld == "names" and isinstance(val, dict):
                    target["names"].update(val)
                else:
                    target[fld] = val
            ov_n += 1
        if ov_n:
            print(f"  人工覆盖：{ov_n} 匹（data-src/horse-overrides.json）")

    horses_by_person = F.horses_by_person()
    persons = []
    for p in F.persons:
        linked = sorted(horses_by_person.get(p["person_uid"], ()))
        persons.append({
            "uid": p["person_uid"], "role": p["role"], "role_cn": ROLE_CN.get(p["role"], p["role"]),
            "nationality": p["country_code"] or "", "nationality_cn": COUNTRY_CN.get(p["country_code"], "—"),
            "names": names[("person", p["person_uid"])],
            "horses": linked,
            # 同名跨角色：一个人可能既是骑手又是练马师（Donnacha O'Brien）。
            # 按 P0 的口径不并成一条（role 是 person 的主键维度），但两页要互链。
            "counterpart": [],
            # rev 2：与 horses 等长、同序的马名副本（查不到写「—」）。人物页直接渲染，
            # 不必为每匹关联马再各发一次请求。顺序就是 horses 的顺序，页面按下标对。
            "horse_names": [horse_label.get(u) or "—" for u in linked],
        })

    # 港译 → 角色 → uid 的互链在并集之后还要重算一次，所以这边只调公共函数（本次结果先跑一遍，
    # --no-carry 时它就是最终结果）。
    link_counterparts(persons)

    # ── 并集：与上一版**真源**取并集（只增不删）────────────────────────────
    # 读的是 data/ 自己（不是 public/data）：真源是累积的，产物只是它的一次拆分。
    prev_ents: dict[str, dict[str, dict]] = {k: {} for k, _ in KINDS}
    carry = {"horses": 0, "races": 0, "persons": 0}
    if not a.no_carry:
        drop = merged_uids()
        prev_ents = {k: {str(e["uid"]): e for e in ST.iter_all(k)} for k, _ in KINDS}
        # 归一没生效的信号：被并掉的 uid 还在本次 CSV 里。这不是并集的锅（旧写法根本没进旧真源），
        # 但必须说出来——它会让同一个人分裂成两条，各自分掉一半名单。
        still = sorted({it["uid"] for it in horses + races + persons} & drop)
        if still:
            print(f"  · 警告：{len(still)} 个已归一的 uid 仍出现在本次结果内："
                  f"{', '.join(still[:5])}{' 等' if len(still) > 5 else ''}"
                  f"（entity-merges.json 的 merge 已确认，但 s3b_identity.py 没把它清掉；"
                  f"重跑 s3b_identity.py 可消除）")
        retired = retired_horse_uids(prev_ents["horses"])
        fresh_horses = {str(h["uid"]) for h in horses}
        fresh_persons = {str(p["uid"]) for p in persons}
        horses, carry["horses"] = merge_horses(horses, prev_ents["horses"], retired)
        races, carry["races"], kept_arch = merge_races(races, prev_ents["races"], retired,
                                                      merged_away_race_uids())
        if kept_arch:
            print(f"  沿用存档：{kept_arch} 条 archive_url（本次 archive.csv 没有、上一版有）")
        persons, carry["persons"] = merge_persons(persons, prev_ents["persons"], retired)
        pruned = prune_carried_orphans(races, horses, persons, fresh_horses, fresh_persons)
        if pruned:
            print(f"  清理旧解析孤儿：{pruned} 个（旧版遗留的後備/表头实体，已无引用）")
        refresh_derived(races, horses, persons, race_archive, race_article, archive)

    # ── 落盘（真源）──────────────────────────────────────────────────────
    # 只有 manifest 与 search/all.json 带时间戳，其余文件的字节只取决于数据本身：
    # 「这份内容和上次一样吗」只需读这两个文件的旧值，不必把两万多个实体重读一遍。
    prev: dict[str, tuple[str, str]] = {}
    prev_gen = ""
    for rel in ("manifest.json", "search/all.json"):
        f = ST.DATA / rel
        if not f.exists():
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        if rel == "manifest.json":          # 没有 _meta，时间戳在顶层
            prev_gen = str(doc.get("generated_at") or "")
            body = {k: v for k, v in doc.items() if k not in ("generated_at", "updated")}
            prev[rel] = (_digest(body), str(doc.get("updated") or ""))
        else:
            meta = doc.get("_meta")
            if not isinstance(meta, dict):
                continue
            body = {k: v for k, v in doc.items() if k != "_meta"}
            prev[rel] = (_digest(body), meta.get("updated") or "")
    updated = C.today()

    def stamp(rel: str, body: dict) -> str:
        """内容没变就沿用上次的日期，变了才写今天。"""
        old = prev.get(rel)
        return old[1] if old and old[0] == _digest(body) else updated

    def write_json(rel: str, doc) -> None:
        """派生视图（search / edit / recent）原样写进 data/，字节与旧 C.write_json(indent=0) 相同，
        这样 s6c 复制到 public/data 时不产生任何差异。"""
        ST.write_blob(rel, json.dumps(doc, ensure_ascii=False, indent=0).encode("utf-8"))

    # 实体：分桶 JSONL（一桶一行一实体、按 uid 升序；只有内容变了的桶会被重写）
    for kind, items in (("horses", horses), ("races", races), ("persons", persons)):
        r = ST.write_kind(kind, items)
        print(f"  {kind:8s} {r['count']:>6,} 个实体 → 重写 {r['written']} / 未变 {r['skipped']}"
              f" / 删空桶 {r['removed']}")

    # ── 索引 ────────────────────────────────────────────────────────────
    # 马匹：一桶一文件，桶按 p 升序、桶内按 uid 升序。
    # 「按桶名升序拼接所有桶」必须等于全量 uid 升序，这是前端跨桶翻页唯一的保证（check_data C）。
    HCOLS = ["uid", "name", "orig", "en", "hk", "sc", "region", "sex", "birth_year", "runs", "curation"]
    horse_rows = [[
        h["uid"], primary_name(h["names"]), h["names"]["original"],
        h["names"]["en"], h["names"]["hk"], h["names"]["sc"],
        h["country"], h["sex_cn"], h["birth_year"], len(h["entries"]), h["curation"],
    ] for h in horses]
    # 真源里的索引是**一行一行**的（data/index/horses.jsonl），行序 = 全量 uid 升序；
    # 「按桶名升序拼接 == 全量 uid 升序」由 check_data 断言，s6c 拆桶时按 uid 再切一次。
    horse_rows.sort(key=lambda r: str(r[0]))
    ST.write_index_rows("horses", horse_rows)

    # 赛事 / 人物：单文件。顺序与旧导出一致（赛事 race_date 倒序 + uid；人物 role + uid）。
    RCOLS = ["uid", "name", "orig", "date", "venue", "grade", "region", "runners"]
    race_rows = [[r["uid"], primary_name(r["names"]), r["names"]["original"], r["race_date"],
                  r["venue"], r["grade"], r["venue_country"], len(r["entries"])] for r in races]
    ST.write_index_rows("races", race_rows)
    # 首页「最近 20 场」：与 races 索引同结构、同前 20 行，不另算一遍顺序
    write_json("index/recent.json", {"_meta": {"schema": INDEX_SCHEMA, "kind": "race",
                                               "count": len(race_rows[:RECENT_N]), "cols": RCOLS},
                                     "rows": race_rows[:RECENT_N]})

    # 其他写法：人物列表要按行看（「A P O'Brien」是「Aidan O'Brien」的另一写法），
    # 带一份纯字符串列比逐条去详情页取省 200 次请求。带 en / hk / ja 三栏——
    # original 与 en 在人物上恒同值，重复展示等于同一句话说两遍；ja = 日文名（片假名/日文汉字）。
    PCOLS = ["uid", "name", "orig", "role", "nationality", "horses", "variants"]
    person_rows = [[p["uid"], primary_name(p["names"]), p["names"]["original"], p["role"],
                    p["nationality_cn"], p["horses"],
                    [v["value"] for v in (p["names"].get("variants") or [])
                     if v["field"] in ("en", "hk", "ja")]] for p in persons]
    ST.write_index_rows("persons", person_rows)

    # ── 编辑台扁平行（edit/names.json）───────────────────────────────────
    # 为什么单独一份产物：/edit/ 要在一张表里同时列马匹/赛事/骑手/练马师，一行同时带
    # 四栏名称 + 简称 + 状态 + 国籍。index/ 是列式的、还按类分文件，拼不出这种混排视图；
    # search/all.json 是「键 → 命中实体」，更不是行。旧版这些行跟着 search/rows.json 一起导出，
    # v4 停写那份之后编辑页 fetch 到 404 —— 于是把同一份扁平行改写到 edit/，只给编辑页读。
    # 行对象形状、字段顺序、行的顺序全部与旧 rows.json 一致（页面 Row 类型与分页口径照旧），
    # 唯一的变化是路径与 _meta.schema。
    queues: list[list[dict]] = [
        [{
            "k": "horse", "uid": h["uid"], "cn": "马匹", "f": "horse",
            "o": h["names"]["original"], "e": h["names"]["en"], "h": h["names"]["hk"],
            "s": h["names"]["sc"], "w": h["names"]["own"],
            "a": [x["text"] for x in h["names"]["alias"]],
            "c": h["country"], "cc": h["origin"] or "",
            "st": "已确定", "cls": "lv-l1",
        } for h in horses if h["curation"] == "curated"],
        [{
            "k": "horse", "uid": h["uid"], "cn": "马匹", "f": "horse",
            "o": h["names"]["original"], "e": h["names"]["en"], "h": h["names"]["hk"],
            "s": h["names"]["sc"], "w": h["names"]["own"],
            "a": [x["text"] for x in h["names"]["alias"]],
            "c": h["country"], "cc": h["origin"] or "",
            "st": "待确认", "cls": "lv-l3",
        } for h in horses if h["curation"] != "curated"],
        [{
            "k": "race", "uid": r["uid"], "cn": "赛事", "f": "race",
            "o": r["names"]["original"], "e": r["names"]["en"], "h": r["names"]["hk"],
            "s": r["names"]["sc"], "w": r["names"]["own"],
            "a": [x["text"] for x in r["names"]["alias"]],
            "c": r["venue_country"] or "—", "cc": "", "st": "公告直取", "cls": "lv-src",
        } for r in races],
        [{
            "k": "person", "uid": p["uid"], "cn": p["role_cn"], "f": p["role"],
            "o": p["names"]["original"], "e": p["names"]["en"], "h": p["names"]["hk"],
            "s": p["names"]["sc"], "w": p["names"]["own"],
            "a": [x["text"] for x in p["names"]["alias"]],
            "c": p["nationality_cn"] or "—", "cc": p["nationality"] or "",
            "st": "公告直取", "cls": "lv-src",
        } for p in persons if p["role"] == "jockey"],
        [{
            "k": "person", "uid": p["uid"], "cn": p["role_cn"], "f": p["role"],
            "o": p["names"]["original"], "e": p["names"]["en"], "h": p["names"]["hk"],
            "s": p["names"]["sc"], "w": p["names"]["own"],
            "a": [x["text"] for x in p["names"]["alias"]],
            "c": p["nationality_cn"] or "—", "cc": p["nationality"] or "",
            "st": "公告直取", "cls": "lv-src",
        } for p in persons if p["role"] != "jockey"],
    ]
    rows: list[dict] = []
    cursor = [0] * len(queues)
    while any(cursor[i] < len(queues[i]) for i in range(len(queues))):
        for i, w in enumerate(WEIGHTS):
            take = queues[i][cursor[i]: cursor[i] + w]
            cursor[i] += len(take)
            rows.extend(take)
    # 三条队列拼装不许丢行：漏一类就是「翻到底也找不到骑手」，重一类就是重复的 uid
    assert len(rows) == len(horses) + len(races) + len(persons), "编辑行数与实体数不一致"
    write_json("edit/names.json", {
        "_meta": {"schema": EDIT_SCHEMA, "count": len(rows), "cols": EDIT_COLS},
        "items": rows,
    })

    def bucket_stats(items: list[dict]) -> list[dict]:
        c = Counter(bucket_of(it["uid"]) for it in items)
        return [{"p": p, "n": c[p]} for p in sorted(c)]

    # 检索索引：键 = 归一化名称（小写去空白 + 繁简双向展开），值 = **列表** [{kind, uid, m}]
    # m 是「这个键命中哪些名栏」的位掩码：o 原文 1 / e 英文 2 / h 港译 4 / s 简体 8 /
    # w 自译 16 / a 简称 32 / j 日文名 64。页面上的「按字段检索」就是拿 m 做与运算，
    # 这样同一个键既能整词命中，也能只命中某一个栏，不必为六个栏各存一份索引。
    #
    # 值必须是列表：同名不同实体是常态（同名赛事、不同年份的同名马、父子同名练马师）。
    # 旧版一个键只留一个实体，28586 个实体里有 2086 个因此完全搜不到。
    MASK = {"o": 1, "e": 2, "h": 4, "s": 8, "w": 16, "a": 32, "j": 64}
    search: dict[str, list[dict]] = {}
    for kind, items in (("horse", horses), ("race", races), ("person", persons)):
        for it in items:
            n = it["names"]
            pairs = [(f, n.get(k)) for f, k in
                     (("o", "original"), ("e", "en"), ("h", "hk"), ("s", "sc"), ("w", "own"))]
            pairs += [("e", v["value"]) for v in (n.get("variants") or []) if v["field"] == "en"]
            pairs += [("h", v["value"]) for v in (n.get("variants") or []) if v["field"] == "hk"]
            pairs += [("j", v["value"]) for v in (n.get("variants") or []) if v["field"] == "ja"]
            pairs += [("a", a["text"]) for a in (n.get("alias") or [])]
            for field, t in pairs:
                for key in C.norm_variants(t or ""):
                    bucket = search.setdefault(key, [])
                    for entry in bucket:
                        if entry["kind"] == kind and entry["uid"] == it["uid"]:
                            entry["m"] |= MASK[field]
                            break
                    else:
                        bucket.append({"kind": kind, "uid": it["uid"], "m": MASK[field]})

    # v4 起**列表页**不再读扁平行（那份「加权轮转的行」既大又与索引重复）：
    # 列表页读 index/（列式），详情读单实体文件。那份行的唯一用途只剩编辑台，
    # 所以它现在写在 edit/names.json（见上），列表页与它无关。

    # 血统检索：父 / 母 / 母父 / 父父 各自一张「名字 → 马 uid 列表」。
    # 名称索引是「键 → 单个实体」，一个种马名会挂几百匹产驹，塞不进 items，所以单开一节。
    ped_index: dict[str, dict[str, list[str]]] = {k: defaultdict(list) for k in ("父", "母", "母父", "父父")}
    for h in horses:
        ped = h["pedigree"]
        if not ped:
            continue
        for role, name in (("父", ped.get("sire")), ("母", ped.get("dam")),
                           ("母父", ped.get("damsire")), ("父父", ped.get("siresire"))):
            if name:
                ped_index[role][name].append(h["uid"])
    ped_json = {role: {k: sorted(set(v)) for k, v in names_map.items() if k}
                for role, names_map in ped_index.items()}

    write_json("search/all.json", {"_meta": {"schema": "search/v3",
                                             "updated": stamp("search/all.json",
                                                              {"items": search, "ped": ped_json}),
                                             "count": len(search),
                                             "fields": ["o", "e", "h", "s", "w", "a"],
                                             "ped": {k: len(v) for k, v in ped_json.items()}},
                                   "items": search, "ped": ped_json})
    # v4 不再生成 search/rows.json：那份「加权轮转的扁平行」是 7 MB 的第三份副本，
    # 与 index/ 重复且顺序口径要两边同步。列表页改为直接读 index/。
    # 首字分片默认也不生成：它是 all.json 的第二份副本（2 万匹马就多出 3000 个文件、
    # 11 MB）。要按首字懒加载时再开 --char-shards。
    if char_shards:
        by_char: dict[str, dict] = defaultdict(dict)
        for key, v in search.items():
            by_char[key[0]].update({key: v})
        index: dict[str, dict] = {}
        for ch, items in by_char.items():
            fname = f"name-{ord(ch):04x}.json"
            write_json(f"search/{fname}", {"_meta": {"schema": "search/v1", "updated": updated,
                                                     "char": ch, "count": len(items)}, "items": items})
            index[ch] = {"file": fname, "count": len(items)}
        write_json("search/index.json", {"_meta": {"schema": "search/v1", "updated": updated,
                                                   "count": len(index)}, "chars": index})
    else:
        for stale in (ST.DATA / "search").glob("name-*.json"):
            stale.unlink()
        (ST.DATA / "search" / "index.json").unlink(missing_ok=True)

    # curation 覆盖范围：哪些地区已校订、哪些只抓不维（公开可查）
    regions: dict[str, int] = defaultdict(int)
    for r in C.read_csv(C.INDEX_CSV):
        regions[r["region"]] += 1
    curated_n = sum(1 for h in horses if h["curation"] == "curated")
    ent_counts = {"horses": len(horses), "races": len(races), "persons": len(persons)}
    manifest = {
        "v": ST.SCHEMA,
        "_meta": {"schema": "store-manifest/v1",
                  "note": "分桶 JSONL 真源：桶内一行一实体、按 uid 升序；站点产物由 s6c_split_public 拆出来",
                  "source": "cache/*.csv（S3 / S4）经 pipeline/facts.py 组装"},
        "generated_at": C.now_iso(),
        # 计数保留全部维度：names / aliases / pedigree 是 check_data 与页面都要读的口径
        "counts": {
            **ent_counts,
            "names": sum(1 for h in horses + races + persons if h["names"].get("hk")),
            "aliases": sum(len(h["names"].get("alias") or []) for h in horses + races + persons),
            "pedigree": sum(1 for h in horses if h["pedigree"]),
        },
        "entities": ent_counts,
        "curation": {
            "curated": curated_n,
            "pending": len(horses) - curated_n,
            "policy": "抓取全量、译名只维护日本籍（horse.curation = curated）",
            "regions": [
                {"region": k, "announcements": v, "status": "curated" if k == "日本" else "pending"}
                for k, v in sorted(regions.items(), key=lambda kv: -kv[1])
            ],
        },
        # 桶清单：s6c 据此把真源拆成 `index/horses/{p}.json` 与 `{kind}/{p}/{uid}.json`，
        # 前端则据此知道要取哪几个桶，不必猜或列目录（静态站点列不了目录）。
        "buckets": {
            "horses": bucket_stats(horses),
            "races": bucket_stats(races),
            "persons": bucket_stats(persons),
        },
        # 索引表头与行数：行在 data/index/{kind}.jsonl，表头在这里（改表头 = 一次明确的变更）
        "index": {
            "horses": {"file": "index/horses.jsonl", "cols": HCOLS,
                       "count": len(horse_rows), "buckets": sorted({bucket_of(h["uid"]) for h in horses})},
            "races": {"file": "index/races.jsonl", "cols": RCOLS, "count": len(race_rows)},
            "persons": {"file": "index/persons.jsonl", "cols": PCOLS, "count": len(person_rows)},
        },
        # 格式版本：store（真源）/ index / entity 各自独立演进，页面按后两个判断该怎么读
        "formats": {"store": ST.SCHEMA, "index": INDEX_SCHEMA, "entity": ENTITY_SCHEMA},
        # 并集补录量：**只存在于旧真源、本次被带过来**的实体数（不是「两边都有」的数量）。
        # 全 0 = 本次是纯增量、没补录。
        "carry": carry,
        "index_total": sum(regions.values()),
    }
    # 内容一字未变就不该留下一次提交：manifest 带着 generated_at，每次跑都不同。
    # 用「除时间戳外的全部字段」做指纹，没变就沿用旧的 generated_at。
    body = {k: v for k, v in manifest.items() if k not in ("generated_at", "updated")}
    old = prev.get("manifest.json")
    if old and old[0] == _digest(body) and prev_gen:
        manifest["generated_at"] = prev_gen
    ST.write_manifest(manifest)

    # 覆盖声明放在最后写：只有整份真源真的落盘了，才有资格说「已发布到哪天」。
    # 并集模式会带回上一版的赛事，data_through 必须按落盘后的全量赛事算，
    # 不能拿本机 cache 的 cov_dates（会把已发布的 12-21 写成 12-04）。
    write_published(sorted({str(r.get("announce_date")) for r in races
                            if r.get("announce_date")}) or cov_dates)

    files = list(ST.DATA.rglob("*.json")) + list(ST.DATA.rglob("*.jsonl"))
    total = sum(f.stat().st_size for f in files)
    print(f"赛事 {len(races)} · 马匹 {len(horses)} · 人物 {len(persons)}"
          f"（已确定 {curated_n}）")
    if a.no_carry:
        print("并集：关（--no-carry）——按当前 CSV 全量重写真源，旧真源里多出来的实体已删除")
    else:
        print(f"并集补录：马 {carry['horses']} · 赛 {carry['races']} · 人 {carry['persons']}")
    bh, br, bp = bucket_stats(horses), bucket_stats(races), bucket_stats(persons)
    print(f"索引：马 {len(bh)} 桶 / 赛 {len(br)} 桶 / 人 {len(bp)} 桶"
          f"（实体 {sum(ent_counts.values())} 个 / 桶文件 {len(bh) + len(br) + len(bp)} 个）")
    print(f"名称检索键 {len(search)} 个"
          + (f"，首字分片 {len(list((ST.DATA / 'search').glob('name-*.json')))} 片" if char_shards else ""))
    # 体积只报数、不设阈值：裸字节不是用户成本（按 gzip 传），而 100 MB 处 return 1
    # 会让增量管线无谓变红。真到仓库撑不住那天，再单独立规矩。
    print(f"真源 {total / 1e6:.2f} MB / {len(files)} 个文件 → {ST.DATA}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
