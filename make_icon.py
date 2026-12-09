# -*- coding: utf-8 -*-
"""生成键盘图样应用图标。

产出：
  assets/app_icon.ico    多尺寸（16~256），用于窗口/托盘/EXE 图标
  assets/app_icon.png    256px，用于 Tk iconphoto 与文档
  assets/app_icon_preview.png  各尺寸拼图，人工检查小尺寸可读性

运行：python3.9 make_icon.py
"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")

S = 256
TILE = (31, 36, 48, 255)        # #1f2430 深夜蓝 —— 与软件侧边栏同色
EDGE = (59, 130, 246, 255)      # #3b82f6 强调蓝
BODY = (244, 246, 250, 255)     # #f4f6fa 键盘底板
KEY = (255, 255, 255, 255)
KEY_EDGE = (203, 213, 225, 255)
SHADOW = (15, 18, 26, 255)


def build():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 底板（带一圈投影，增加立体感）
    d.rounded_rectangle([12, 16, 249, 253], radius=46, fill=SHADOW)
    d.rounded_rectangle([6, 6, 243, 243], radius=46, fill=TILE)
    # 强调描边
    d.rounded_rectangle([12, 12, 237, 237], radius=40,
                        outline=EDGE, width=4)

    # 键盘底板
    bx0, by0, bx1, by1 = 34, 80, 215, 181
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=14, fill=BODY,
                        outline=(148, 163, 184, 255), width=2)

    # 按键区域
    kx0, ky0 = bx0 + 11, by0 + 11
    kw_area, kh_area = (bx1 - 11) - kx0, (by1 - 11) - ky0

    rows, cols = 5, 13
    kgap = 4
    kw = (kw_area - (cols - 1) * kgap) / cols
    kh = (kh_area - (rows - 1) * kgap) / rows

    for r in range(rows):
        if r < rows - 1:
            # 上面 4 行：13 键均匀排列
            for c in range(cols):
                x0 = kx0 + c * (kw + kgap)
                y0 = ky0 + r * (kh + kgap)
                d.rounded_rectangle(
                    [x0, y0, x0 + kw, y0 + kh], radius=3,
                    fill=KEY, outline=KEY_EDGE, width=1)
        else:
            # 最底行：5 个宽键，中间为强调蓝键（空格意象）
            n = 5
            wk = (kw_area - (n - 1) * kgap) / n
            for c in range(n):
                x0 = kx0 + c * (wk + kgap)
                y0 = ky0 + r * (kh + kgap)
                fill = EDGE if c == n // 2 else KEY
                outline = EDGE if c == n // 2 else KEY_EDGE
                d.rounded_rectangle(
                    [x0, y0, x0 + wk, y0 + kh], radius=3,
                    fill=fill, outline=outline, width=1)

    return img


def preview(img):
    """各尺寸拼图，检查小尺寸下的可读性。"""
    sizes = [256, 128, 64, 48, 32, 24, 16]
    pad = 24
    cell_w = 256 + pad * 2
    sheet = Image.new("RGBA", (cell_w, sum(sizes) + pad * (len(sizes) + 1)),
                      (230, 233, 239, 255))
    y = pad
    for s in sizes:
        thumb = img.resize((s, s), Image.LANCZOS)
        sheet.paste(thumb, (pad, y), thumb)
        y += s + pad
    return sheet


def main():
    os.makedirs(ASSETS, exist_ok=True)
    img = build()

    png_path = os.path.join(ASSETS, "app_icon.png")
    img.save(png_path)

    ico_path = os.path.join(ASSETS, "app_icon.ico")
    img.save(ico_path, format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                    (64, 64), (128, 128), (256, 256)])

    prev_path = os.path.join(ASSETS, "app_icon_preview.png")
    preview(img).save(prev_path)

    print("written:")
    for p in (ico_path, png_path, prev_path):
        print("  -", p, "(%d bytes)" % os.path.getsize(p))


if __name__ == "__main__":
    main()
