# -*- coding: utf-8 -*-
"""GUI 冒烟：启动 exe，等 4 秒，确认进程活着且窗口存在，然后关闭"""
import subprocess, time, ctypes, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import disguise_app as D

EXE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dist", "文件伪装器.exe")
p = subprocess.Popen([EXE])
time.sleep(5)

u = ctypes.windll.user32
found = None
@ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
def cb(h, l):
    global found
    if u.IsWindowVisible(h):
        t = D._win_text(h)
        if "文件伪装" in t or "File Disguiser" in t:
            found = (int(h), t)
    return True
u.EnumWindows(cb, 0)

if found:
    print("OK 窗口出现：hwnd=%d title=%r" % found)
else:
    print("WARN 没找到标题含'文件伪装'的窗口（可能标题不同）")
    # 兜底：进程是否还活着
    alive = p.poll() is None
    print("进程存活 =", alive)

# 关闭
try:
    u.PostMessageW(found[0], 0x0010, 0, 0)  # WM_CLOSE
except Exception:
    pass
time.sleep(1)
try:
    p.kill()
except Exception:
    pass
print("done")
