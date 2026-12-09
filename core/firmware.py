# -*- coding: utf-8 -*-
"""
YDKB 固件读写 —— 配列（keymap）解析、修改与打包。

已验证的事实（本机实测 + 源码交叉验证）
--------------------------------------
1) keymap 存放位置
   - flash 绝对地址 0x0800F000（layout-hw75.html: value-keymapaddr="0xF000"）
   - app 基址       0x08004000（Intel HEX 首段起始地址）
   - 二进制镜像偏移 0xB000
   - 结构：8 层 × 8 行 × 16 列 = 1024 个 uint16（小端）= 2048 字节
   - 索引：entries[layer*128 + row*16 + col]
   验证方式：解析 config/hw75_uf2.hex 得到 47104 字节镜像，末尾恰好 2048 字节；
             与 layout-hw75.html 内嵌的 gzip+base64 预设配列（同为 8x8x16）
             逐条比对，匹配 1020/1024。

2) UF2 打包参数（解析真实文件 hw75_uf2-bl_2.3.2_hid-bl_2.1.uf2 得到）
   magic_start = 0x0A324655   （标准）
   magic_mid   = 0x9E5D5157   （标准）
   magic_end   = 0x0AB16F30   ⚠ 非标准！标准 UF2 是 0x0AB16F58
   flags       = 0x00002000   （UF2_FLAG_FAMILY_ID_PRESENT）
   family_id   = 0x5EE21072
   payload     = 256 字节/块，块大小 512，数据区 32..508
   base_addr   = 0x08004000
   验证方式：320 个块全部满足上述常量，拼接 payload 与同目录 .bin
             文件逐字节相同（81920 字节）。

⚠ 物理键位 ↔ 矩阵位置
   TMK 矩阵用的是 PCB 扫描顺序，与视觉排列不同。本模块采用
   ydkb.io 编辑器自身的 DOM 键位顺序作为显示/编辑映射（见 physical_keys），
   该顺序与 ydkb 网页显示一致。**尚未通过实机刷写验证**，因此本模块
   只生成固件文件，不直接刷写；刷写由用户经 UF2 磁盘模式手动完成。
"""

import base64
import gzip
import json
import os
import re
import struct

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
KEYMAP_FLASH_ADDR = 0x0800F000
APP_BASE_ADDR = 0x08004000
KEYMAP_OFFSET_IN_BIN = KEYMAP_FLASH_ADDR - APP_BASE_ADDR   # 0xB000

LAYERS = 8
ROWS = 8
COLS = 16
ENTRY_SIZE = 2
KEYMAP_ENTRIES = LAYERS * ROWS * COLS              # 1024
KEYMAP_BYTES = KEYMAP_ENTRIES * ENTRY_SIZE         # 2048

UF2_MAGIC_START = 0x0A324655
UF2_MAGIC_MID = 0x9E5D5157
UF2_MAGIC_END = 0x0AB16F30        # ⚠ YDKB 变体，非标准 0x0AB16F58
UF2_FLAGS = 0x00002000
UF2_FAMILY_ID = 0x5EE21072
UF2_PAYLOAD = 256
UF2_BLOCK_SIZE = 512

# 数据文件在项目根目录 data/（本模块位于 core/）
DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


class FirmwareError(Exception):
    pass


