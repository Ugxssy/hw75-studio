# -*- coding: utf-8 -*-
"""墨水屏测试图案位语义回归。

位约定（与 pack_monochrome / 设备端一致，由真机图片推送验证）：
    bit=1 (0xFF) = 白，bit=0 (0x00) = 黑。

历史 bug：solid_bits / split_bits_black_right 按「0xFF=黑」生成，
导致真机上 全白↔全黑、左白右黑↔左黑右白 全部颠倒。

本测试把图案函数与图片推送路径（PIL → pack_monochrome，真机验证过）
做字节级一致性锚定：
  1. solid_bits(True=黑) == PIL 全黑图 pack；solid_bits(False=白) == PIL 全白图 pack
  2. split_bits_black_right 左半 0xFF（白）右半 0x00（黑）
  3. checker_bits == PIL 画同样棋盘后 pack（两路径语义一致）
  4. unpack_monochrome 还原的图像左右/黑白方向正确
"""
import sys

sys.path.insert(0, ".")

from core.console import setup_console

setup_console()

from PIL import Image, ImageDraw

from core import eink as E

errors = []


def check(cond, msg):
    if cond:
        print("[OK]", msg)
    else:
        errors.append(msg)
        print("[FAIL]", msg)


def main():
    n = E.SCREEN_W * E.SCREEN_H // 8

    # 1. solid_bits 与 PIL 全黑/全白 pack 一致
    black_ref = Image.new("L", (E.SCREEN_W, E.SCREEN_H), 0)
    white_ref = Image.new("L", (E.SCREEN_W, E.SCREEN_H), 255)
    black_bytes = E.pack_monochrome(black_ref, dither=False)[0]
    white_bytes = E.pack_monochrome(white_ref, dither=False)[0]

    check(E.solid_bits(True) == black_bytes == b"\x00" * n,
          "solid_bits(True=黑) 全 0x00 且 == PIL 全黑 pack")
    check(E.solid_bits(False) == white_bytes == b"\xff" * n,
          "solid_bits(False=白) 全 0xFF 且 == PIL 全白 pack")

    # 2. split：左白(0xFF) 右黑(0x00)
    s = E.split_bits_black_right()
    check(len(s) == n, "split 长度 %d == %d" % (len(s), n))
    row_ok = all(s[y * 16:y * 16 + 8] == b"\xff" * 8 and
                 s[y * 16 + 8:y * 16 + 16] == b"\x00" * 8
                 for y in range(E.SCREEN_H))
    check(row_ok, "split 每行左 8 字节 0xFF（白）、右 8 字节 0x00（黑）")

    # 3. checker 与 PIL 同图案 pack 字节级一致
    cell = 8
    img = Image.new("L", (E.SCREEN_W, E.SCREEN_H), 0)
    d = ImageDraw.Draw(img)
    for y in range(0, E.SCREEN_H, cell):
        for x in range(0, E.SCREEN_W, cell):
            if ((x // cell) + (y // cell)) % 2 == 0:
                d.rectangle([x, y, x + cell - 1, y + cell - 1], fill=255)
    checker_ref = E.pack_monochrome(img, dither=False)[0]
    check(E.checker_bits(cell) == checker_ref,
          "checker_bits == PIL 同图案 pack（两路径语义一致）")

    # 4. unpack 还原方向正确：split 左列应为白(255)、右列为黑(0)
    im = E.unpack_monochrome(s, E.SCREEN_W, E.SCREEN_H)
    left_px = im.getpixel((0, 10))
    right_px = im.getpixel((E.SCREEN_W - 1, 10))
    check(left_px == 255 and right_px == 0,
          "unpack 还原：左像素=%d（白）、右像素=%d（黑）" % (left_px, right_px))

    # 5. solid unpack：全白图解出全 255
    im_w = E.unpack_monochrome(E.solid_bits(False), E.SCREEN_W, E.SCREEN_H)
    check(im_w.getpixel((64, 148)) == 255, "全白 solid unpack 中心像素=255")

    if errors:
        print("\n===== FAILURES =====")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print("\nEINK BITS TEST: PASS")


if __name__ == "__main__":
    main()
