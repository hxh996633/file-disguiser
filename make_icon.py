# -*- coding: utf-8 -*-
"""生成程序图标 app.ico（需要 Pillow）"""
import os
from PIL import Image, ImageDraw

SZ = 512
im = Image.new("RGBA", (SZ, SZ), (0, 0, 0, 0))
d = ImageDraw.Draw(im)

# 圆角底板 + 竖向渐变
bg = Image.new("RGBA", (SZ, SZ), (0, 0, 0, 0))
bd = ImageDraw.Draw(bg)
top = (72, 140, 255)
bot = (38, 74, 190)
for y in range(SZ):
    t = y / float(SZ - 1)
    c = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,)
    bd.line([(0, y), (SZ, y)], fill=c)
mask = Image.new("L", (SZ, SZ), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, SZ - 1, SZ - 1], radius=int(SZ * 0.22),
                                       fill=255)
im.paste(bg, (0, 0), mask)
d = ImageDraw.Draw(im)

# 播放三角（"伪装成视频"）
cx, cy, r = SZ * 0.51, SZ * 0.47, SZ * 0.235
d.polygon([(cx - r * 0.72, cy - r), (cx - r * 0.72, cy + r), (cx + r * 0.95, cy)],
          fill=(255, 255, 255, 255))

# 右下角的小压缩包（"里面藏着东西"）
bx, by, bw, bh = SZ * 0.60, SZ * 0.60, SZ * 0.29, SZ * 0.24
d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=int(SZ * 0.045),
                    fill=(255, 255, 255, 255), outline=(28, 54, 130, 255),
                    width=max(2, int(SZ * 0.012)))
# 拉链/封条
d.line([(bx + bw * 0.24, by), (bx + bw * 0.24, by + bh)], fill=(40, 84, 190, 255),
       width=max(2, int(SZ * 0.022)))
for i in range(4):
    yy = by + bh * (0.14 + i * 0.22)
    d.line([(bx + bw * 0.24 - SZ * 0.035, yy), (bx + bw * 0.24 + SZ * 0.035, yy)],
           fill=(40, 84, 190, 255), width=max(2, int(SZ * 0.018)))

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")
im.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                    (128, 128), (256, 256)])
im.resize((256, 256), Image.LANCZOS).save(
    os.path.join(os.path.dirname(out), "_test", "icon_preview.png"))
print("已生成", out)
