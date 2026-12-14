"""旧版二进制 Word（.doc / Word 97–2003 OLE2）纯标准库解析器。

不引入第三方 C 扩展/外部工具：仅通过 Python 标准库解析 MS-CFB 容器与 MS-DOC
WordDocument / Table / Data 流中的 Clx（PlcPcd）和 PlcfBtePapx（sprmPFInTable /
sprmPFTtp / sprmPHugePapx），输出与 ``docx_parser.py`` 同构的 ``ParsedDocument``。
"""
from __future__ import annotations

import re
import struct
from bisect import bisect_right
from pathlib import Path

from app.core.parsing.models import ParsedDocument
from app.request_tracing import traced

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREESECT = 0xFFFFFFFC
_INVALID_MSG = "文件损坏或暂不支持旧版 .doc 格式，请在 Word 中“另存为”.docx 后再上传。"
_ENCRYPTED_MSG = "不支持加密的 .doc 文档，请解密或另存为 .docx 后再上传。"

_FIELD_SHOW_RE = re.compile(r"\x13[^\x14\x15]*\x14([^\x15]*)\x15")
_FIELD_EMPTY_RE = re.compile(r"\x13[^\x15]*\x15")


class _CfbReader:
    """只读 MS-CFB（OLE2 复合文档）容器读取器，负责安全提取命名流。"""

    def __init__(self, data: bytes) -> None:
        if len(data) < 512 or data[:8] != _OLE_MAGIC:
            raise ValueError(_INVALID_MSG)
        sec_shift, mini_shift = struct.unpack_from("<HH", data, 0x1E)
        if sec_shift < 7 or sec_shift > 16 or mini_shift > sec_shift:
            raise ValueError(_INVALID_MSG)
        self.data = data
        self.sec_size = 1 << sec_shift
        self.mini_size = 1 << mini_shift
        self.sec_shift = sec_shift
        self.first_dir = struct.unpack_from("<I", data, 0x30)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 0x38)[0]
        self.first_minifat, self.num_minifat = struct.unpack_from("<II", data, 0x3C)
        first_difat, num_difat = struct.unpack_from("<II", data, 0x44)
        self.fat = self._load_fat(first_difat, num_difat)
        self.entries = self._load_directory()
        self.mini_stream, self.minifat = self._load_mini()

    def _sector_slice(self, sec: int) -> bytes:
        start = (sec + 1) * self.sec_size
        end = start + self.sec_size
        if start < 512 or end > len(self.data):
            raise ValueError(_INVALID_MSG)
        return self.data[start:end]

    def _load_fat(self, first_difat: int, num_difat: int) -> list[int]:
        difat = [s for s in struct.unpack_from("<109I", self.data, 0x4C) if s < _FREESECT]
        cur = first_difat
        per_sec = self.sec_size // 4
        seen: set[int] = set()
        for _ in range(min(num_difat, 4096)):
            if cur >= _FREESECT or cur in seen:
                break
            seen.add(cur)
            vals = struct.unpack_from(f"<{per_sec}I", self._sector_slice(cur), 0)
            difat.extend(s for s in vals[:-1] if s < _FREESECT)
            cur = vals[-1]
        fat: list[int] = []
        for s in difat:
            fat.extend(struct.unpack_from(f"<{per_sec}I", self._sector_slice(s), 0))
        return fat

    def _read_chain(self, start: int, size: int | None = None) -> bytes:
        if start >= _FREESECT:
            return b""
        out = bytearray()
        cur = start
        seen: set[int] = set()
        while cur < _FREESECT:
            if cur in seen or cur >= len(self.fat):
                raise ValueError(_INVALID_MSG)
            seen.add(cur)
            out.extend(self._sector_slice(cur))
            if size is not None and len(out) >= size:
                break
            cur = self.fat[cur]
        return bytes(out[:size] if size is not None else out)

    def _load_directory(self) -> dict[str, tuple[int, int, int]]:
        dir_bytes = self._read_chain(self.first_dir)
        entries: dict[str, tuple[int, int, int]] = {}
        for off in range(0, len(dir_bytes) - 127, 128):
            eb = dir_bytes[off:off + 128]
            nlen = struct.unpack_from("<H", eb, 0x40)[0]
            obj_type = eb[0x42]
            if obj_type == 0 or nlen < 2 or nlen > 64:
                continue
            name = eb[:nlen - 2].decode("utf-16-le", errors="ignore")
            start = struct.unpack_from("<I", eb, 0x74)[0]
            size = (struct.unpack_from("<Q", eb, 0x78)[0]
                    if self.sec_shift >= 12 else struct.unpack_from("<I", eb, 0x78)[0])
            entries[name] = (obj_type, start, size)
        return entries

    def _load_mini(self) -> tuple[bytes, list[int]]:
        root = self.entries.get("Root Entry")
        if not root or not root[2] or not self.num_minifat or self.first_minifat >= _FREESECT:
            return b"", []
        mini_stream = self._read_chain(root[1], root[2])
        mf_bytes = self._read_chain(self.first_minifat)
        minifat = list(struct.unpack_from(f"<{len(mf_bytes) // 4}I", mf_bytes, 0))
        return mini_stream, minifat

    def read_stream(self, name: str) -> bytes | None:
        entry = self.entries.get(name)
        if not entry or entry[0] != 2:
            return None
        _, start, size = entry
        if size == 0:
            return b""
        if size < self.mini_cutoff and self.minifat:
            out = bytearray()
            cur = start
            seen: set[int] = set()
            while cur < _FREESECT:
                if cur in seen or cur >= len(self.minifat):
                    raise ValueError(_INVALID_MSG)
                seen.add(cur)
                off = cur * self.mini_size
                out.extend(self.mini_stream[off:off + self.mini_size])
                if len(out) >= size:
                    break
                cur = self.minifat[cur]
            return bytes(out[:size])
        return self._read_chain(start, size)


