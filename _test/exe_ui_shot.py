# -*- coding: utf-8 -*-
"""启动打包好的 exe，截一张图确认打包版界面和源码版一致（DPI / 字体 / 布局）"""
import ctypes
import os
import subprocess
import time
from ctypes import wintypes

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
EXE = os.path.join(PROJ, "dist", "文件伪装器.exe")

u = ctypes.windll.user32
g = ctypes.windll.gdi32

# 截图进程自己也必须 DPI 感知，否则拿到的是被系统缩放的虚拟坐标，截出来会被裁掉一圈
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        u.SetProcessDPIAware()
    except Exception:
        pass


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def find_win(keyword):
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(h, l):
        if u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 2)
            u.GetWindowTextW(h, buf, n + 2)
            if keyword in buf.value:
                hits.append((int(h), buf.value))
        return True

    u.EnumWindows(cb, 0)
    return hits


def capture(hwnd, path):
    rect = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = u.GetWindowDC(hwnd)
    mfc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mfc, bmp)
    u.PrintWindow(hwnd, mfc, 2)
    bi = _BMIH()
    bi.biSize = ctypes.sizeof(_BMIH)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mfc)
    u.ReleaseDC(hwnd, hdc)
    Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB").save(path)
    return w, h


p = subprocess.Popen([EXE])
hit = None
for _ in range(40):
    time.sleep(0.5)
    hs = find_win("文件伪装器")
    if hs:
        hit = hs[0]
        break

if not hit:
    print("没找到窗口")
else:
    hwnd, title = hit
    print("窗口标题:", title)
    u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)   # 置顶，防止被别的窗口挡
    time.sleep(1.2)
    try:
        u.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(1.0)
    out = os.path.join(HERE, "exe_ui%s.png" % os.environ.get("SHOT_SUFFIX", ""))
    print("截图:", out, capture(hwnd, out))

for hwnd, _t in find_win("文件伪装器"):
    u.PostMessageW(hwnd, 0x0010, 0, 0)
time.sleep(1.5)
try:
    p.kill()
except Exception:
    pass
