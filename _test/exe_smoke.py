# -*- coding: utf-8 -*-
"""打包后的 exe 冒烟测试：启动 -> 等到窗口出现 -> 截图 -> 关闭"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time

from PIL import ImageGrab

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(os.path.dirname(HERE), "dist", "文件伪装器.exe")

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()

found = []


def enum_proc(hwnd, lparam):
    if not user32.IsWindowVisible(hwnd):
        return True
    n = user32.GetWindowTextLengthW(hwnd)
    if n == 0:
        return True
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    if "伪装" in buf.value:
        found.append((hwnd, buf.value))
    return True


CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

print("启动:", EXE)
p = subprocess.Popen([EXE])
t0 = time.time()
hwnd = None
while time.time() - t0 < 40:
    found.clear()
    user32.EnumWindows(CB(enum_proc), 0)
    if found:
        hwnd, title = found[0]
        print("窗口出现（%.1fs）：%r" % (time.time() - t0, title))
        break
    time.sleep(0.5)

if not hwnd:
    print("失败：40 秒内没有等到窗口")
    p.kill()
    sys.exit(1)

time.sleep(3)
r = wt.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(r))
print("窗口尺寸:", r.right - r.left, "x", r.bottom - r.top)
im = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom))
out = os.path.join(HERE, "exe_window.png")
im.save(out)
print("截图已保存:", out)

user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
time.sleep(2)
if p.poll() is None:
    p.kill()
    print("已强制结束")
else:
    print("已正常退出，exit code =", p.returncode)
print("EXE 冒烟测试通过")