def _scan_grpprl(grp: bytes, datastm: bytes, seen_huge: set[int]) -> tuple[bool, bool]:
    """扫描段落属性 sprm，判断该段是否位于表格内（sprmPFInTable）及是否为行尾 TTP（sprmPFTtp）。"""
    p = 0
    in_tbl = False
    is_ttp = False
    huge_off: int | None = None
    while p + 2 <= len(grp):
        sprm = struct.unpack_from("<H", grp, p)[0]
        spra = (sprm >> 13) & 7
        p += 2
        op = 0
        if spra in (0, 1):
            if p >= len(grp):
                break
            op = grp[p]
            p += 1
        elif spra in (2, 4, 5):
            if p + 2 > len(grp):
                break
            op = struct.unpack_from("<H", grp, p)[0]
            p += 2
        elif spra == 3:
            if p + 4 > len(grp):
                break
            op = struct.unpack_from("<I", grp, p)[0]
            p += 4
        elif spra == 7:
            p += 3
        elif spra == 6:
            if sprm == 0xD608:
                if p + 2 > len(grp):
                    break
                ln = struct.unpack_from("<H", grp, p)[0]
                p += 1 + ln
            else:
                if p >= len(grp):
                    break
                ln = grp[p]
                p += 1 + ln
        if sprm == 0x2416 and op:
            in_tbl = True
        elif sprm == 0x2417 and op:
            is_ttp = True
        elif sprm in (0x6645, 0x6646):
            huge_off = op
    if huge_off is not None and huge_off not in seen_huge and huge_off + 2 <= len(datastm):
        seen_huge.add(huge_off)
        cb_h = struct.unpack_from("<H", datastm, huge_off)[0]
        h_in, h_ttp = _scan_grpprl(datastm[huge_off + 2:huge_off + 2 + cb_h], datastm, seen_huge)
        in_tbl = in_tbl or h_in
        is_ttp = is_ttp or h_ttp
    return in_tbl, is_ttp