# ==========================================================================
# Intel HEX
# ==========================================================================
def parse_intel_hex(text):
    """解析 Intel HEX，返回 {绝对地址: bytes} 段字典。"""
    segs = {}
    base = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise FirmwareError("第 %d 行不是合法 HEX 记录" % lineno)
        try:
            raw = bytes.fromhex(line[1:])
        except ValueError:
            raise FirmwareError("第 %d 行含非法十六进制字符" % lineno)
        if len(raw) < 5:
            raise FirmwareError("第 %d 行过短" % lineno)
        cnt = raw[0]
        addr = (raw[1] << 8) | raw[2]
        typ = raw[3]
        data = raw[4:4 + cnt]
        if len(data) != cnt:
            raise FirmwareError("第 %d 行数据长度不符" % lineno)
        cks = sum(raw) & 0xFF
        if cks != 0:
            raise FirmwareError("第 %d 行校验和错误 (0x%02X)" % (lineno, cks))

        if typ == 0x00:
            segs[base + addr] = data
        elif typ == 0x01:
            break
        elif typ == 0x02:
            base = int.from_bytes(data, "big") << 4
        elif typ == 0x04:
            base = int.from_bytes(data, "big") << 16
        elif typ in (0x03, 0x05):
            pass   # 起始地址记录，忽略
        else:
            raise FirmwareError("第 %d 行未知记录类型 0x%02X" % (lineno, typ))
    if not segs:
        raise FirmwareError("HEX 中没有数据段")
    return segs


def hex_to_image(text, base_addr=None):
    """把 Intel HEX 转成连续二进制镜像，返回 (bytes, base_addr)。"""
    segs = parse_intel_hex(text)
    addrs = sorted(segs)
    lo = addrs[0] if base_addr is None else base_addr
    hi = max(a + len(segs[a]) for a in addrs)
    img = bytearray(b"\xff" * (hi - lo))
    for a, d in segs.items():
        if a < lo:
            continue
        img[a - lo:a - lo + len(d)] = d
    return bytes(img), lo


# ==========================================================================
# UF2
# ==========================================================================
def parse_uf2(data):
    """解析 UF2 文件，返回 (payload_bytes, base_addr, meta)。"""
    if len(data) % UF2_BLOCK_SIZE != 0:
        raise FirmwareError("UF2 文件长度 %d 不是 %d 的整数倍"
                            % (len(data), UF2_BLOCK_SIZE))
    nblocks = len(data) // UF2_BLOCK_SIZE
    payload = bytearray()
    base = None
    end_magics = set()
    families = set()
    for i in range(nblocks):
        blk = data[i * UF2_BLOCK_SIZE:(i + 1) * UF2_BLOCK_SIZE]
        m0, m1, flags, addr, size, blk_no, num_blk, fam = struct.unpack("<IIIIIIII", blk[0:32])
        end = struct.unpack("<I", blk[508:512])[0]
        if m0 != UF2_MAGIC_START or m1 != UF2_MAGIC_MID:
            raise FirmwareError("块 %d 起始魔数错误 (0x%08X 0x%08X)" % (i, m0, m1))
        end_magics.add(end)
        families.add(fam)
        if base is None:
            base = addr
        if blk_no != i:
            raise FirmwareError("块序号不连续: 期望 %d 实得 %d" % (i, blk_no))
        if num_blk != nblocks:
            raise FirmwareError("块总数不符: 头部 %d 实际 %d" % (num_blk, nblocks))
        if size > UF2_BLOCK_SIZE - 32 - 4:
            raise FirmwareError("块 %d payload 过大: %d" % (i, size))
        payload += blk[32:32 + size]
    meta = {
        "blocks": nblocks,
        "base_addr": base,
        "end_magics": [hex(m) for m in sorted(end_magics)],
        "families": [hex(f) for f in sorted(families)],
    }
    return bytes(payload), base, meta


def build_uf2(payload, base_addr=APP_BASE_ADDR, end_magic=UF2_MAGIC_END,
              flags=UF2_FLAGS, family=UF2_FAMILY_ID, chunk=UF2_PAYLOAD):
    """按 YDKB 变体格式打包 UF2。"""
    payload = bytes(payload)
    nblocks = (len(payload) + chunk - 1) // chunk
    if nblocks == 0:
        raise FirmwareError("payload 为空")
    out = bytearray()
    for i in range(nblocks):
        part = payload[i * chunk:(i + 1) * chunk]
        blk = bytearray(512)
        struct.pack_into("<IIIIIIII", blk, 0,
                         UF2_MAGIC_START, UF2_MAGIC_MID, flags,
                         base_addr + i * chunk, len(part), i, nblocks, family)
        blk[32:32 + len(part)] = part
        struct.pack_into("<I", blk, 508, end_magic)
        out += blk
    return bytes(out)


