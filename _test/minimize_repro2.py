# -*- coding: utf-8 -*-
"""更贴近真实操作：真的按 Win+D（显示桌面），再模拟点任务栏把主窗口还原。

和 minimize_repro.py 的区别：
  · Win+D 是真敲键盘（keybd_event），走 Windows 自己的 minimize 流程；
  · 「点任务栏」用 WM_SYSCOMMAND / SC_RESTORE，这正是 shell 点任务栏时发的消息。
"""
import ctypes
import os
import sys
import tempfile
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]

import disguise_app as D

u = ctypes.windll.user32
SW_MINIMIZE, SW_RESTORE = 6, 9
WM_SYSCOMMAND, SC_RESTORE, SC_MINIMIZE = 0x0112, 0xF120, 0xF020
VK_LWIN, VK_D, KEYEVENTF_KEYUP = 0x5B, 0x44, 0x0002

TMP = tempfile.mkdtemp(prefix="fd_min2_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
D.vault_save([{"name": "a", "pwd": "p1", "note": "", "used": 0}])

app = D.DisguiserApp()
app.update()
app.vault = D.vault_load()
h = D._WinRARHelper(app, app.vault)
app.update()
app.lift()
app.focus_force()
app.update()

root_hwnd = u.GetAncestor(app.winfo_id(), 2)
help_hwnd = u.GetAncestor(h.winfo_id(), 2)


def pump(sec=0.5):
    end = time.time() + sec
    while time.time() < end:
        app.update()
        time.sleep(0.01)


def snap(tag):
    print("[%s] state root=%s helper=%s | iconic %s/%s | viewable %s/%s | grab=%s"
          % (tag, app.wm_state(), h.wm_state(),
             u.IsIconic(root_hwnd), u.IsIconic(help_hwnd),
             app.winfo_viewable(), h.winfo_viewable(), app.grab_current()))


print("root=%s helper=%s" % (root_hwnd, help_hwnd))
snap("初始")

print("\n-- 真敲 Win+D --")
u.keybd_event(VK_LWIN, 0, 0, 0)
u.keybd_event(VK_D, 0, 0, 0)
u.keybd_event(VK_D, 0, KEYEVENTF_KEYUP, 0)
u.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
pump(1.2)
snap("按完 Win+D")

print("\n-- 模拟点任务栏：给主窗口发 SC_RESTORE --")
u.SendMessageW(root_hwnd, WM_SYSCOMMAND, SC_RESTORE, 0)
pump(1.2)
snap("还原主窗口后")

class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                ("r", ctypes.c_long), ("b", ctypes.c_long)]

rc = RECT()
u.GetWindowRect(root_hwnd, ctypes.byref(rc))
cx, cy = (rc.l + rc.r) // 2, (rc.t + rc.b) // 2
hit = u.WindowFromPoint(wintypes.POINT(cx, cy))
hit_root = u.GetAncestor(hit, 2)
print("主窗口中心 (%d,%d) 命中 %s，它属于 root=%s" % (cx, cy, hit, hit_root == root_hwnd))

bad = u.IsIconic(root_hwnd) or hit_root != root_hwnd
print("\n结论:", "★ 复现成功：主窗口弹不回来 / 被挡住" if bad else "没复现，能正常回来")

# 再试一次 helper 自己还弹得回来吗
print("\n-- 点助手的任务栏按钮 --")
u.SendMessageW(help_hwnd, WM_SYSCOMMAND, SC_RESTORE, 0)
pump(0.8)
snap("还原助手后")

try:
    h.close()
except Exception:
    pass
try:
    app.destroy()
except Exception:
    pass
