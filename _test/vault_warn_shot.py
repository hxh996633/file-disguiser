# -*- coding: utf-8 -*-
"""密码库「解不开」时密码库页的样子 —— 截图 + 版面自检。

造一个「别的电脑加密的」库（FDENC2 + 随机字节），让 App 启动时走真实路径：
解不开 → 改名存档 → 挂警示条。截图输出 _test/vault_warn.png。
"""
import ctypes
import os
import sys
import tempfile
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]

import disguise_app as D

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

TMP = tempfile.mkdtemp(prefix="fd_warn_")
BAD = os.path.join(TMP, "passwords.dat")
with open(BAD, "wb") as f:
    f.write(D.ENC2_MAGIC + os.urandom(300))     # 别的机器上的密文
D.vault_path = lambda: BAD

app = D.DisguiserApp()
app.nb.select(app.tab_vault)
app.update()
time.sleep(0.4)
app.update()

print("vault_err  :", (app.vault_err or "")[:40])
print("存档        :", os.path.basename(app.vault_parked or "") or "(无)")
print("警示条      :", app.frm_vault_warn.winfo_manager() or "(未挂)")
print("内容高/可视 :", app.tab_vault.inner.winfo_reqheight(),
      "/", app.tab_vault.canvas.winfo_height())

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]

hwnd = user32.GetAncestor(app.winfo_id(), 2)
rect = wintypes.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(rect))
w, h = rect.right - rect.left, rect.bottom - rect.top
hdc = user32.GetWindowDC(hwnd)
mfc = gdi32.CreateCompatibleDC(hdc)
bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
gdi32.SelectObject(mfc, bmp)
user32.PrintWindow(hwnd, mfc, 2)
bi = _BMIH()
bi.biSize = ctypes.sizeof(_BMIH)
bi.biWidth, bi.biHeight = w, -h
bi.biPlanes, bi.biBitCount = 1, 32
buf = ctypes.create_string_buffer(w * h * 4)
gdi32.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bi), 0)

from PIL import Image
img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
out = os.path.join(HERE, "vault_warn.png")
img.save(out)
gdi32.DeleteObject(bmp)
gdi32.DeleteDC(mfc)
user32.ReleaseDC(hwnd, hdc)
print("saved", out)
app.destroy()
