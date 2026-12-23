# -*- coding: utf-8 -*-
"""确认「常用密码」页从恢复后的 dist\\passwords.dat 读出了 46 条，并截图。"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
sys.path.insert(0, PROJ)

import disguise_app as D  # noqa: E402
from PIL import Image  # noqa: E402

u = ctypes.windll.user32
g = ctypes.windll.gdi32
u.SetProcessDPIAware()

TARGET = os.path.join(PROJ, "dist", "passwords.dat")
D.vault_path = lambda: TARGET   # 让界面读恢复后的那份


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def capture(hwnd):
    rect = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = u.GetWindowDC(hwnd)
    mfc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mfc, bmp)
    ok = u.PrintWindow(hwnd, mfc, 2)
    bi = _BMIH()
    bi.biSize = ctypes.sizeof(_BMIH)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mfc)
    u.ReleaseDC(hwnd, hdc)
    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
    return img.convert("RGB") if ok else None


app = D.DisguiserApp()
app.geometry("%dx%d+60+40" % (D.S(1120), D.S(800)))
app.update()
app.lift()
app.attributes("-topmost", True)
for _ in range(10):
    app.update()
    time.sleep(0.02)

print("库路径:", D.vault_path())
print("vault 条数:", len(app.vault))
print("vault 错误:", repr(getattr(app, "vault_err", "")))
print("警示条显示:", bool(app.frm_vault_warn.winfo_ismapped())
      if hasattr(app, "frm_vault_warn") else "n/a")

app.nb.select(app.tab_vault)
for _ in range(20):
    app.update()
    time.sleep(0.03)

hwnd = int(app.wm_frame(), 16)
img = capture(hwnd)
out = os.path.join(HERE, "vault_restored.png")
if img is None:
    from PIL import ImageGrab
    x, y = app.winfo_rootx(), app.winfo_rooty()
    img = ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height()))
img.save(out)
print("截图:", out, img.size)

rows = app.vtree.get_children()
print("表格行数:", len(rows))
for r in rows[:8]:
    print("   ", app.vtree.item(r, "values"))

app.destroy()