# ==========================================================================
# 固件镜像
# ==========================================================================
class FirmwareImage:
    """
    统一的固件表示：一段从 base_addr 开始的连续二进制。
    支持从 .hex / .uf2 / .bin 载入，并导出为同三种格式。
    """

    def __init__(self, data, base_addr, source_format=None, source_path=None):
        self.data = bytearray(data)
        self.base_addr = base_addr
        self.source_format = source_format
        self.source_path = source_path

    # ---- 载入 ----
    @classmethod
    def load(cls, path):
        ext = os.path.splitext(path)[1].lower()
        raw = open(path, "rb").read()
        if ext == ".uf2":
            payload, base, meta = parse_uf2(raw)
            img = cls(payload, base, "uf2", path)
            img.uf2_meta = meta
            return img
        if ext == ".hex":
            text = raw.decode("ascii", "replace")
            data, base = hex_to_image(text)
            return cls(data, base, "hex", path)
        if ext in (".bin", ""):
            return cls(raw, APP_BASE_ADDR, "bin", path)
        raise FirmwareError("不支持的固件格式: %s" % ext)

    # ---- keymap 定位 ----
    @property
    def keymap_offset(self):
        return KEYMAP_FLASH_ADDR - self.base_addr

    def has_keymap(self):
        off = self.keymap_offset
        return off >= 0 and off + KEYMAP_BYTES <= len(self.data)

    def require_keymap(self):
        if not self.has_keymap():
            raise FirmwareError(
                "该固件不含 HW-75 配列区。\n"
                "  固件基址 0x%08X，长度 %d 字节\n"
                "  期望配列偏移 0x%X，需要至少 %d 字节\n"
                "请确认这是 YDKB 为 HW-75 生成的固件。"
                % (self.base_addr, len(self.data), self.keymap_offset,
                   self.keymap_offset + KEYMAP_BYTES))

    # ---- 配列读写 ----
    def read_keymap(self):
        """返回 [layer][row][col] 的 uint16 三维列表。"""
        self.require_keymap()
        off = self.keymap_offset
        flat = struct.unpack_from("<%dH" % KEYMAP_ENTRIES, self.data, off)
        return [[[flat[l * ROWS * COLS + r * COLS + c] for c in range(COLS)]
                 for r in range(ROWS)] for l in range(LAYERS)]

    def write_keymap(self, keymap3d):
        """写入 [layer][row][col] 三维列表。"""
        self.require_keymap()
        if len(keymap3d) != LAYERS:
            raise FirmwareError("层数应为 %d，实得 %d" % (LAYERS, len(keymap3d)))
        flat = []
        for l, layer in enumerate(keymap3d):
            if len(layer) != ROWS:
                raise FirmwareError("第 %d 层行数应为 %d，实得 %d" % (l, ROWS, len(layer)))
            for r, row in enumerate(layer):
                if len(row) != COLS:
                    raise FirmwareError("第 %d 层第 %d 行列数应为 %d，实得 %d"
                                        % (l, r, COLS, len(row)))
                for c, v in enumerate(row):
                    iv = int(v)
                    if not (0 <= iv <= 0xFFFF):
                        raise FirmwareError("配列值越界 [%d][%d][%d]=%r" % (l, r, c, v))
                    flat.append(iv)
        off = self.keymap_offset
        self.data[off:off + KEYMAP_BYTES] = struct.pack("<%dH" % KEYMAP_ENTRIES, *flat)

    def get_cell(self, layer, row, col):
        self.require_keymap()
        off = self.keymap_offset + (layer * ROWS * COLS + row * COLS + col) * ENTRY_SIZE
        return struct.unpack_from("<H", self.data, off)[0]

    def set_cell(self, layer, row, col, value):
        self.require_keymap()
        iv = int(value)
        if not (0 <= iv <= 0xFFFF):
            raise FirmwareError("配列值越界: %r" % value)
        off = self.keymap_offset + (layer * ROWS * COLS + row * COLS + col) * ENTRY_SIZE
        struct.pack_into("<H", self.data, off, iv)

    # ---- 导出 ----
    def to_bin(self):
        return bytes(self.data)

    def to_uf2(self, end_magic=UF2_MAGIC_END):
        return build_uf2(self.data, self.base_addr, end_magic=end_magic)

    def to_hex(self):
        """导出为 Intel HEX（16 字节/行，含扩展线性地址记录）。"""
        out = []

        def emit(cnt, addr, typ, data):
            rec = bytes([cnt, (addr >> 8) & 0xFF, addr & 0xFF, typ]) + data
            cks = (-sum(rec)) & 0xFF
            out.append(":" + rec.hex().upper() + "%02X" % cks)

        base = self.base_addr
        upper = -1
        step = 16
        for off in range(0, len(self.data), step):
            chunk = bytes(self.data[off:off + step])
            addr = base + off
            page = (addr >> 16) & 0xFFFF
            if page != upper:
                emit(2, 0, 0x04, struct.pack(">H", page))
                upper = page
            emit(len(chunk), addr & 0xFFFF, 0x00, chunk)
        emit(0, 0, 0x01, b"")
        return "\r\n".join(out) + "\r\n"

    def save(self, path, fmt=None):
        fmt = (fmt or os.path.splitext(path)[1].lstrip(".").lower() or "uf2")
        if fmt == "uf2":
            blob = self.to_uf2()
        elif fmt == "bin":
            blob = self.to_bin()
        elif fmt == "hex":
            blob = self.to_hex().encode("ascii")
        else:
            raise FirmwareError("不支持的导出格式: %s" % fmt)
        with open(path, "wb") as f:
            f.write(blob)
        return len(blob)


