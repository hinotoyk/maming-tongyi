#!/usr/bin/env python3
"""S3 · 解析公告 → cache/races.csv + cache/entries.csv

输入  cache/docs/{race_uid}/（S2 产物：article.html + attach.docx|attach.doc + meta.json）
输出  cache/races.csv（一公告一行）、cache/entries.csv（一行一匹马一场比赛，并集）、
      cache/doc_entries.csv（并集前的逐篇原始名单，供赛事页按公告分表）

三种正文形态（各约 1/3，只处理一种会漏 2/3）：
  · attach.docx            —— ZIP，直接读第一张表的列头
  · attach.doc             —— OLE2，doc_text 纯 Python 读（读不出表才转 docx）
  · article.html 内联表格  —— 页面 <table> 里就是名单
三者最后都归到同一个结构：`(表前文字, 表)`，列按表头语义定位（不按固定下标）。

三个归一（IMPL.md §7）：
  race_uid   {region_prefix}-{year}-{赛事名 slug}
  horse_uid  {产地小写}-{slug(en)}，产地取 `Name (JPN)` 后缀，缺后缀不猜
  person_uid j-{slug} / t-{slug}，带角色前缀防同名撞键

一张公告里可能有多场比赛（「賽馬日」型，实测最多 8 张表）。本项目一行公告 = 一场赛事，
所以只取其中**正赛**那张表（优先带级别的，其次与公告标题最贴合的），其余的场次只记数目，
不硬塞进同一场（否则马号会重复、磅重区间校验也会失真）。

用法
  python pipeline/s3_parse.py
  python pipeline/s3_parse.py --uid jra-2026-一哩冠軍賽 --verbose
  python pipeline/s3_parse.py --soffice "C:/Program Files/LibreOffice/program/soffice.exe"
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import doc_text as DT

RACE_FIELDS = [
    "race_uid", "announce_date", "region", "title", "article_url", "source_kind",
    "table_count", "table_index", "sheet_name", "race_date", "race_time", "session",
    "grade", "grade_cn", "venue", "venue_country", "course", "distance", "surface",
    "entries_count", "parsed_at",
]
ENTRY_FIELDS = [
    "race_uid", "saddle_no", "draw", "gear", "horse_uid", "horse_en", "horse_zh", "origin",
    "sex", "sex_cn", "age", "lb", "rating",
    "jockey_uid", "jockey_en", "jockey_zh", "claim_lb", "trainer_uid", "trainer_en", "trainer_zh",
    "scraped_from", "doc_url",
]

# 中文名后缀 → 产地（附件里 `宇宙碧寶 (日)` / `藍勁先 (美)` 这种写法）
ZH_ORIGIN = {
    "日": "JPN", "美": "USA", "法": "FR", "英": "GB", "愛": "IRE", "澳": "AUS", "紐": "NZ",
    "德": "GER", "意": "ITY", "加": "CAN", "南": "SAF", "韓": "KOR", "新": "SIN", "西": "SPA",
    "巴": "BRZ", "智": "CHI", "秘": "PER", "烏": "URU", "阿": "UAE", "土": "TUR", "俄": "RUS",
    "波": "POL", "瑞": "SWE", "丹": "DEN", "挪": "NOR", "荷": "HOL", "比": "BEL", "奧": "AUT",
    "捷": "CZE", "匈": "HUN", "印": "IND", "馬": "MAL",
}
CN_SUFFIX_RE = re.compile(r"[（(]\s*([^\s()（）]{1,2})\s*[)）]\s*$")

SOFFICE_CANDIDATES = [
    "soffice", "libreoffice",
    "/usr/bin/soffice", "/usr/local/bin/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    "C:/Program Files/LibreOffice/program/soffice.exe",
    "C:/Program Files (x86)/LibreOffice/program/soffice.exe",
]

# 人工核实的赛事事实层（官方赛果页）：獲選馬匹名單公告不含赛日，赛期/马场从这里补
RACE_FACTS_CSV = C.DATA_SRC / "race-facts.csv"


# ── 小工具 ──────────────────────────────────────────────────────────────
def to_int(v) -> int | None:
    m = re.search(r"-?\d+", str(v or ""))
    return int(m.group()) if m else None


def to_float(v) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", str(v or ""))
    return float(m.group()) if m else None


def strip_cn_suffix(raw: str) -> tuple[str, str | None]:
    """'宇宙碧寶 (日)' → ('宇宙碧寶', 'JPN')。只认 1–2 个字的产地缩写。"""
    s = (raw or "").strip()
    m = CN_SUFFIX_RE.search(s)
    if not m:
        return s, None
    code = ZH_ORIGIN.get(m.group(1))
    if not code:
        return s, None
    return s[: m.start()].strip(), code


def pick_names(a: str, b: str) -> tuple[str | None, str | None, str | None]:
    """两列里分出（拉丁名, 汉字名, 汉字后缀给出的产地）。列序不可靠，按字符集判断。"""
    # 先剥脚注标记（`*` / `#` / `@`）和转换残字：它们是表格注脚，不是名字的一部分
    a_clean, a_cn = strip_cn_suffix(C.clean_horse_name(a))
    b_clean, b_cn = strip_cn_suffix(C.clean_horse_name(b))
    a_latin = bool(a_clean) and not C.has_cjk(a_clean)
    b_latin = bool(b_clean) and not C.has_cjk(b_clean)
    if C.has_cjk(a_clean) and b_latin:
        return b_clean, a_clean, a_cn
    if a_latin and C.has_cjk(b_clean):
        return a_clean, b_clean, b_cn
    if a_latin and not b_clean:
        return a_clean, None, None
    if C.has_cjk(a_clean):
        return None, a_clean, a_cn
    return (a_clean or None), (b_clean or None), (a_cn or b_cn)


def find_soffice(explicit: str | None) -> str | None:
    if explicit:
        return explicit if Path(explicit).exists() else None
    for cand in SOFFICE_CANDIDATES:
        if Path(cand).exists():
            return cand
        found = shutil.which(cand)
        if found:
            return found
    return None


def convert_doc(doc: Path, soffice: str | None) -> Path | None:
    """OLE2 的 .doc → docx。

    只在 doc_text 的纯 Python 解析拿不到表时才走这条路：先 soffice --headless，
    没装 LibreOffice 就用 Windows 自带的 Word COM，两条都失败返回 None（记 need-soffice）。
    """
    out = doc.with_suffix(".converted")
    out.mkdir(parents=True, exist_ok=True)
    cand = out / (doc.stem + ".docx")
    if cand.exists():
        return cand

    if soffice:
        try:
            p = subprocess.run(
                [soffice, "--headless", "--convert-to", "docx", "--outdir", str(out), str(doc)],
                capture_output=True, timeout=180,
            )
            if p.returncode == 0 and cand.exists():
                return cand
        except (OSError, subprocess.TimeoutExpired):
            pass

    return convert_doc_word(doc, cand)


def convert_doc_word(doc: Path, cand: Path) -> Path | None:
    """Word COM 兜底（Windows）。脚本走 -EncodedCommand，避免 .ps1 编码毁掉中文路径。"""
    if sys.platform != "win32":
        return None
    script = (
        "$ErrorActionPreference='Stop';"
        "$w=New-Object -ComObject Word.Application;"
        "$w.Visible=$false;$w.DisplayAlerts=0;"
        "try{"
        f"$d=$w.Documents.Open('{str(doc).replace(chr(39), chr(39) * 2)}',$false,$true);"
        f"$d.SaveAs2('{str(cand).replace(chr(39), chr(39) * 2)}',16);"
        "$d.Close(0)"
        "}finally{$w.Quit()}"
    )
    b64 = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", b64],
            capture_output=True, timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return cand if p.returncode == 0 and cand.exists() else None


# ── 解析一张表 → 缓存行 ──────────────────────────────────────────────────
def rows_to_entries(recs: list[dict], race_uid: str, scraped_from: str, doc_url: str) -> list[dict]:
    entries: list[dict] = []
    seen: set[str] = set()
    for rec in recs:
        en, zh, origin_cn = pick_names(rec.get("horse_en", ""), rec.get("horse_zh", ""))
        if not en and not zh:
            continue
        if C.is_non_horse_row(en, zh):
            continue
        origin = None
        if en:
            en, origin = C.split_en(en)
            en = C.clean_horse_name(en) or None
        zh = C.clean_horse_name(zh) or None
        if not en and not zh:
            continue
        origin = origin or origin_cn
        prefix, _, _ = C.origin_meta(origin)
        uid = f"{prefix}-{C.slug(en)}" if en and C.slug(en) else f"{prefix}-{C.short_hash(en or zh or '', 8)}"
        if uid in seen:
            continue
        seen.add(uid)

        j_en, j_zh, _ = pick_names(rec.get("jockey_en", ""), rec.get("jockey_zh", ""))
        # 骑师名末尾的「(-3)」「(a)」是标记不是名字；剥完若只剩占位符「-」则视作未知。
        # 同一骑师不同场次减磅不同，剥干净后才会并成一个实体。
        claim = None
        if j_en:
            j_en, claim = C.strip_claim(j_en)
        if j_zh:
            j_zh, zh_claim = C.strip_claim(j_zh)
            claim = claim if claim is not None else zh_claim
        t_en, t_zh, _ = pick_names(rec.get("trainer_en", ""), rec.get("trainer_zh", ""))
        if t_en:
            t_en, _ = C.strip_claim(t_en)
        if t_zh:
            t_zh, _ = C.strip_claim(t_zh)
        sex = C.norm_sex(rec.get("sex"))
        entries.append({
            "race_uid": race_uid,
            "saddle_no": to_int(rec.get("saddle_no")),
            "draw": to_int(rec.get("draw")),
            "gear": (rec.get("gear") or "").strip() or None,
            "horse_uid": uid,
            "horse_en": en,
            "horse_zh": zh,
            "origin": origin or "",
            "sex": sex,
            "sex_cn": C.SEX_CN.get(sex or "", ""),
            "age": to_int(rec.get("age")),
            "lb": num_out(to_float(rec.get("lb"))),
            "rating": to_int(rec.get("rating")),
            "jockey_uid": C.person_uid_of("jockey", j_en) if j_en else "",
            "jockey_en": j_en,
            "jockey_zh": j_zh,
            "claim_lb": num_out(claim),
            "trainer_uid": C.person_uid_of("trainer", t_en) if t_en else "",
            "trainer_en": t_en,
            "trainer_zh": t_zh,
            "scraped_from": scraped_from,
            "doc_url": doc_url,
        })
    return entries


NAV_MARKS = ("所有新聞消息", "選擇其他新聞", "賽事資料更新", "馬場盛事", "本地賽馬新聞")


def clean_info(info: str) -> str:
    """表前文字未必是这张表的表头信息行。

    实测：内联表（HTML）没有信息行时，`html_tables_with_ctx` 给的上下文是整页导航
    （「所有新聞消息 本地賽馬新聞 … -- 選擇其他新聞 --」）。这种文字一旦喂给
    `parse_header` 会解出假的途程（墨爾本盃被解成 1650 米）。宁可留空，不猜。
    """
    t = (info or "").strip()
    if not t or len(t) > 240 or any(k in t for k in NAV_MARKS):
        return ""
    return t


def sheet_name(info: str, title_zh: str | None, *, intl_grade: bool = False) -> str | None:
    """名单表自己的赛事名（去掉「XX賽馬日」「越洋轉播賽事」这类前缀）。

    一天多场时，公告标题是「某某賽馬日」，表头里才是这一场叫什么；
    与标题同名就返回 None（单场公告不需要重复）。
    報名名單的表头常带「4/11/2026 浪琴香港國際賽事-…星期日 浪琴香港盃(一級賽)-…」这种
    前缀：先剥开头日期、取「星期日」之后那截才是这一场的名字。
    """
    t = (info or "").strip()
    t = re.sub(r"^\s*\d{1,2}/\d{1,2}/\d{4}\s*", "", t)
    if "國際賽事" in t:
        # 只认「浪琴香港國際賽事-…星期日 浪琴香港盃(一級賽)…」这种报名表头：星期之前不能出现途程（「米」）。
        # 越洋赛马日那种信息行（「…十二月浪琴香港國際賽事溫蓋尼讓賽 (表列賽) - 一○○○米 … 星期日 南非基維爾馬場」）
        # 赛名里也含「國際賽事」，按星期截会把马场名当成赛名。
        m = re.match(r"^([^米]{0,40}?)星期[一二三四五六日天]\s*[-–—]?\s*(.+)$", t)
        if m:
            t = m.group(2)
    t = re.split(r"\s+[-–—]\s+", t)[0]
    # 「(國際一級賽)」只有報名名單表头会出现（香港國際賽事那几场），剥掉它才会露出赛事名；
    # 老公告（2017 短途錦標、jra 溫蓋尼讓賽）的「(國際三級賽)」不能剥——sheet_name 决定 race_uid，
    # 剥了那 6 场会改 uid，旧真源里它们会被并集补录成重复赛事。所以按 is_bm 分流。
    grade = r"[（(](?:國際)?[一二三四五]級賽[)）]" if intl_grade else r"[（(][一二三四五]級賽[)）]"
    t = re.sub(grade + r".*$", "", t).strip()
    for _ in range(3):
        if title_zh and t.startswith(title_zh):
            t = t[len(title_zh):]
        t = re.sub(r"^(?:賽馬日|賽日|日|越洋轉播賽事|海外賽事|轉播賽事)", "", t).strip(" -–—")
    if not t or t == title_zh:
        return None
    if re.fullmatch(r"[\d\s/.\-年月日]+", t):      # 表头只有日期（如「26/3/2018」）不是赛名
        return None
    return t


_ADDENDUM_RE = re.compile(
    r"海外馬匹報名名單|OVERSEAS\s+ENTRY|^(?:macau|澳門)\s*[（(]?\d+[）)]?$", re.I)


def _is_addendum(sub: str | None) -> bool:
    """报名公告里附在主表后面的「小表」：同一场的补充名单，不是另一场赛事。

    实测（2018/2023 港澳盃報名名單：主表 + 「澳門 (4)」；2026-11 中銀香港馬會盃報名名單：
    主表 + 「海外馬匹報名名單 OVERSEAS ENTRY」）。按表名另起一场会得到 1–3 匹的假赛事，
    所以并回主表（名单取并集）。
    """
    return bool(sub and _ADDENDUM_RE.search(sub.strip()))


def table_score(info: str, recs: list[dict], want: str, index: int) -> tuple:
    """多表公告里挑「正赛」：先看有没有级别，再看与公告标题的贴合度，最后取靠前的表。"""
    grade = bool(C.parse_header(info).get("grade"))
    overlap = len(set(want) & set(re.sub(r"\s+", "", info))) if want else 0
    return (grade, overlap, -index, len(recs))


# ── 獲選馬匹名單（香港本地大赛：香港国际赛事 / 冠军赛马日）──────────────────
# 与「出賽馬匹名單」不同：一篇公告按赛事分多张表（香港瓶 / 香港短途錦標 / 一哩 / 盃），
# 表头是「國際評分 / 獲選馬匹 / 馬齡 / 性別 / 負磅 / 練馬師」（没有骑师），
# 行里马名、馬練都是「英文一格 + 中文一格」；更新版只重发有变动的赛事。
# 口径：一场赛事 = 一个 race_uid（hkjc-{year}-{赛事名}），跨公告取**最新一版**（不取并集：
# 更新版里被替换/退出的马不该留在名单里）。历史公告只有年份与赛事名，赛期等事实照原文，
# 抓不到就是 NULL（不猜）。

_AWARDS_SEX = {"g", "h", "c", "f", "m"}


def _plain(text: str) -> str:
    """去标签、去 vc 短代码、去所有空白，便于用正则识别中文表头信息。"""
    t = re.sub(r"\[/?[a-zA-Z][^\]]*\]", " ", text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"[\s\u00a0]+", "", t)


def _clean_awards_name(head: str) -> str | None:
    """从表前文字（截到级别之前的那些字）里取出赛事名。

    真实页面里表前文字混着导航/标题/时间/上一张表的脚注（「…16:51浪琴香港盃」「…雌馬浪琴香港瓶」），
    但赛事名总是紧贴在级别词之前的那段连续汉字，所以取末尾的连续汉字串再剥噪声前缀。
    """
    t = head.rstrip("（( 　")
    if "獲選馬匹名單" in t:
        t = t.rsplit("獲選馬匹名單", 1)[-1]
    m = re.search(r"([\u3400-\u9fff]{2,24})$", t)
    if not m:
        return None
    name = m.group(1)
    name = re.sub(r"^(?:更多|雌馬|雄馬|閹馬|馬匹|獲選馬匹|曾勝出一級賽的馬匹)+", "", name)
    for noise in ("參賽國地區", "馬齡", "性別", "負磅", "練馬師"):
        if name.startswith(noise):
            name = name[len(noise):]
    if not (2 <= len(name) <= 24):
        return None
    if not re.search(r"錦標|盃|獎|瓶|大賽|賽|碟", name):
        return None
    return name


def parse_selected_header(ctx: str, meta: dict) -> dict:
    """获选名单表前的文字 → 赛事名 / 级别 / 途程 / 赛期 / 场地（认不出的留空）。"""
    full = _plain(ctx)
    # 表前文字可能混着上一张表的脚注或说明句（「…曾勝出一級賽的馬匹…」「…於11月29日日本盃
    # 舉行後再作決定。浪琴香港瓶…」）：只取最后一个句号之后的赛事信息段，避免把说明句里的
    # 日期/级别当成赛事事实。
    compact = full.rsplit("。", 1)[-1] if "。" in full else full
    out: dict = {}
    # 脚注也含「一級賽」，取**最后一个**级别词（真正的赛事级别在赛事名与途程之间）。
    ms = list(re.finditer(r"(?:國際)?(一級賽|二級賽|三級賽|四級賽|五級賽|表列賽|讓賽)", compact))
    m = ms[-1] if ms else None
    head = compact[: m.start()] if m else ""
    if m:
        out["grade_cn"] = m.group(1)
        out["grade"] = C.GRADE_MAP.get(m.group(1), m.group(1))

    name = _clean_awards_name(head)
    if not name:
        # 单场公告（2019–2021 冠军赛马日的「主席短途獎(國際一級賽) – 獲選馬匹名單」）
        # 赛事名只在标题里，表前文字只有日期途程。
        title = C.race_title_zh(meta.get("title", "")) or ""
        title = re.sub(r"[（(][^（()）]*(?:級賽)[^（()）]*[)）]", "", title)
        title = re.sub(r"[（(][^（()）]*截至[^（()）]*[)）]", "", title)
        title = title.strip("（）() –—-" + "　 ")
        # 只接受单场公告的「赛事名」标题（主席短途獎…）；赛马日/整届赛事的标题不是赛事名
        if (title and re.search(r"錦標|盃|獎|瓶|大賽|碟", title)
                and not re.search(r"賽馬日|國際賽事|冠軍賽馬日", title)):
            name = title
    out["name"] = name

    h = C.parse_header(compact)
    # 获选名单的「截至二○二二年十二月二日」「04/12/2026 16:18」会被 parse_header 当成日期，
    # 但那是公告日/截稿日，不是赛期（赛期只会晚于公告日）。宁缺勿错：不能确认就留空。
    ann = (meta.get("announce_date") or "").strip()
    rd = (h.get("race_date") or "").strip()
    if rd and ann and rd <= ann:
        h.pop("race_date", None)
    for k in ("race_date", "distance", "surface", "grade", "grade_cn"):
        if h.get(k) and not out.get(k):
            out[k] = h[k]
    if not out.get("distance"):
        dm = re.search(rf"([{C._DIGITS}\d]{{3,4}})米", compact)
        if dm:
            v = dm.group(1)
            out["distance"] = f"{(C.cn_num(v) if v[0] in C._NUM else int(v))} 米"
    if not out.get("grade") and m:
        out["grade"], out["grade_cn"] = C.GRADE_MAP.get(m.group(1), m.group(1)), m.group(1)
    vm = re.search(r"(沙田|跑馬地)", compact)
    if vm:
        out.setdefault("venue", vm.group(1) + "馬場")
        out.setdefault("venue_country", "中国香港")
    sm = re.search(r"(草地|泥地|全天候|膠沙地)", compact[m.end():] if m else compact)
    if sm and not out.get("surface"):
        out["surface"] = sm.group(1)
    return out


def parse_selected_rows(table: list[list[str]]) -> list[dict]:
    """获选名单表 → 行字典（不按固定列下标：按「马龄 + 性别 + 负磅」的相邻形态定位）。"""
    def cell(s: str) -> str:
        return re.sub(r"[\s\u00a0]+", " ", s or "").strip()

    rows: list[list[str]] = [[cell(c) for c in row] for row in table]
    out: list[dict] = []
    for cells in rows:
        k = None
        for j in range(2, len(cells) - 2):
            if (re.fullmatch(r"\d{1,2}", cells[j] or "")
                    and (cells[j + 1] or "").lower() in _AWARDS_SEX
                    and re.fullmatch(r"\d{2,3}(?:\.\d+)?", cells[j + 2] or "")):
                k = j
                break
        if k is None or k < 3:
            continue
        age, sex, lb = cells[k], cells[k + 1], cells[k + 2]
        a, b = cells[k - 2], cells[k - 1]
        latin = lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not C.has_cjk(s)
        if C.has_cjk(a) and latin(b):
            horse_zh, horse_en = a, b
        elif latin(a) and C.has_cjk(b):
            horse_en, horse_zh = a, b
        elif latin(a) or latin(b):
            horse_en, horse_zh = (a if latin(a) else b), ""
        else:
            continue
        horse_en, horse_zh = C.clean_horse_name(horse_en), C.clean_horse_name(horse_zh)
        if len(horse_en) < 2 or C.is_non_horse_row(horse_en, horse_zh):
            continue
        rating = None
        for j in range(k - 3, -1, -1):
            if re.fullmatch(r"\d{2,3}", cells[j] or ""):
                rating = cells[j]
                break
        tail = [c for c in cells[k + 3:] if c]
        t_en = next((c for c in tail if latin(c)), "")
        t_zh = next((c for c in tail if C.has_cjk(c)), "")
        out.append({
            "horse_en": horse_en, "horse_zh": horse_zh,
            "age": age, "sex": sex, "lb": lb, "rating": rating or "",
            "trainer_en": t_en, "trainer_zh": t_zh,
        })
    return out


def _awards_rows_from_cells(cells: list[str]) -> list[dict]:
    """doc 单元格流（已按 \\x07 切好、去空）→ 获选名单行字典。"""
    latin = lambda s: bool(re.search(r"[A-Za-z]{2,}", s)) and not C.has_cjk(s)
    out: list[dict] = []
    for i in range(2, len(cells) - 2):
        if not (re.fullmatch(r"\d{1,2}", cells[i] or "")
                and (cells[i + 1] or "").lower() in _AWARDS_SEX
                and re.fullmatch(r"\d{2,3}(?:\.\d+)?", cells[i + 2] or "")):
            continue
        a, b = cells[i - 2], cells[i - 1]
        if C.has_cjk(a) and latin(b):
            horse_zh, horse_en = a, b
        elif latin(a) and C.has_cjk(b):
            horse_en, horse_zh = a, b
        elif latin(a) or latin(b):
            horse_en, horse_zh = (a if latin(a) else b), ""
        else:
            continue
        horse_en, horse_zh = C.clean_horse_name(horse_en), C.clean_horse_name(horse_zh)
        if len(horse_en) < 2 or C.is_non_horse_row(horse_en, horse_zh):
            continue
        rating = ""
        for j in range(i - 3, max(-1, i - 6), -1):
            if re.fullmatch(r"\d{2,3}", cells[j] or ""):
                rating = cells[j]
                break
        tail = cells[i + 3: i + 6]
        t_en = next((c for c in tail if latin(c)), "")
        t_zh = next((c for c in tail if C.has_cjk(c)), "")
        out.append({
            "horse_en": horse_en, "horse_zh": horse_zh,
            "age": cells[i], "sex": cells[i + 1], "lb": cells[i + 2],
            "rating": rating, "trainer_en": t_en, "trainer_zh": t_zh,
        })
    return out


def parse_selected_doc_text(raw: str, meta: dict) -> list[dict]:
    """Word 97 获选名单（从 \\x07 单元格流）→ 每场赛事一组 {facts, rows}。

    文档结构（实测 2017–2024 一致）：每个赛事以「獲選馬匹名單」领起 → 赛事名/级别/途程
    → 内联名单表（单元格以 \\x07 分隔）→ 后备/退出/落款。取到「後備馬匹」/「退出馬匹」/
    「賽馬產品部主管」为止，后备与退出不算正选名单。
    """
    def clean_tok(t: str) -> str:
        return re.sub(r"[\s\u00a0\u3000]+", " ", (t or "").replace("\r", " ")).strip()

    out: list[dict] = []
    for chunk in (raw or "").split("獲選馬匹名單")[1:]:
        hi = chunk.find("參賽國")
        if hi < 0:
            continue
        header = _plain(chunk[:hi])
        rest = chunk[hi:]
        cut = len(rest)
        for mark in ("後備馬匹", "退出馬匹", "賽馬產品部主管", "退出："):
            k = rest.find(mark)
            if k >= 0:
                cut = min(cut, k)
        rest = rest[:cut]
        cells = [clean_tok(t) for t in rest.split("\x07")]
        cells = [c for c in cells if c]
        rows = _awards_rows_from_cells(cells)
        if not rows:
            continue
        facts = parse_selected_header(header, meta)
        out.append({"facts": facts, "rows": rows})
    return out


def parse_selected_doc(uid: str, meta: dict, verbose: bool = False) -> tuple[list[dict], list[dict], list[str]]:
    """一篇「獲選馬匹名單」公告 → 每个赛事一场。

    正文内联表（2025 起 / 冠军赛马日 2019 起）与 .doc 附件（香港国际赛事 2017–2024）
    都归到同一套行解析：按「马龄 + 性别 + 负磅」相邻形态定位，不依赖固定列下标。
    """
    d = C.DOCS / uid
    article = d / "article.html"
    html = article.read_text(encoding="utf-8", errors="ignore") if article.exists() else ""
    problems: list[str] = []
    region = meta.get("region") or "香港"
    announce_date = meta.get("announce_date") or ""
    year = announce_date[:4] or "0000"

    groups: list[tuple[dict, list[dict], str, str]] = []   # (facts, rows, source_kind, scraped_from)
    for ctx, table in C.html_tables_with_ctx(html):
        compact = _plain(ctx)
        first_row = "".join(_plain(c) for c in table[0]) if table else ""
        if compact.endswith("後備馬匹：") or compact.endswith("後備馬匹:") or "退出" in first_row:
            continue
        rows = parse_selected_rows(table)
        if not rows:
            continue
        groups.append((parse_selected_header(ctx, meta), rows, "inline", "hkjc_table"))

    # 老公告：doc / docx 附件（可能一篇挂多份，每份一场；也可能一份含四场）
    extra = {}
    mj = d / "meta.json"
    if mj.exists():
        try:
            extra = json.loads(mj.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            extra = {}
    atts = extra.get("attachments") or []
    if not atts:
        for f in ("attach.doc", "attach.docx"):
            if (d / f).exists():
                atts = [{"file": f, "url": meta.get("attach_url", ""), "kind": f.rsplit(".", 1)[-1]}]
                break
    for att in atts:
        fp = d / (att.get("file") or "")
        if not fp.exists():
            continue
        try:
            raw = DT.strip_fields(DT.doc_text(fp.read_bytes())) if fp.suffix.lower() == ".doc" else ""
        except (OSError, ValueError):
            raw = ""
        if raw:
            for item in parse_selected_doc_text(raw, meta):
                groups.append((item["facts"], item["rows"],
                               att.get("kind") or "doc", "hkjc_doc"))
            continue
        # .docx（或转出的 docx）走表格块，语义同内联表
        b_kind = "docx"
        for ctx, table in C.docx_tables_with_ctx(fp):
            rows = parse_selected_rows(table)
            if rows:
                groups.append((parse_selected_header(ctx, meta), rows, b_kind, "hkjc_docx"))

    races: list[dict] = []
    entries: list[dict] = []
    seen: set[str] = set()
    race_tables = 0
    for facts, rows, src_kind, scraped in groups:
        race_tables += 1
        name = facts.get("name")
        if not name:
            problems.append("no-race-name")
            continue
        rid = f"{C.region_prefix(region)}-{year}-{C.cjk_slug(name)}"
        if rid in seen:
            continue
        seen.add(rid)
        race = {
            "race_uid": rid,
            "uid_suffixed": False,
            "announce_date": announce_date,
            "region": region,
            "title": name,
            "article_url": meta.get("article_url", ""),
            "source_kind": src_kind,
            "table_count": race_tables,
            "table_index": race_tables - 1,
            "sheet_name": None,
            "race_date": facts.get("race_date"),
            "race_time": facts.get("race_time"),
            "session": facts.get("session"),
            "grade": facts.get("grade"),
            "grade_cn": facts.get("grade_cn"),
            "venue": facts.get("venue"),
            "venue_country": facts.get("venue_country"),
            "course": facts.get("course"),
            "distance": facts.get("distance"),
            "surface": facts.get("surface"),
            "entries_count": 0,
            "parsed_at": C.now_iso(),
            "_selected": True,
            "_src_doc": uid,
        }
        ents = rows_to_entries(rows, rid, scraped, meta.get("article_url", ""))
        for e in ents:
            e["_src_doc"] = uid
        race["entries_count"] = len(ents)
        races.append(race)
        entries.extend(ents)
        if not ents:
            problems.append(f"zero-entries({rid})")
        if not race["distance"]:
            problems.append(f"no-distance({rid})")
    if not races:
        problems.append(f"no-selected-table(groups={len(groups)})")
    if verbose:
        print(f"  {uid}: 獲選名單 → {len(races)} 场 / {len(entries)} 匹")
    return races, entries, problems


def merge_selected_races(races: list[dict], entries: list[dict],
                         report: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """同一届获选名单的更新版：**按赛事取最新公告**（整份替换，不取并集）。

    旧版里被替换/退出的马不能留下来；所以与 dedupe_same_race（双公告取并集）不同。
    每行都带 `_src_doc`（抓取批次 uid）用来区分同 race_uid 的不同公告版本。
    """
    groups: dict[str, list[dict]] = {}
    for r in races:
        if r.get("_selected"):
            groups.setdefault(r["race_uid"], []).append(r)
    if not any(len(g) > 1 for g in groups.values()):
        return races, entries

    loser_ids: set[int] = set()
    best_doc: dict[str, str] = {}
    for uid, grp in groups.items():
        best = max(grp, key=lambda r: (r.get("announce_date") or "", r.get("entries_count") or 0))
        best_doc[uid] = best.get("_src_doc") or ""
        for r in grp:
            if r is not best:
                loser_ids.add(id(r))
                rep = report.get(uid)
                if rep is not None:
                    msg = f"superseded:{r.get('announce_date')}"
                    rep["problems"] = ";".join(filter(None, [rep.get("problems", ""), msg]))

    kept_races = [r for r in races if id(r) not in loser_ids]
    kept_entries = [
        e for e in entries
        if not (e["race_uid"] in best_doc and e.get("_src_doc") != best_doc[e["race_uid"]])
    ]
    return kept_races, kept_entries


# ── 未知产地马匹归并（2026-12-25） ──────────────────────────────────────
# 報名名單 / 優先出賽名單 / 早期「宣佈出賽馬匹名單」只给中文名（或英文名不带产地后缀），
# 早期逻辑一律造 `unk-{hash}` / `unk-{slug}`，结果同一匹香港马在正式名单里有正规 uid、
# 在报名阶段又冒出一个 unk 分身：列表里「地区」是一排「—」，还和马匹页重复。
# 这里按「同一场比赛/全部公告里出现过的同名实体」把它们并回正规 uid；实在没有正规记录
# 的本地赛驹，按赛事地区补成香港（HK）/ 新加坡（SIN）——它们确是当地赛驹，产地未公布，
# 地区列取注册/出赛地区（与原产地后缀的「地区」口径在缺省时一致，见 SCHEMA §4.5）。
_REGION_ORIGIN = {"香港": "HK", "其他/待核对": "HK", "新加坡": "SIN"}


def resolve_unknown_horses(races: list[dict], entries: list[dict],
                           doc_entries: list[dict]) -> tuple[int, int, int]:
    """把 `unk-*` 马匹并入正规 uid（同名唯一才并），剩下的按赛事地区补 origin/uid。

    返回 (并入正规实体数, 新建本地实体数, 仍有未决 uid 数)。
    """
    def kz(v) -> str:
        return re.sub(r"\s+", "", C.fold_name(C.clean_horse_name(v)))

    def ke(v) -> str:
        return re.sub(r"\s+", " ", C.fold_name(C.clean_horse_name(v))).strip().lower()

    canon_en: dict[str, set[str]] = {}
    canon_zh: dict[str, set[str]] = {}
    canon_origin: dict[str, str] = {}
    for e in entries:
        u = e.get("horse_uid") or ""
        if not u or u.startswith("unk-"):
            continue
        en, zh = ke(e.get("horse_en")), kz(e.get("horse_zh"))
        if en:
            canon_en.setdefault(en, set()).add(u)
        if zh:
            canon_zh.setdefault(zh, set()).add(u)
        if e.get("origin") and not canon_origin.get(u):
            canon_origin[u] = e["origin"]

    unk_uids = {e.get("horse_uid") for e in entries
                if (e.get("horse_uid") or "").startswith("unk-")}
    if not unk_uids:
        return 0, 0, 0

    # 按同名（中文或英文）连通 unk 分身
    parent = {u: u for u in unk_uids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    first: dict[tuple[str, str], str] = {}
    rows_by_uid: dict[str, list[dict]] = {}
    for e in entries:
        u = e.get("horse_uid") or ""
        if u not in parent:
            continue
        rows_by_uid.setdefault(u, []).append(e)
        for kind, val in (("z", kz(e.get("horse_zh"))), ("e", ke(e.get("horse_en")))):
            if not val:
                continue
            key = (kind, val)
            if key in first:
                union(u, first[key])
            else:
                first[key] = u

    groups: dict[str, list[str]] = {}
    for u in unk_uids:
        groups.setdefault(find(u), []).append(u)

    race_by_uid = {r["race_uid"]: r for r in races}
    taken = set(canon_origin) | {e.get("horse_uid") for e in entries if e.get("horse_uid")}
    mapping: dict[str, tuple[str, str]] = {}
    merged_into, created = 0, 0
    for members in groups.values():
        g_rows = [r for u in members for r in rows_by_uid.get(u, [])]
        votes: dict[str, int] = {}
        for e in g_rows:
            en, zh = ke(e.get("horse_en")), kz(e.get("horse_zh"))
            for table, val in ((canon_en, en), (canon_zh, zh)):
                if val and len(table.get(val, ())) == 1:
                    cu = next(iter(table[val]))
                    votes[cu] = votes.get(cu, 0) + 1
        if votes:
            target = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            fill = canon_origin.get(target, "")
            for u in members:
                mapping[u] = (target, fill)
            merged_into += 1
            continue

        # 没有正规记录：按赛事地区补出赛/注册地（只对能确定地区的本地赛事）
        regions: dict[str, int] = {}
        for e in g_rows:
            rg = race_by_uid.get(e["race_uid"], {}).get("region") or ""
            regions[rg] = regions.get(rg, 0) + 1
        region = max(regions.items(), key=lambda kv: kv[1])[0] if regions else ""
        origin = _REGION_ORIGIN.get(region, "")
        if not origin:
            continue                     # 留作 unk-，由体检暴露出来，不硬猜
        en_votes: dict[str, tuple[str, int]] = {}
        zh_votes: dict[str, tuple[str, int]] = {}
        for e in g_rows:
            raw_en = C.clean_horse_name(e.get("horse_en"))
            raw_zh = C.clean_horse_name(e.get("horse_zh"))
            if raw_en:
                k = ke(raw_en)
                en_votes[k] = (raw_en, en_votes.get(k, (raw_en, 0))[1] + 1)
            if raw_zh:
                k = kz(raw_zh)
                zh_votes[k] = (raw_zh, zh_votes.get(k, (raw_zh, 0))[1] + 1)
        en_disp = max(en_votes.values(), key=lambda x: x[1])[0] if en_votes else ""
        zh_disp = max(zh_votes.values(), key=lambda x: x[1])[0] if zh_votes else ""
        body = C.slug(en_disp) if en_disp else C.short_hash(zh_disp or en_disp or members[0], 8)
        prefix = C.origin_meta(origin)[0]
        new_uid = f"{prefix}-{body}"
        if new_uid in taken:
            new_uid = f"{new_uid}-{C.short_hash(members[0], 4)}"
        taken.add(new_uid)
        for u in members:
            mapping[u] = (new_uid, origin)
        created += 1

    for rows in (entries, doc_entries):
        for e in rows:
            hit = mapping.get(e.get("horse_uid") or "")
            if not hit:
                continue
            e["horse_uid"] = hit[0]
            if hit[1] and not (e.get("origin") or "").strip():
                e["origin"] = hit[1]

    def merge_dups(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
        out: list[dict] = []
        seen: dict[tuple, dict] = {}
        for e in rows:
            k = tuple(e.get(f) or "" for f in keys)
            tgt = seen.get(k)
            if tgt is None:
                seen[k] = e
                out.append(e)
            else:
                for f, v in e.items():
                    if not tgt.get(f) and v:
                        tgt[f] = v
        return out

    entries[:] = merge_dups(entries, ("race_uid", "horse_uid"))
    doc_entries[:] = merge_dups(doc_entries, ("race_uid", "doc_url", "horse_uid"))
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["race_uid"]] = counts.get(e["race_uid"], 0) + 1
    for r in races:
        r["entries_count"] = counts.get(r["race_uid"], 0)

    left = len({e.get("horse_uid") for e in entries if (e.get("horse_uid") or "").startswith("unk-")})
    return merged_into, created, left


def parse_doc(uid: str, meta: dict, soffice: str | None, verbose: bool = False,
              used: set[str] | None = None, doc_mode: str = "auto") -> tuple[list[dict], list[dict], list[str]]:
    """一份公告 → (race 行列表, entry 行, 问题列表)。

    一份公告里可能有好几张名单表：单场公告是 1 张，「XX賽馬日」这类越洋转播公告
    是整个赛马日（实测 4–10 张，各表途程/班次不同，是不同场次）。所以「一张表 = 一场」：
    正赛那张（与公告标题同名）沿用公告 uid，其余各表用表内赛事名另起 uid。

    .doc 的解析顺序由 doc_mode 决定：
      auto（默认）—— 装了 LibreOffice 就转 docx，没装就用 doc_text 纯 Python 读；
      python      —— 只走纯 Python，读不出表即记 doc-text-empty；
      soffice     —— 只走转换，A/B 对照用。
    """
    d = C.DOCS / uid
    problems: list[str] = []
    if C.is_selected_list(meta.get("title", "")):
        return parse_selected_doc(uid, meta, verbose)
    kind = meta.get("source_kind") or ""
    article = d / "article.html"
    html = article.read_text(encoding="utf-8", errors="ignore") if article.exists() else ""

    fallback_text = ""
    if kind in ("docx", "doc"):
        # 扩展名不可信：实测有 1 份「.doc」其实是 ZIP（docx），按魔数路由
        src = next((d / f"attach.{e}" for e in ("docx", "doc") if (d / f"attach.{e}").exists()), None)
        if src is None:
            problems.append("attach-missing")
            return [], [], problems
        real = C.sniff_attach_kind(src.open("rb").read(8))
        if real == "pdf":
            problems.append("attach-pdf")
            return [], [], problems
        if real and real != src.suffix.lstrip("."):
            problems.append(f"attach-kind:{src.suffix.lstrip('.')}->{real}")

        blocks: list[tuple[str, list[list[str]]]] = []
        # 有 LibreOffice 就仍走它（转出来的表更规整），没有才用纯 Python ——
        # CI 的 runner 没装 LibreOffice，这条降级路让 390 份 .doc 公告不至于白跑。
        use_soffice = doc_mode == "soffice" or (doc_mode == "auto" and soffice is not None)
        if real == "doc" and not use_soffice:
            blocks = DT.blocks(src)
            if blocks:
                fallback_text = DT.plain_text(src)
            elif doc_mode == "python":
                problems.append("doc-text-empty")
                return [], [], problems
        if not blocks and real == "doc":     # 纯 Python 读不出表：转 docx 再读
            conv = convert_doc(src, soffice)
            if not conv:
                problems.append("doc-convert-failed")
                return [], [], problems
            blocks = C.docx_tables_with_ctx(conv)
            fallback_text = C.docx_text(conv)
        elif not blocks:                     # real == "docx"：本来就是 ZIP
            blocks = C.docx_tables_with_ctx(src)
            fallback_text = C.docx_text(src)
        scraped = "hkjc_docx" if real == "docx" else "hkjc_doc"
    else:
        blocks = C.html_tables_with_ctx(html)
        scraped = "hkjc_table"

    parsed = []
    for i, (ctx, table) in enumerate(blocks):
        info, recs = C.parse_entry_rows(table, ctx)
        if recs:
            parsed.append({"i": i, "info": clean_info(info), "recs": recs})
    if not parsed:
        problems.append(f"no-entry-table(tables={len(blocks)})")
        return [], [], problems

    title_zh = C.race_title_zh(meta.get("title", "")) or ""
    # uid 派生用 title_zh（冻结版），站点/库里的赛事名用 title_disp（会剥掉「暫定」「(更新)」等）
    title_disp = C.display_title_zh(meta.get("title", "")) or title_zh
    want = title_zh
    is_bm = C.is_baoming_list(meta.get("title", ""))

    def _score(p: dict) -> tuple:
        return table_score(p["info"], p["recs"], want, p["i"])

    best = max(parsed, key=_score)

    # 报名公告里附在主表后面的补充小表（海外马匹 / 澳门马匹）并回主表，不当成另一场赛事。
    # 先剔掉补充表再挑主表：补充表的信息行字少，table_score 的字符重合反而可能赢过主表。
    if len(parsed) > 1:
        rest = [p for p in parsed if not _is_addendum(sheet_name(p["info"], title_zh, intl_grade=is_bm))]
        if rest and len(rest) < len(parsed):
            rest_ids = {id(p) for p in rest}
            best = max(rest, key=_score)
            for p in parsed:
                if id(p) not in rest_ids:
                    best["recs"].extend(p["recs"])
            parsed = rest

    # 全文兜底：表头信息行缺字段时（个别公告的信息行被拆成两格），从整篇文字里再抓一遍
    # 全文兜底只对附件（docx/doc）做：那是整份文件，正文可信。
    # 内联型若拿整页文字兜底，会和上面一样把导航/页脚当数据。
    fallback = C.parse_header(fallback_text) if fallback_text else {}

    region = meta.get("region", "")
    announce_date = meta.get("announce_date", "")
    races: list[dict] = []
    entries: list[dict] = []
    if used is None:
        used = set()

    # 同一份公告 = 同一个赛马日：日期/马场/场次在各表之间可以互补
    # （「暫定宣佈」类公告的表常只有赛名，没有信息行）。途程绝不互补——每场不同。
    per: list[dict] = []
    for p in parsed:
        facts = C.parse_header(p["info"])
        if not facts.get("race_date") or not facts.get("distance"):
            for k, v in fallback.items():
                facts.setdefault(k, v)
        if is_bm and facts.get("race_date") and facts["race_date"] <= announce_date:
            # 報名名單上的日期是名單發出日 / 報名截止日，不是賽期：實測 2019 墨爾本盃寫 31/10/2019、
            # 2018 短途馬錦標寫 24/9/2018、2018 高松宮紀念賽寫 9/3/2018，都在公告日之前。
            # 丢掉它，赛期留给正式名单补（fill_facts_from_siblings / dedupe_same_race）。
            facts["race_date"] = None
        sub = sheet_name(p["info"], title_zh, intl_grade=is_bm)
        if sub and is_bm and not re.search(r"[\u4e00-\u9fff]", sub):
            # 2022 年那批報名名單的表头信息行是英文（「ENTRIES (First Stage)」「(For 4 year olds only)」），
            # 不是赛名：退回公告标题（寶馬香港打吡大賽2022 等），否则站点上会出现英文假赛事名。
            sub = None
        if sub and not C.display_title_zh(sub):
            # 表前文字只有「宣佈出賽馬匹名單」「最後宣佈出賽馬匹名單及排位」这类套话时，
            # sheet_name 会把它当成赛名，于是 race.title 丢了真正的赛事名，s4 清洗后又
            # 得到空串 → 这场赛事没有任何 name 行（fr-2019-法國打吡大賽：站点页在、
            # 检索索引里查不到，check_data 报「检索索引缺实体」）。
            # 套话不是赛名，退回公告标题（正赛的 uid 本来就取自公告标题）。
            sub = None
        per.append({"p": p, "sub": sub, "facts": facts})

    doc_ctx = {}
    for k in ("race_date", "venue", "venue_country", "session"):
        for item in per:
            v = item["facts"].get(k)
            if v:
                doc_ctx[k] = v
                break
    for item in per:
        for k, v in doc_ctx.items():
            if not item["facts"].get(k):
                item["facts"][k] = v

    for item in per:
        p, sub, facts = item["p"], item["sub"], item["facts"]

        suffixed = False
        if len(parsed) == 1 or (p is best and not sub):
            rid = uid                       # 正赛：沿用公告 uid，对外 URL 不变
        else:
            rid = C.race_uid_sub(facts.get("race_date") or announce_date, region, sub or title_zh)
            # 同一场赛事常被两份公告各覆盖一次（「XX賽馬日」含正赛表 + 单独的「XX」）。
            # 两份产出同名 uid，这里先加后缀避免主键撞车，去重阶段再并成一场。
            # 后缀优先用开跑时间（同日同名场次靠时间区分，比哈希好读）。
            if rid in used or rid == uid:
                tm = re.sub(r"\D", "", str(facts.get("race_time") or ""))[:4]
                cand = f"{rid}-{tm}" if tm else ""
                rid = cand if cand and cand not in used else f"{rid}-{C.short_hash(p['info'] + str(p['i']), 4)}"
                suffixed = True
        used.add(rid)

        race = {
            "race_uid": rid,
            "uid_suffixed": suffixed,
            # 報名/補充報名名單：早期版本，合并时只贡献名单，不抢正式名单的赛事行/uid。
            "_baoming": is_bm,
            "announce_date": announce_date,
            "region": region,
            # 表名可能整段是套话（「暫定宣佈出賽馬匹名單 歌劇錦標」），显示前先剥噪声
            "title": C.display_title_zh(sub) or title_disp or meta.get("title", ""),
            "article_url": meta.get("article_url", ""),
            "source_kind": kind or "inline",
            "table_count": len(parsed),
            "table_index": p["i"],
            "sheet_name": sub,
            "race_date": facts.get("race_date"),
            "race_time": facts.get("race_time"),
            "session": facts.get("session"),
            "grade": facts.get("grade"),
            "grade_cn": facts.get("grade_cn"),
            "venue": facts.get("venue"),
            "venue_country": C.venue_country_of(facts.get("venue"), region) or facts.get("venue_country"),
            "course": facts.get("course"),
            "distance": facts.get("distance"),
            "surface": facts.get("surface"),
            "entries_count": 0,
            "parsed_at": C.now_iso(),
        }
        ents = rows_to_entries(p["recs"], rid, scraped, meta.get("article_url", ""))
        race["entries_count"] = len(ents)
        races.append(race)
        entries.extend(ents)

        if not ents:
            problems.append(f"zero-entries({rid})")
        if not race["race_date"]:
            problems.append(f"no-race-date({rid})")
        if not race["distance"]:
            problems.append(f"no-distance({rid})")

    if len(parsed) > 1:
        problems.append(f"multi-table({len(parsed)} 场，已全部展开)")
    if verbose:
        print(f"  {uid}: {len(parsed)} 表 → {len(races)} 场 / {len(entries)} 匹")
    return races, entries, problems


def num_out(v):
    """CSV 里 126.0 读着像小数，整值就写成 126；空就空着。"""
    if v is None or v == "":
        return ""
    f = float(v)
    return int(f) if f.is_integer() else f


def dedupe_same_race(races: list[dict], entries: list[dict],
                     report: dict[str, dict]) -> tuple[list[dict], list[dict], dict[str, str]]:
    """同一场赛事被两份公告覆盖时并成一场，**名单取并集**。

    实测：HKJC 先发「XX賽馬日 – 名單」（一天多場，含正赛那张表），再发「XX – 名單」（单场）。
    两份公告的赛期 / 场次 / 途程 / 马场完全相同，就是同一场。

    2026-11-30 修：原来只留一份、另一份的名单整份丢掉，而挑选顺序是先看「uid 有没有
    后缀」再看行数——结果早期那份纯名单（无档位/骑师/磅重）常常赢过几天后的排位表。
    现在改成：赛事行按「行数多的优先」挑主记录，名单按 (马号, 马 uid) 取并集，
    同号同马时用对方的非空字段补全。这样「宣佈」的港译与「最後宣佈」的档位/骑师都在。

    第三个返回值是被并掉的 race_uid → 主记录 race_uid 的映射（逐篇公告的原始名单
    doc_entries 靠它改挂到主记录下）。
    """
    groups: dict[tuple, list[dict]] = {}
    for r in races:
        if not (r.get("race_date") and r.get("distance")):
            continue
        if r.get("session"):
            key = ("s", r["race_date"], r["session"], r["distance"], r.get("venue"))
        elif r.get("_selected") or r.get("_baoming"):
            # 获选名单没有场次（session 为空）；补充报名/早期报名也常没有场次、甚至没写马场。
            # 这两类按「赛期 + 途程 + 赛事名」配对（不靠 session/venue），让补充报名能并回获选名单那场。
            key = ("n", r["race_date"], r["distance"], _race_name_key(r.get("title", "")))
        else:
            continue
        groups.setdefault(key, []).append(r)

    drop: set[str] = set()
    mapping: dict[str, str] = {}
    by_race: dict[str, list[dict]] = {}
    for e in entries:
        by_race.setdefault(e["race_uid"], []).append(e)

    def _entry_key(e: dict) -> tuple:
        # 马 uid 最稳：早期「宣佈」名单没有马号，跟排位表对不上号就会重复成两行
        return ("uid", e["horse_uid"]) if e.get("horse_uid") else \
               ("no", e.get("saddle_no") or "", e.get("horse_zh") or e.get("horse_en") or "")

    def _merge(best: dict, group: list[dict]) -> None:
        kept = by_race.setdefault(best["race_uid"], [])
        index = {_entry_key(e): e for e in kept}
        for r in group:
            if r is best:
                continue
            for e in by_race.get(r["race_uid"], []):
                key = _entry_key(e)
                tgt = index.get(key)
                if tgt is None:
                    moved = dict(e)
                    moved["race_uid"] = best["race_uid"]
                    kept.append(moved)
                    index[key] = moved
                else:
                    for f, v in e.items():
                        if not tgt.get(f) and v:
                            tgt[f] = v
            drop.add(r["race_uid"])
            mapping[r["race_uid"]] = best["race_uid"]
            rep = report.get(r["race_uid"])
            if rep:
                rep["problems"] = ";".join(filter(None, [rep["problems"], f"duplicate-of:{best['race_uid']}"]))
        best["entries_count"] = len(kept)

    def _pick(group: list[dict]) -> dict:
        return max(group, key=lambda r: (not r.get("_baoming"),
                                         r["entries_count"] or 0,
                                         not r.get("uid_suffixed"),
                                         r["table_count"] == 1,
                                         r["announce_date"]))

    for group in groups.values():
        if len(group) < 2:
            continue
        # 報名/補充報名（早期名单）不能当主记录：即使它行数更多，也要让正式名单
        # （宣佈出賽 / 最後宣佈 / 獲選）当主记录，否则历史 uid 与公告链接会整体漂移。
        _merge(_pick(group), group)

    # 第二遍：報名/補充報名常是纯名单页——没有赛期/途程，上面按 (赛期, 途程) 分组进不去，
    # 而正式名单那场也可能同样没写赛期（香港经典一哩赛 / 打吡 / 主席锦标等内联名单）。
    # 这类按「赛事名归一 + 公告日相距 ≤90 天」认作同一场并回正式名单（名单取并集）。
    # 90 天：打吡第一階段报名（1 月）到最终名单（3 月）实测隔 52 天；同名赛事每年一届，不会跨年误并。
    formal: dict[str, list[dict]] = {}
    for r in races:
        if r["race_uid"] in drop or r.get("_baoming"):
            continue
        k = _race_name_key(r.get("title", ""))
        if k:
            formal.setdefault(k, []).append(r)
    for r in races:
        if r["race_uid"] in drop or not r.get("_baoming"):
            continue
        # 报名名单即使带上了赛期/途程（如 2024 打吡第三階段从表里取到了 4-28 / 2000 米），
        # 只要正式名单那场缺赛期（内联名单常见），第一遍按 (赛期, 途程) 就配不上；
        # HKJC 这类内联报名公告仍按「赛事名归一 + 公告日 ≤90 天」并回正式名单，
        # 避免留下 1 匹马的碎片赛事。海外同名让赛太多（「三歲以上馬讓賽」一周好几场），
        # 带赛期/途程的报名公告维持原口径不参与第二遍，防止跨场误并。
        if r.get("race_date") and r.get("distance") and not str(r["race_uid"]).startswith("hkjc-"):
            continue
        cands = []
        for d in formal.get(_race_name_key(r.get("title", "")), []):
            if d["race_uid"] == r["race_uid"]:
                continue
            if _gap_days(d.get("announce_date", ""), r.get("announce_date", "")) > 90:
                continue
            rd, dd = r.get("race_date"), r.get("distance")
            if rd and dd and d.get("race_date") and d.get("distance") \
                    and (d.get("race_date") != rd or d.get("distance") != dd):
                continue
            cands.append(d)
        if cands:
            _merge(_pick(cands), [r])

    if not drop:
        return races, entries, mapping
    kept_races = [r for r in races if r["race_uid"] not in drop]
    kept_entries = [e for r in kept_races for e in by_race.get(r["race_uid"], [])]
    print(f"同一赛事双公告：合并 {len(drop)} 场（名单取并集，保留 {len(kept_entries)} 行）")
    return kept_races, kept_entries, mapping


def _gap_days(a: str, b: str) -> int:
    from datetime import date
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except (TypeError, ValueError):
        return 10 ** 6


def _race_name_key(t: str) -> str:
    """赛事名归一，用于同赛事跨公告配对（报名/補充報名 vs 正式名单）。

    去：级别/途程/奖金后缀（「主席短途獎 一級賽–一二○○米（獎金…）」→「主席短途獎」）、
    年份（「2024寶馬香港打吡大賽」与「寶馬香港打吡大賽2024」同 key）、空白、
    「賽馬日/賽日/日」尾巴与末尾「賽/大賽」。
    """
    s = unicodedata.normalize("NFKC", C.display_title_zh(t or "") or t or "")
    s = re.sub(r"[（(](?:國際)?[一二三四五]級賽[)）]", "", s)
    s = re.sub(r"[（(]?(?:國際)?[一二三四五]級賽.*$", "", s)
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"(?:19|20)\d{2}", "", s)
    s = re.sub(r"(?:大賽|賽)?(?:賽馬日|賽日|日)$", "", s)
    return re.sub(r"(?:大賽|賽)$", "", s)


def fill_facts_from_siblings(races: list[dict], entries: list[dict],
                             report: dict[str, dict], *, thr: float = 0.8,
                             max_gap: int = 21) -> tuple[list[dict], list[dict]]:
    """缺赛期/途程的场次，从**同一赛事的另一场**补齐。

    为什么会有缺的：`XX – 宣佈出賽馬匹名單` 这类早期公告是纯名单页（内联表连信息行
    都没有），页面里根本没有赛期与途程——实测 654 篇里 85 篇如此，展开后 205 场缺
    `race_date`、192 场缺 `distance`。这些场次和几天后那份「最後宣佈…及排位」是同一场，
    只是 uid 不同（后者带日期后缀），`dedupe_same_race` 因为缺日期归不进同一组，于是
    库里会留下一场完整 + 一场无日期的孪生。

    判据只用公告自身数据，不外求：**同赛事名的马名集合重合 ≥80%**，且两场公告发布日
    相差 ≤21 天。补的是 race_date / race_time / session / venue / venue_country /
    course / distance / surface 这些「一场赛事恒定」的字段，不碰 entries。
    补上的场次在 parse_report 里记 `facts-from:<uid>`，可回溯；补不上就照旧报缺。
    """
    names: dict[str, set[str]] = {}
    for e in entries:
        en = (e.get("horse_en") or "").strip().lower()
        if en:
            names.setdefault(e["race_uid"], set()).add(en)

    donors = [r for r in races if r.get("race_date") and r.get("distance")]
    if not donors:
        return races, entries

    FILL = ("race_date", "race_time", "session", "venue", "venue_country",
            "course", "distance", "surface")
    filled = 0
    for r in races:
        if r.get("_selected"):
            continue
        if r.get("race_date") and r.get("distance"):
            continue
        mine = names.get(r["race_uid"]) or set()
        if not mine:
            continue
        my_key = _race_name_key(r.get("title", "")) if r.get("_baoming") else ""
        best, score = None, 0.0
        for d in donors:
            if d["race_uid"] == r["race_uid"]:
                continue
            if d.get("_selected") and not r.get("_baoming"):
                continue
            if _gap_days(d.get("announce_date", ""), r.get("announce_date", "")) > max_gap:
                continue
            other = names.get(d["race_uid"]) or set()
            if not other:
                continue
            ov = len(mine & other) / max(len(mine), 1)
            # 報名名單常比最终名单多（含退赛马），按马名重合算会掉到 80% 以下；
            # 同一赛事名 + 公告日相近（≤21 天）时直接认作同一场，不再看重合率。
            if my_key and my_key == _race_name_key(d.get("title", "")):
                ov = max(ov, 1.0)
            if ov > score:
                best, score = d, ov
        if best is None or score < thr:
            continue
        got = [k for k in FILL if not r.get(k) and best.get(k)]
        if not got:
            continue
        for k in got:
            r[k] = best[k]
        filled += 1
        rep = report.get(r["race_uid"])
        if rep is not None:
            rep["problems"] = ";".join(filter(None, [rep["problems"],
                                                     f"facts-from:{best['race_uid']}({score:.0%})"]))
    if filled:
        print(f"缺赛期/途程：按马名重合从同一赛事补齐 {filled} 场")
    return races, entries


def apply_race_facts(races: list[dict]) -> int:
    """人工核实的赛期/马场（data-src/race-facts.csv）→ 覆盖对应赛事字段。

    獲選馬匹名單公告本身不含赛日，赛期用 HKJC 官方赛果页核实的赛马日补；
    只覆盖文件里列出的 race_uid，未命中的条目会打印出来（uid 改名要同步改表）。
    """
    if not RACE_FACTS_CSV.exists():
        return 0
    facts = {r.get("race_uid"): r for r in C.read_csv(RACE_FACTS_CSV) if r.get("race_uid")}
    seen: set[str] = set()
    for r in races:
        f = facts.get(r.get("race_uid"))
        if not f:
            continue
        for k in ("race_date", "venue", "venue_country"):
            v = (f.get(k) or "").strip()
            if v:
                r[k] = v
        seen.add(r["race_uid"])
    unused = sorted(set(facts) - seen)
    if unused:
        print(f"  ! race-facts 有 {len(unused)} 条未命中：{unused[:5]}")
    return len(seen)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S3 · 解析公告出赛事与名单")
    ap.add_argument("--uid", default=None, help="只解析这一场")
    ap.add_argument("--limit", type=int, default=None, help="只解析前 N 场（调试用）")
    ap.add_argument("--soffice", default=None, help="LibreOffice 可执行文件路径（.doc 转换兜底用）")
    ap.add_argument("--doc-parse", choices=("auto", "python", "soffice"), default="auto",
                    help=".doc 解析方式：auto=有 LibreOffice 就转 docx、没有就用纯 Python（默认）")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args(argv)

    manifest = C.read_csv(C.DOCS / "manifest.csv")
    if not manifest:
        print(f"缺少 {C.DOCS / 'manifest.csv'}（先跑 python pipeline/s2_fetch_docs.py）")
        return 1
    if a.uid:
        manifest = [m for m in manifest if m["race_uid"] == a.uid]
    manifest = [m for m in manifest if m.get("status") == "ok"]
    if a.limit:
        manifest = manifest[: a.limit]

    soffice = find_soffice(a.soffice)
    has_doc = any(m.get("source_kind") == "doc" for m in manifest)
    if has_doc and a.doc_parse == "soffice" and not soffice:
        print("⚠ --doc-parse=soffice 但未找到 LibreOffice：.doc 会记为 doc-convert-failed")
    elif has_doc and a.doc_parse == "auto" and not soffice:
        print("· 未找到 LibreOffice：.doc 改走 doc_text 纯 Python 解析（不再跳过）")

    races: list[dict] = []
    entries: list[dict] = []
    report: list[dict] = []          # 一篇公告一行（审计用）
    race_report: dict[str, dict] = {}  # 一场赛事一条（去重时记问题用）
    used_uids: set[str] = set()
    for n, meta in enumerate(manifest, 1):
        race_rows, ents, problems = parse_doc(meta["race_uid"], meta, soffice, a.verbose,
                                              used_uids, a.doc_parse)
        races.extend(race_rows)
        entries.extend(ents)
        for r in race_rows:
            race_report[r["race_uid"]] = {"problems": ";".join(problems), "entries": r["entries_count"]}
        report.append({"race_uid": meta["race_uid"], "races": len(race_rows),
                       "entries": len(ents), "problems": ";".join(problems)})
        if n % 100 == 0:
            print(f"  … 已解析 {n}/{len(manifest)} 篇（{len(races)} 场）", flush=True)

    races, entries = merge_selected_races(races, entries, race_report)
    n_facts = apply_race_facts(races)
    if n_facts:
        print(f"人工赛期（race-facts.csv）：套用 {n_facts} 场")
    races, entries = fill_facts_from_siblings(races, entries, race_report)
    # 并集前的逐篇原始名单：dedupe 会把同一匹马在多篇公告里的行并成一行（doc_url 只留一篇的），
    # 赛事页要按公告分表展示各自原表，所以在这之前留一份快照，随后把 race_uid 映射到主记录。
    raw_entries = [dict(e) for e in entries]
    races, entries, doc_race = dedupe_same_race(races, entries, race_report)

    def final_race_uid(uid: str) -> str:
        seen: set[str] = set()
        while uid in doc_race and uid not in seen:
            seen.add(uid)
            uid = doc_race[uid]
        return uid

    # 被并掉的 race_uid → 主记录（s5 并集载入旧真源时据此跳过旧产物里的碎片赛事，
    # 不写的话旧真源会把已合并的报名公告场次重新补录回来，留下 1 匹马的假赛事）
    C.write_csv(C.CACHE / "race_merges.csv",
                [{"old_uid": u, "new_uid": final_race_uid(u)} for u in sorted(doc_race)],
                ["old_uid", "new_uid"])

    doc_entries = [dict(e, race_uid=final_race_uid(e["race_uid"])) for e in raw_entries]
    n_merged, n_created, n_left = resolve_unknown_horses(races, entries, doc_entries)
    if n_merged or n_created or n_left:
        print(f"未知产地马匹：并入正规实体 {n_merged} 组 · 补本地地区 {n_created} 组 · 未决 {n_left} 组")
    # 清洗后一条名单都不剩的赛事（原件只有分组标题行 / 退出行 / 非名单表）：整场不落库
    empty_races = [r["race_uid"] for r in races if not (r.get("entries_count") or 0)]
    if empty_races:
        races = [r for r in races if r["race_uid"] not in set(empty_races)]
        print(f"空名单赛事 {len(empty_races)} 场已剔除：{', '.join(empty_races[:4])}")

    C.write_csv(C.RACES_CSV, races, RACE_FIELDS)
    C.write_csv(C.ENTRIES_CSV, entries, ENTRY_FIELDS)
    C.write_csv(C.DOC_ENTRIES_CSV, doc_entries, ENTRY_FIELDS)
    C.write_csv(C.CACHE / "parse_report.csv", report, ["race_uid", "races", "entries", "problems"])

    no_date = sum(1 for r in races if not r.get("race_date"))
    no_dist = sum(1 for r in races if not r.get("distance"))
    thin = sum(1 for r in races if (r.get("entries_count") or 0) < 8)

    def lb_out(e):
        try:
            return not 100 <= float(e["lb"]) <= 140
        except (TypeError, ValueError):
            return False

    lb_bad = sum(1 for e in entries if lb_out(e))
    sex_bad = sum(1 for e in entries if e.get("sex") not in (None, "", "M", "F", "G"))
    print(f"\n赛事 {len(races)} 场 / 名单 {len(entries)} 行")
    print(f"缺赛期 {no_date} · 缺途程 {no_dist} · 名单 <8 匹 {thin} · 磅重越界 {lb_bad} · 性别异常 {sex_bad}")
    print(f"→ {C.RACES_CSV}\n→ {C.ENTRIES_CSV}")
    if thin or lb_bad or sex_bad:
        print("（有问题先看 cache/parse_report.csv，再抽原文核对，不要靠改阈值过检）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
