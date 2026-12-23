# -*- coding: utf-8 -*-
"""为什么 7-Zip 校验命中后，WinRAR 的密码框不见了？逐 50ms 采样看时间线。"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]

import disguise_app as D

ARC = (r"C:\Users\Administrator\Videos\1\【SLG动态安卓】我对爵士萝莉的迷恋"
       r"My Jazzy Lolly Crush\迷恋\迷恋.7z")
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"

p = subprocess.Popen([WINRAR, ARC])
d = {"hwnd": 0}
for _ in range(60):
    time.sleep(0.3)
    d = D._winrar_pwd_dialog()
    if d["hwnd"]:
        break
print("初始密码框", d["hwnd"], "hint=", (d.get("hint") or "")[:40])


def line(tag):
    dd = D._winrar_pwd_dialog()
    st = D.find_winrar_state(deep=False)
    print("  %-14s 密码框=%-9s 主窗口标题=%r"
          % (tag, dd["hwnd"], (st.get("main_title") or "")[:24]))


line("基线")
t0 = time.time()
# 只做 7-Zip 校验，不碰 WinRAR
seven = D.find_7z()
kind, pwd, tried = D.crack_archive_password(
    ARC, ["a", "b", os.environ.get("FD_TEST_PWD", "demo-pass-q7z9")], seven)
print("7z 校验结果", kind, D.mask_password(pwd or ""), tried,
      "耗时 %.2fs" % (time.time() - t0))
line("7z后立刻")
for i in range(6):
    time.sleep(0.05)
    line("+%dms" % int((i + 1) * 50))

print("\n尝试投递...")
ok, msg = D.deliver_password_to_winrar(pwd)
print("deliver:", ok, msg)
time.sleep(1.5)
st = D.find_winrar_state(deep=False)
print("投递后：密码框=%s 标题=%r" % (st.get("pwd_hwnd"), st.get("main_title")))

import ctypes
for h in D._top_windows():
    if D._win_proc_name(h) == "winrar.exe":
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
time.sleep(0.5)
if p.poll() is None:
    p.terminate()