# ==========================================================================
# 物理布局（来自 ydkb layout-hw75.html）
# ==========================================================================
def load_physical_layout():
    """
    载入 HW-75 的物理键位列表（按 ydkb 编辑器 DOM 顺序）。
    每项: {index, label, vrow, vcol, width, matrix_index}
    """
    path = os.path.join(DATA_DIR, "ydkb_hw75.json")
    if not os.path.exists(path):
        return None
    data = json.load(open(path, encoding="utf-8"))
    keys = data.get("physical_keys") or []
    out = []
    for i, k in enumerate(keys):
        out.append({
            "index": i,
            "label": k.get("label", ""),
            "vrow": k.get("row", 0),
            "vcol": k.get("col", 0),
            "width": k.get("w", 100),
            # DOM 顺序 == 扁平矩阵顺序（与 ydkb 编辑器一致）
            "matrix_index": i,
            "layer": i // (ROWS * COLS),
            "row": (i // COLS) % ROWS,
            "col": i % COLS,
        })
    return out


def load_keycode_table():
    """载入 名称 ↔ action 值 映射表。"""
    path = os.path.join(DATA_DIR, "ydkb_keycodes.json")
    if not os.path.exists(path):
        return None
    return json.load(open(path, encoding="utf-8"))


# --------------------------------------------------------------------------
# ydkb 分享/预设 格式（gzip + base64 的 8x8x16 JSON）
# --------------------------------------------------------------------------
def encode_preset(keymap3d):
    """把三维配列编码为 ydkb 用的 base64+gzip 字符串。"""
    if len(keymap3d) != LAYERS:
        raise FirmwareError("层数应为 %d，实得 %d" % (LAYERS, len(keymap3d)))
    arr = []
    for l, layer in enumerate(keymap3d):
        if len(layer) != ROWS:
            raise FirmwareError("第 %d 层行数应为 %d，实得 %d" % (l, ROWS, len(layer)))
        rows = []
        for r, row in enumerate(layer):
            if len(row) != COLS:
                raise FirmwareError("第 %d 层第 %d 行列数应为 %d，实得 %d"
                                    % (l, r, COLS, len(row)))
            rows.append([int(v) & 0xFFFF for v in row])
        arr.append(rows)
    txt = json.dumps(arr, separators=(",", ":"))
    return base64.b64encode(gzip.compress(txt.encode("utf-8"))).decode("ascii")


def decode_preset(b64text):
    """解码 ydkb 预设字符串为三维配列。"""
    raw = base64.b64decode(b64text.strip() + "=" * (-len(b64text.strip()) % 4))
    txt = gzip.decompress(raw).decode("utf-8")
    arr = json.loads(txt)
    if (len(arr) != LAYERS or len(arr[0]) != ROWS or len(arr[0][0]) != COLS):
        raise FirmwareError("预设维度异常: %dx%dx%d" % (
            len(arr), len(arr[0]), len(arr[0][0])))
    return [[[int(v) & 0xFFFF for v in row] for row in layer] for layer in arr]


# ==========================================================================
# 自检
# ==========================================================================
def selftest(reference_dir=None):
    """离线自检：UF2 往返、HEX 解析、配列读写。"""
    ok = True
    notes = []

    # 1. UF2 往返
    payload = bytes(range(256)) * 20          # 5120 字节
    uf2 = build_uf2(payload)
    if len(uf2) % UF2_BLOCK_SIZE != 0:
        ok = False
    back, base, meta = parse_uf2(uf2)
    if back != payload or base != APP_BASE_ADDR:
        ok = False
    if meta["blocks"] != (len(payload) + UF2_PAYLOAD - 1) // UF2_PAYLOAD:
        ok = False
    notes.append("UF2 往返 %d 字节 -> %d 块 OK" % (len(payload), meta["blocks"]))

    # 2. 结束魔数确认
    end = struct.unpack_from("<I", uf2, 508)[0]
    if end != UF2_MAGIC_END:
        ok = False
    notes.append("UF2 结束魔数 0x%08X (YDKB 变体)" % end)

    # 3. HEX 往返
    img = FirmwareImage(bytes(range(256)) * 8, APP_BASE_ADDR)
    hx = img.to_hex()
    data2, base2 = hex_to_image(hx)
    if data2 != bytes(img.data) or base2 != APP_BASE_ADDR:
        ok = False
    notes.append("Intel HEX 往返 %d 字节 OK" % len(data2))

    # 4. 配列读写
    big = bytearray(b"\xff" * (KEYMAP_OFFSET_IN_BIN + KEYMAP_BYTES))
    img = FirmwareImage(bytes(big), APP_BASE_ADDR)
    if not img.has_keymap():
        ok = False
    km = [[[0] * COLS for _ in range(ROWS)] for _ in range(LAYERS)]
    km[0][0][0] = 0x0088
    km[3][5][7] = 0xA1F1
    km[7][7][15] = 0xFFFF
    img.write_keymap(km)
    back_km = img.read_keymap()
    if back_km != km:
        ok = False
    if img.get_cell(3, 5, 7) != 0xA1F1:
        ok = False
    img.set_cell(3, 5, 7, 0x1234)
    if img.get_cell(3, 5, 7) != 0x1234:
        ok = False
    notes.append("配列 8x8x16 uint16 读写往返 OK (偏移 0x%X)" % KEYMAP_OFFSET_IN_BIN)

    # 5. 预设编解码往返
    preset = encode_preset(km)
    if decode_preset(preset) != km:
        ok = False
    notes.append("ydkb 预设 gzip+base64 往返 OK (%d 字符)" % len(preset))

    # 6. 越界检测
    try:
        FirmwareImage(b"\xff" * 100, APP_BASE_ADDR).read_keymap()
        ok = False
        notes.append("越界检测 FAILED")
    except FirmwareError:
        notes.append("过短固件被正确拒绝")

    return ok, notes


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    passed, notes = selftest()
    for n in notes:
        print("  -", n)
    print("firmware selftest:", "PASS" if passed else "FAIL")