def _papx_ranges(wd: bytes, tbl: bytes, datastm: bytes) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """提取 WordDocument 中的表内段落与表格行尾 FC 区间（各自按起始地址有序）。"""
    if len(wd) < 0x010A:
        return [], []
    fc_papx, lcb_papx = struct.unpack_from("<II", wd, 0x0102)
    if lcb_papx <= 4 or fc_papx + lcb_papx > len(tbl):
        return [], []
    plc_papx = tbl[fc_papx:fc_papx + lcb_papx]
    m = (lcb_papx - 4) // 8
    if m <= 0:
        return [], []
    pns = struct.unpack_from(f"<{m}I", plc_papx, (m + 1) * 4)
    in_tbl_ranges: list[tuple[int, int]] = []
    ttp_ranges: list[tuple[int, int]] = []
    seen_huge: set[int] = set()
    for pn in pns:
        page = (pn & 0x3FFFFF) * 512
        if page + 512 > len(wd):
            continue
        fkp = wd[page:page + 512]
        crun = fkp[511]
        if (crun + 1) * 4 + crun * 13 > 511:
            continue
        rgfc = struct.unpack_from(f"<{crun + 1}I", fkp, 0)
        rgbx = fkp[(crun + 1) * 4:(crun + 1) * 4 + crun * 13]
        for k in range(crun):
            bo = rgbx[k * 13] * 2
            if bo == 0 or bo + 2 > 511:
                continue
            cb = fkp[bo]
            if cb == 0:
                cw = fkp[bo + 1]
                grp = fkp[bo + 4:bo + 2 + cw * 2]
            else:
                grp = fkp[bo + 3:bo + 1 + cb * 2]
            in_t, ttp = _scan_grpprl(grp, datastm, seen_huge)
            if in_t:
                in_tbl_ranges.append((rgfc[k], rgfc[k + 1]))
            if ttp:
                ttp_ranges.append((rgfc[k], rgfc[k + 1]))
    in_tbl_ranges.sort()
    ttp_ranges.sort()
    return in_tbl_ranges, ttp_ranges


def _in_sorted_ranges(fc: int, ranges: list[tuple[int, int]], starts: list[int]) -> bool:
    idx = bisect_right(starts, fc) - 1
    return idx >= 0 and ranges[idx][0] <= fc < ranges[idx][1]


