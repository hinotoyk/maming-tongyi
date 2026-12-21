#!/usr/bin/env python3
"""纯 Python 读 .doc（OLE2 / Word 97-2003）→ 名单表，接口与 common.docx_tables_with_ctx 同形。

为什么不用 soffice：LibreOffice 只是「把二进制格式翻译成 docx」的中间人，我们真正需要的
只有两样东西——**文字流**和**单元格边界**。两样都在 WordDocument 流的 CLX 分片表里，
自己解析比装一个 300 MB 的办公套件可靠得多，也省掉每次 2–3 秒的进程启动。
（Windows 上原本还有 Word COM 兜底，但 CI 是 Linux，那条路一直走不到。）

解析层次：
  1. `_CFB`      —— 复合文档容器（FAT / MiniFAT / 目录项），拿出 WordDocument 与 1Table 两条流；
  2. `doc_text`  —— 按 FIB 的 `fcClx/lcbClx` 找分片表，逐片解码（cp1252 压缩片 / UTF-16 片）；
  3. `blocks`    —— 文字流切成单元格，再按「马号锚点」还原成一张张名单表。

为什么不按 `\\x07\\x07` 切行：合并单元格（退出马那一行后 6 列并成一格）会切出半个行。
这里改用**马号锚点**：第一列是马号时，行首 = 出现下一个期望马号的位置，后面列按位置对齐，
短行只丢尾部（被合并掉的正是退出马的空字段）。

不做（与 soffice 链路的差别）：样式、边框、图片、smartTag。解析名单表用不到。
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

SIG = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
FREE, ENDCHAIN, FATSECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD

HDR_HINT = ("馬名", "Horse Name")
HDR_NUM = ("馬號", "Saddle", "No.")


class _CFB:
    """OLE2 复合文档：只读，只取需要的两条流。"""

    def __init__(self, data: bytes) -> None:
        if data[:8] != SIG:
            raise ValueError("不是 OLE2 复合文档")
        self.d = data
        self.ss = 1 << struct.unpack_from("<H", data, 30)[0]
        self.mss = 1 << struct.unpack_from("<H", data, 32)[0]
        self.n_fat = struct.unpack_from("<I", data, 44)[0]
        self.dir_start = struct.unpack_from("<I", data, 48)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 56)[0]
        self.mini_fat_start = struct.unpack_from("<I", data, 60)[0]
        self.difat_start = struct.unpack_from("<I", data, 68)[0]
        self._fat = self._read_fat()
        self._minifat: list[int] | None = None
        self._root: tuple[int, int] | None = None
        self.entries = self._read_dir()

    def _sector(self, n: int) -> bytes:
        off = (n + 1) * self.ss
        return self.d[off: off + self.ss]

    def _read_fat(self) -> list[int]:
        difat = list(struct.unpack_from("<109I", self.d, 76))
        nxt = self.difat_start
        while nxt not in (ENDCHAIN, FREE) and len(difat) < 1_000_000:
            vals = struct.unpack_from(f"<{self.ss // 4}I", self._sector(nxt), 0)
            difat.extend(vals[:-1])
            nxt = vals[-1]
        fat: list[int] = []
        for s in difat[: self.n_fat]:
            if s < FATSECT:
                fat.extend(struct.unpack_from(f"<{self.ss // 4}I", self._sector(s), 0))
        return fat

    def _chain(self, start: int, fat: list[int]) -> list[int]:
        out, seen = [], set()
        n = start
        while n < FATSECT and n not in seen:
            seen.add(n)
            out.append(n)
            n = fat[n] if n < len(fat) else ENDCHAIN
        return out

    def _stream(self, start: int, size: int) -> bytes:
        if size >= self.mini_cutoff:
            return b"".join(self._sector(s) for s in self._chain(start, self._fat))[:size]
        if self._root is None:
            return b""
        rs, rz = self._root
        mini = b"".join(self._sector(s) for s in self._chain(rs, self._fat))[:rz]
        if self._minifat is None:
            self._minifat = []
            for s in self._chain(self.mini_fat_start, self._fat):
                self._minifat.extend(struct.unpack_from(f"<{self.ss // 4}I", self._sector(s), 0))
        out = bytearray()
        for m in self._chain(start, self._minifat):
            out += mini[m * self.mss: (m + 1) * self.mss]
        return bytes(out)[:size]

    def _read_dir(self) -> dict[str, bytes]:
        raw = b"".join(self._sector(s) for s in self._chain(self.dir_start, self._fat))
        out: dict[str, bytes] = {}
        for i in range(0, len(raw) - 127, 128):
            e = raw[i: i + 128]
            nlen, typ = struct.unpack_from("<H", e, 64)[0], e[66]
            if typ == 0 or nlen < 2:
                continue
            name = e[: nlen - 2].decode("utf-16-le", "ignore")
            start, size = struct.unpack_from("<I", e, 116)[0], struct.unpack_from("<Q", e, 120)[0]
            if typ == 5:                     # 根目录项：MiniFAT 的宿主流
                self._root = (start, size)
                continue
            out[name] = self._stream(start, size)
        return out


def doc_text(data: bytes) -> str:
    """复合文档 → 正文（保留 \\r 段落、\\x07 单元格/行、\\x13..\\x15 域）。"""
    cfb = _CFB(data)
    word = cfb.entries.get("WordDocument")
    if word is None:
        raise ValueError("没有 WordDocument 流")
    flags = struct.unpack_from("<H", word, 10)[0]
    tbl = cfb.entries.get("1Table" if flags & 0x0200 else "0Table")
    if tbl is None:
        # 没有表流：退化读 FIB 里的 fcMin/fcMac 区间，至少能拿到正文
        fc_min, fc_mac = struct.unpack_from("<II", word, 0x18)
        return word[fc_min:fc_mac].decode("cp1252", "ignore")

    fc_clx, lcb_clx = struct.unpack_from("<II", word, 0x01A2)
    clx = tbl[fc_clx: fc_clx + lcb_clx]
    i, plc = 0, b""
    while i < len(clx):
        if clx[i] == 1:                      # Prc：属性，跳过
            i += 3 + struct.unpack_from("<h", clx, i + 1)[0]
        elif clx[i] == 2:                    # Pcdt：分片表
            lcb = struct.unpack_from("<I", clx, i + 1)[0]
            plc = clx[i + 5: i + 5 + lcb]
            break
        else:
            break
    if not plc:
        return ""
    n = (len(plc) - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    base = (n + 1) * 4
    out: list[str] = []
    for k in range(n):
        fc = struct.unpack_from("<I", plc, base + k * 8 + 2)[0]
        chars = cps[k + 1] - cps[k]
        if fc & 0x40000000:                  # 压缩片：单字节 cp1252
            off = (fc & 0x3FFFFFFF) // 2
            out.append(word[off: off + chars].decode("cp1252", "ignore"))
        else:                                # 未压缩片：UTF-16LE
            off = fc & 0x3FFFFFFF
            out.append(word[off: off + chars * 2].decode("utf-16-le", "ignore"))
    return "".join(out)


def strip_fields(t: str) -> str:
    """域代码只留结果（\\x13 指令 \\x14 结果 \\x15）。"""
    out, stack = [], []
    for ch in t:
        if ch == "\x13":
            stack.append([])
        elif ch == "\x14":
            if stack:
                stack[-1] = []
        elif ch == "\x15":
            if stack:
                out.extend(stack.pop())
        elif stack:
            stack[-1].append(ch)
        else:
            out.append(ch)
    for s in stack:
        out.extend(s)
    return "".join(out)


def _cell(s: str) -> str:
    return re.sub(r"[ \t\x0b\x0c]+", " ", s.replace("\r", " ")).strip()


_HDR_WORDS = ("/", "馬", "Horse", "Saddle", "No.", "Gear", "Draw", "Rating", "Wt", "Sex", "Age",
              "Trainer", "Jockey", "後備", "Reserve", "配備", "排位", "評分", "負磅", "性別",
              "馬齡", "練馬師", "騎師", "馬名", "Name", "Cloth", "Current", "Domestic")


def _hdr_start(cells: list[str], i: int, limit: int = 16) -> int:
    """表头第一格：从含「馬名」的格子往回走，只要前格还像表头就继续。

    「像表头」= 非空、短（≤28 字）、含表头词。长度上限是关键：表前的赛事信息段落
    往往几百字并且含「馬」字，靠它挡住，不会被一路走进 preamble。
    """
    s = i
    while s > 0 and i - s < limit:
        prev = cells[s - 1]
        if not prev or len(prev) > 28 or prev.isdigit():
            break
        if not any(w in prev for w in _HDR_WORDS):
            break
        s -= 1
    return s


def _header_groups(cells: list[str], gap: int = 24) -> list[int]:
    """每张表的表头起点（去重后的）。

    中英分列的表头里，`Horse Name` 与 `馬名` 是**两格**，都会命中 HDR_HINT。
    直接把命中位置当表边界，会把同一行表头切成两张表：前一张 0 行、后一张从
    半个表头开始算。所以把相距 ≤ gap 格的命中并成一组。
    """
    out: list[int] = []
    for i, c in enumerate(cells):
        if not any(h in c for h in HDR_HINT):
            continue
        if out and i - out[-1] <= gap:
            continue
        out.append(i)
    return out


def _ctx(cells: list[str], h: int, span: int = 8) -> str:
    """表前文字：赛事名 / 途程 / 日期 / 马场 / 场次 / 开跑时间，一段一格。

    .doc 里这些段落通常在表格前合成**一格**（`…最後宣佈出賽馬匹名單及排位\\r`），
    与 docx 的 gridSpan 信息行是同一种东西，直接当 ctx 交给 parse_entry_rows。
    起点要从表头第一格往前找，否则会抓到「Gear/ 配備」这种表格自己的表头格。
    """
    for i in range(_hdr_start(cells, h) - 1, max(-1, h - 1 - span), -1):
        c = cells[i]
        if not c or c.isdigit():
            continue
        if len(c) >= 8:
            return c
    return ""


def _cells_of(text: str) -> list[str]:
    """正文 → 单元格序列。

    有一类公告（早年日文、英爱公告常见）把整张名单**塞进一个单元格**：行与行之间是
    段落标记（\\r\\r），只有列头「馬名 / 練馬師」各占一段。soffice 会把它猜成一张表，
    裸文本里却连 \\(\\x07\\) 都没有。所以这种「单元格里包着表」的先按段落拆开。
    """
    out: list[str] = []
    for raw in text.split("\x07"):
        parts = raw.split("\r")
        if len(parts) >= 8 and any(p.strip() in ("馬名", "Horse Name") for p in parts):
            out.extend(_cell(p) for p in parts)
        else:
            out.append(_cell(raw))
    return out


def blocks(path: str | Path) -> list[tuple[str, list[list[str]]]]:
    """一份 .doc → [(表前文字, 表)]，与 common.docx_tables_with_ctx 同形。

    一份公告常有 4–10 张表（一个转播赛马日 = 多场），按文档顺序返回。
    """
    p = Path(path)
    try:
        text = strip_fields(doc_text(p.read_bytes()))
    except (OSError, ValueError, struct.error):
        return []
    if not text:
        return []
    cells = _cells_of(text)
    hdr_at = _header_groups(cells)
    out: list[tuple[str, list[list[str]]]] = []
    for k, h in enumerate(hdr_at):
        stop = hdr_at[k + 1] if k + 1 < len(hdr_at) else len(cells)
        tab = (_table_with_anchor(cells, h, stop)
               or _table_without_anchor(cells, h, stop))
        if tab:
            out.append((_ctx(cells, h), tab))
    return out


def tables(path: str | Path) -> list[list[list[str]]]:
    """只要表，不要表前文字。"""
    return [t for _, t in blocks(path)]


def plain_text(path: str | Path, limit: int = 40000) -> str:
    """整篇文字（去域代码、压空白），给 s3 的表头兜底解析用。"""
    p = Path(path)
    try:
        text = strip_fields(doc_text(p.read_bytes()))
    except (OSError, ValueError, struct.error):
        return ""
    return re.sub(r"\s+", " ", text.replace("\x07", " "))[:limit]


_SMALL_NUM = re.compile(r"^\d{1,2}$")
_NAME_CH = re.compile(r"[A-Za-z\u3400-\u9fff]")


def _is_row_start(cells: list[str], p: int, stop: int) -> bool:
    """p 像不像一行的行首。

    结构信号比数字信号可靠：**每行都以一个空单元格收尾**，所以「前一格是空 + 本格是
    小整数」就是行界；行内不可能出现（马名、评分、练马师都非空且非纯数字）。
    再加「后 1–4 格内出现马名」这一条，挡住「空格 + 数字」恰好落在别处的巧合。

    试过再叠一条「号码 = 期望序号」，反而更糟：行内的马龄/排位常常正好等于下一个
    序号，错的行距也能一路推到底，反而赢过正确的行距（实测整表错列）。
    英爱公告里还有整行不填起步号的情形（`'' , '26' , '' , 马名`），结构信号同样成立。
    """
    if p <= 0 or p >= stop:
        return False
    c = cells[p]
    if not _SMALL_NUM.match(c):
        return False
    if cells[p - 1] != "":
        return False
    return any(p + k < stop and len(cells[p + k]) >= 3 and _NAME_CH.search(cells[p + k])
               for k in range(1, 5))


def _anchor_run(cells: list[str], a0: int, pitch: int, stop: int) -> list[int] | None:
    """从 a0 起按行距往前走，返回每一行的行首下标。

    每步先在「上一行 + 行距 ±4」内找行首，容忍合并单元格造成的少量错位；
    找不到就按行距再试一次（表中插入图例/分隔行的情形），连失两次即止。
    """
    if not 6 <= pitch <= 24:
        return None
    anchors, cursor, misses = [a0], a0, 0
    while misses < 2 and len(anchors) < 64:
        target = cursor + pitch
        if target >= stop:
            break
        cand = [p for p in range(max(cursor + 1, target - 4), min(target + 5, stop))
                if _is_row_start(cells, p, stop)]
        if not cand:
            misses += 1
            cursor = target                  # 整行缺失/被图例隔断：按行距越过去再试
            continue
        p = min(cand, key=lambda x: abs(x - target))
        anchors.append(p)
        cursor = p
        misses = 0
    return anchors if len(anchors) >= 3 else None


def _table_with_anchor(cells: list[str], h: int, stop: int) -> list[list[str]] | None:
    """用行首锚点切行。

    行距不靠「第一个 2 号在哪」猜（表里满是 2 字小整数：马龄、班次、名次、排位），
    而是先把所有**行首**位置找出来（`_is_row_start` 的结构判据），再取相邻行首间距的
    众数当行距。让赛的「正选 + 後備」分段编号（1, 28, 2, 3…）也不会打乱——行距是
    相邻行首的距离，跟号码本身无关。

    不要求马号连续：退出马的行被删掉、或某些行压根没有起步号，位置照样连续。
    """
    starts = [p for p in range(h + 2, stop) if _is_row_start(cells, p, stop)]
    if not starts:
        return None
    a0 = starts[0]
    pitch_pool = [b - a for a, b in zip(starts, starts[1:]) if 6 <= b - a <= 24]
    if not pitch_pool:
        return None
    anchors = _anchor_run(cells, a0, max(set(pitch_pool), key=pitch_pool.count), stop)
    if not anchors:
        return None
    gaps = [b - a for a, b in zip(anchors, anchors[1:])]
    cols = max(set(gaps), key=gaps.count)
    if not 6 <= cols <= 24:
        return None

    # 两段号（起步号 + 马号）的表：起步号空着的行，号码格比行首右移一格。
    # 只在这类表上才做这个修正——单号表也常常「行尾空 + 空行」，一律左移会把整表切错。
    # 表头写了两段号、但数据行只填一段的表也存在（表头挂 Starter No.，行里没有该列），
    # 所以再验一次第一行：紧跟着的也是号码，才算真有起步号列。
    hdr_text = cells[_hdr_start(cells, h): anchors[0]]
    two_col = (sum(1 for c in hdr_text if any(k in c for k in HDR_NUM)) >= 2
               and anchors[0] + 1 < stop and bool(_SMALL_NUM.match(cells[anchors[0] + 1])))
    bounds = []
    for p in anchors:
        shift = -1 if two_col and not (p + 1 < stop and _SMALL_NUM.match(cells[p + 1])) else 0
        bounds.append(max(0, p + shift))
    bounds.append(stop)

    head = cells[_hdr_start(cells, h):][:cols]      # 表头宽度 = 行宽，直接对齐取
    head += [""] * (cols - len(head))
    rows: list[list[str]] = []
    for a, b in zip(bounds, bounds[1:]):
        row = cells[a:b]
        if len(row) > cols:                  # 合并格被拆成多格时截尾（退出马那行常见）
            row = row[:cols]
        if len(row) >= 3 or (rows and row):
            rows.append(row + [""] * (cols - len(row)))
    if len(rows) < 2:
        return None
    return [head] + rows


def _table_without_anchor(cells: list[str], h: int, stop: int) -> list[list[str]] | None:
    """无马号列：空单元格即行界。表头固定按 4 列（英名/港译/练马师英/中）重建。"""
    head_cells = [c for c in cells[max(0, h - 4): min(stop, h + 6)] if c]
    if not any("馬名" in c for c in head_cells):
        return None
    if not any(any(k in c for k in ("練馬師", "Trainer")) for c in head_cells):
        return None
    if any(any(k in c for k in HDR_NUM) for c in head_cells):
        return None
    pieces, buf = [], []
    for c in cells[h + 1: stop]:
        if c:
            buf.append(c)
        elif buf:
            pieces.append(buf)
            buf = []
    if buf:
        pieces.append(buf)
    rows4 = [p for p in pieces if len(p) == 4]
    # 報名馬匹名單（.doc 整表塞在一格）：行是 6 列 [英名, 港译, 馬齡, 性別, 练师英, 练师中]，
    # 每段第一行还带「參賽國/地區」分组格（7 列）。按列数拆回 6 列标准表头。
    rows6: list[list[str]] = []
    for p in pieces:
        if len(p) == 7:
            p = p[1:]
        if len(p) == 6:
            rows6.append(p)
    # 6 列行更多时按 6 列表返回：4 列表尾常混进少量脚注/后备行（实测 5 条 vs 43 条），
    # 不能因为「≥4 条 4 列行」就抢先把主表丢掉。
    if len(rows6) >= 4 and len(rows6) > len(rows4):
        return [["Horse Name", "馬名", "馬齡", "性別", "Trainer", "練馬師"]] + rows6
    if len(rows4) >= 4:                            # 少于 4 匹的「名单」不是名单，是误判
        return [["Horse Name", "馬名", "Trainer", "練馬師"]] + rows4
    return None


if __name__ == "__main__":
    import sys

    for arg in sys.argv[1:]:
        f = Path(arg)
        bl = blocks(f)
        print(f"{f.name}: {len(bl)} 表 / {[len(t) - 1 for _, t in bl]} 行")
        for ctx, tb in bl[:1]:
            print("  ctx:", ctx[:80])
            for row in tb[:3]:
                print("   ", row)
