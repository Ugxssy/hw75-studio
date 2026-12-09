# -*- coding: utf-8 -*-
"""极简 protobuf 编解码（proto2 子集，nanopb 兼容）。

只实现 usb_comm.proto 需要的 wire type：
  0 varint   — bool / enum / uint32 / int32
  2 length   — string / bytes / 子消息 / repeated
  5 fixed32  — float
消息以 nanopb 的 delimited 形式传输：varint(消息字节数) + 消息体。
"""
import struct

# wire types
WT_VARINT = 0
WT_I64 = 1
WT_LEN = 2
WT_I32 = 5


# ---------- 基础 ----------
def encode_varint(v):
    v &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def decode_varint(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("varint 截断")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint 过长")


# ---------- 编码 ----------
def _key(field, wt):
    return encode_varint((field << 3) | wt)


def f_varint(field, value):
    """bool / enum / uint32 / int32 字段。"""
    if not value:
        return b""  # proto2 默认值不编码（nanopb 同样省略 0/False）
    return _key(field, WT_VARINT) + encode_varint(value)


def f_varint_required(field, value):
    """required 字段即使为 0 也要编码。"""
    return _key(field, WT_VARINT) + encode_varint(value)


def f_float(field, value):
    if value == 0:
        return b""
    return _key(field, WT_I32) + struct.pack("<f", value)


def f_bytes(field, data):
    if not data:
        return b""
    return _key(field, WT_LEN) + encode_varint(len(data)) + data


def f_string(field, s):
    return f_bytes(field, s.encode("utf-8"))


def f_msg(field, body):
    """嵌套子消息（body 已编码）。"""
    if not body:
        return b""
    return _key(field, WT_LEN) + encode_varint(len(body)) + body


def delimited(msg):
    """nanopb pb_encode_delimited：varint(len) + msg。"""
    return encode_varint(len(msg)) + msg


# ---------- 解码 ----------
def decode_fields(buf):
    """→ {field_no: [value, ...]}；varint→int，len→bytes，I32→float，I64→bytes。"""
    fields = {}
    pos = 0
    n = len(buf)
    while pos < n:
        key, pos = decode_varint(buf, pos)
        field = key >> 3
        wt = key & 7
        if wt == WT_VARINT:
            v, pos = decode_varint(buf, pos)
        elif wt == WT_LEN:
            ln, pos = decode_varint(buf, pos)
            if pos + ln > n:
                raise ValueError("length-delimited 截断")
            v = buf[pos:pos + ln]
            pos += ln
        elif wt == WT_I32:
            v = struct.unpack("<f", buf[pos:pos + 4])[0]
            pos += 4
        elif wt == WT_I64:
            v = buf[pos:pos + 8]
            pos += 8
        else:
            raise ValueError("未知 wire type %d" % wt)
        fields.setdefault(field, []).append(v)
    return fields


def undelimited(buf, pos=0):
    """读取 nanopb delimited 前缀 → (消息体 bytes, 新 pos)。"""
    size, pos = decode_varint(buf, pos)
    if pos + size > len(buf):
        raise ValueError("delimited 消息不完整: need %d have %d"
                         % (size, len(buf) - pos))
    return buf[pos:pos + size], pos + size


# ---------- 字段取值 helper ----------
def get_varint(fields, field, default=0):
    v = fields.get(field)
    return v[-1] if v else default


def get_bool(fields, field, default=False):
    v = fields.get(field)
    return bool(v[-1]) if v else default


def get_bytes(fields, field, default=b""):
    v = fields.get(field)
    return v[-1] if v else default


def get_str(fields, field, default=""):
    v = fields.get(field)
    if not v:
        return default
    return v[-1].decode("utf-8", "replace") if isinstance(v[-1], bytes) \
        else str(v[-1])


def get_float(fields, field, default=0.0):
    v = fields.get(field)
    return float(v[-1]) if v else default


def get_msg(fields, field):
    """子消息 → decode_fields 结果；无则空 dict。"""
    v = get_bytes(fields, field, b"")
    return decode_fields(v) if v else {}


def get_repeated_msg(fields, field):
    """repeated 子消息 → [decode_fields(...), ...]。"""
    return [decode_fields(x) for x in fields.get(field, [])]