def _extract_pieces(wd: bytes, tbl: bytes, ccp_text: int) -> list[tuple[str, int, int]]:
    """按 Clx Piece Table 还原字符片段 ``[(text, base_fc, step)]`` 并截齐主文档字符数。"""
    fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x01A2)
    if lcb_clx == 0 or fc_clx + lcb_clx > len(tbl):
        raise ValueError(_INVALID_MSG)
    clx = tbl[fc_clx:fc_clx + lcb_clx]
    pos = 0
    while pos < len(clx) and clx[pos] == 1:
        if pos + 3 > len(clx):
            raise ValueError(_INVALID_MSG)
        cb = struct.unpack_from("<H", clx, pos + 1)[0]
        pos += 3 + cb
    if pos + 5 > len(clx) or clx[pos] != 2:
        raise ValueError(_INVALID_MSG)
    lcb = struct.unpack_from("<I", clx, pos + 1)[0]
    plc = clx[pos + 5:pos + 5 + lcb]
    if len(plc) < 16 or (lcb - 4) % 12 != 0:
        raise ValueError(_INVALID_MSG)
    n = (lcb - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    pieces: list[tuple[str, int, int]] = []
    remaining = ccp_text
    for i in range(n):
        if remaining <= 0:
            break
        pcd_off = (n + 1) * 4 + i * 8
        fc_raw = struct.unpack_from("<I", plc, pcd_off + 2)[0]
        cnt = min(cps[i + 1] - cps[i], remaining)
        if cnt <= 0:
            continue
        comp = bool(fc_raw & 0x40000000)
        base_fc = (fc_raw & ~0x40000000) // 2 if comp else fc_raw
        step = 1 if comp else 2
        end_byte = base_fc + cnt * step
        if base_fc >= len(wd) or end_byte > len(wd):
            raise ValueError(_INVALID_MSG)
        raw = wd[base_fc:end_byte]
        text = raw.decode("cp1252", errors="ignore") if comp else raw.decode("utf-16-le", errors="ignore")
        pieces.append((text, base_fc, step))
        remaining -= len(text)
    return pieces


def _clean_text(s: str) -> str:
    s = _FIELD_SHOW_RE.sub(r"\1", s)
    s = _FIELD_EMPTY_RE.sub("", s)
    s = s.replace("\x0b", "\n")
    s = re.sub(r"[\x00-\x06\x08\x0e-\x1f]", "", s)
    return s.strip()


def _assemble_document(
    pieces: list[tuple[str, int, int]],
    in_tbl_ranges: list[tuple[int, int]],
    ttp_ranges: list[tuple[int, int]],
) -> ParsedDocument:
    """将带 FC 坐标的文本片段组装为与 docx_parser 同构的 blocks + tables。"""
    in_starts = [r[0] for r in in_tbl_ranges]
    ttp_starts = [r[0] for r in ttp_ranges]
    has_papx = bool(ttp_ranges)

    blocks: list[str] = []
    tables: list[list[list[str]]] = []
    cur_table: list[list[str]] = []
    cur_row: list[str] = []
    buf: list[str] = []

    flat = [(ch, base_fc + idx * step) for text, base_fc, step in pieces for idx, ch in enumerate(text)]
    for pos, (ch, fc) in enumerate(flat):
        if ch == "\x07":
            is_ttp = (_in_sorted_ranges(fc, ttp_ranges, ttp_starts)
                      if has_papx else (not buf and bool(cur_row)))
            if is_ttp:
                cur_table.append(cur_row)
                # 单元格内的分段（如表头「单价」换行「（含税，元）」）在行文本里接回，否则一行表格被拆成几行
                line = " | ".join(c.replace("\n", "") for c in cur_row if c.strip())
                if line:
                    blocks.append(line)
                cur_row = []
                buf = []
                # 无 PAPX 元数据时，若后续不再出现 \x07 则说明已到表尾。
                if not has_papx and (pos + 1 >= len(flat) or flat[pos + 1][0] in ("\r", "\x0c")):
                    tables.append(cur_table)
                    cur_table = []
            else:
                cur_row.append(_clean_text("".join(buf)))
                buf = []
        elif ch in ("\r", "\x0c"):
            in_t = _in_sorted_ranges(fc, in_tbl_ranges, in_starts) if in_tbl_ranges else bool(cur_row)
            if in_t:
                buf.append("\n")
            else:
                if cur_table:
                    tables.append(cur_table)
                    cur_table = []
                txt = _clean_text("".join(buf))
                buf = []
                if txt:
                    blocks.append(txt)
        else:
            buf.append(ch)
    if cur_table:
        tables.append(cur_table)
    tail = _clean_text("".join(buf))
    if tail:
        blocks.append(tail)
    return ParsedDocument(blocks=blocks, tables=tables, source="doc")


@traced
def parse_bytes(data: bytes) -> ParsedDocument:
    """从旧版二进制 .doc 字节流解析文档段落与表格；损坏/加密流抛出 ValueError。"""
    try:
        cfb = _CfbReader(data)
        wd = cfb.read_stream("WordDocument")
        if wd is None or len(wd) < 0x01AA or struct.unpack_from("<H", wd, 0)[0] != 0xA5EC:
            raise ValueError(_INVALID_MSG)
        flags = struct.unpack_from("<H", wd, 0x0A)[0]
        if flags & 0x0100:
            raise ValueError(_ENCRYPTED_MSG)
        tbl = cfb.read_stream("1Table" if (flags & 0x0200) else "0Table")
        if tbl is None:
            raise ValueError(_INVALID_MSG)
        datastm = cfb.read_stream("Data") or b""
        ccp_text = struct.unpack_from("<I", wd, 0x4C)[0]
        pieces = _extract_pieces(wd, tbl, ccp_text)
        in_tbl_ranges, ttp_ranges = _papx_ranges(wd, tbl, datastm)
        return _assemble_document(pieces, in_tbl_ranges, ttp_ranges)
    except ValueError:
        raise
    except (struct.error, IndexError) as exc:
        raise ValueError(_INVALID_MSG) from exc


@traced
def parse(path: str | Path) -> ParsedDocument:
    """从文件路径解析旧版二进制 .doc，返回 ParsedDocument(source='doc')。"""
    return parse_bytes(Path(path).read_bytes())
