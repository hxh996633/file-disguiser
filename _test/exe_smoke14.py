# -*- coding: utf-8 -*-
"""v1.4 exe 冒烟：启动 -> 找窗口 -> 截图上半个窗口（看得到标签页） -> 关闭"""
import ctypes, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import disguise_app as D

EXE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dist", "文件伪装器.exe")
p = subprocess.Popen([EXE])
time.sleep(6)
u = ctypes.windll.user32
found = []
@ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
def cb(h, l):
    if u.IsWindowVisible(h):
        t = D._win_text(h)
        if "文件伪装" in t:
            found.append((int(h), t))
    return True
u.EnumWindows(cb, 0)
print("窗口:", found)

if found:
    import ctypes.wintypes as wt
    from PIL import ImageGrab
    h = found[0][0]
    r = wt.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    u.SetForegroundWindow(h)
    time.sleep(0.8)
    img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.top + 120))
    img.save(os.path.join(os.path.dirname(os.path.abspath(__file__)), "exe_tabs_v14.png"))
    print("标签页截图已存，窗口尺寸 =", r.right - r.left, "x", r.bottom - r.top)
    u.PostMessageW(h, 0x0010, 0, 0)
    time.sleep(1)
try:
    p.kill()
except Exception:
    pass
print("ok")
