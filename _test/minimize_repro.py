# -*- coding: utf-8 -*-
"""复现：WinRAR 助手开着时按 Win+D（全部最小化），再点任务栏，主窗口弹不回来。

模拟方式：直接给两个顶层窗口发 SW_MINIMIZE（Win+D 对每个顶层窗口就是这个效果），
然后再 SW_RESTORE 主窗口，看它到底有没有真的显示出来。
"""
import ctypes
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]

import disguise_app as D

u = ctypes.windll.user32
SW_MINIMIZE, SW_RESTORE = 6, 9

TMP = tempfile.mkdtemp(prefix="fd_min_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
D.vault_save([{"name": "a", "pwd": "p1", "note": "", "used": 0}])

app = D.DisguiserApp()
app.update()
app.vault = D.vault_load()
h = D._WinRARHelper(app, app.vault)
app.update()

root_hwnd = int(app.wm_frame(), 16) if str(app.wm_frame()).startswith("0x") else app.winfo_id()
root_hwnd = u.GetAncestor(app.winfo_id(), 2)      # GA_ROOT
help_hwnd = u.GetAncestor(h.winfo_id(), 2)
print("root hwnd=%s helper hwnd=%s" % (root_hwnd, help_hwnd))
print("grab_current =", app.grab_current())
print("初始 state: root=%s helper=%s" % (app.wm_state(), h.wm_state()))


def pump(sec=0.4):
    end = time.time() + sec
    while time.time() < end:
        app.update()
        time.sleep(0.01)


print("\n-- 模拟 Win+D：两个窗口都最小化 --")
u.ShowWindow(root_hwnd, SW_MINIMIZE)
u.ShowWindow(help_hwnd, SW_MINIMIZE)
pump(0.6)
print("state: root=%s helper=%s" % (app.wm_state(), h.wm_state()))
print("viewable: root=%s helper=%s" % (app.winfo_viewable(), h.winfo_viewable()))
print("IsIconic: root=%s helper=%s" % (u.IsIconic(root_hwnd), u.IsIconic(help_hwnd)))
print("grab_current =", app.grab_current())

print("\n-- 模拟点任务栏（恢复主窗口）--")
u.ShowWindow(root_hwnd, SW_RESTORE)
pump(0.8)
print("state: root=%s helper=%s" % (app.wm_state(), h.wm_state()))
print("IsIconic: root=%s helper=%s" % (u.IsIconic(root_hwnd), u.IsIconic(help_hwnd)))
print("viewable: root=%s helper=%s" % (app.winfo_viewable(), h.winfo_viewable()))
print("grab_current =", app.grab_current())

# 用户能不能点到主窗口？用 WindowFromPoint 试探主窗口中心
r = u.GetWindowRect
class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                ("r", ctypes.c_long), ("b", ctypes.c_long)]
rc = RECT()
r(root_hwnd, ctypes.byref(rc))
cx, cy = (rc.l + rc.r) // 2, (rc.t + rc.b) // 2
hit = u.WindowFromPoint(ctypes.wintypes.POINT(cx, cy))
print("主窗口中心 (%d,%d) 命中的窗口 = %s（root=%s helper=%s）"
      % (cx, cy, hit, root_hwnd, help_hwnd))

ok = (not u.IsIconic(root_hwnd)) and (hit == root_hwnd or u.GetAncestor(hit, 2) == root_hwnd)
print("\n结论:", "能正常弹回来" if ok else "★ 弹不回来（复现成功）")

try:
    h.close()
except Exception:
    pass
try:
    app.destroy()
except Exception:
    pass
