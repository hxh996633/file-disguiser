# -*- coding: utf-8 -*-
"""探查已打开的 WinRAR 整理密码对话框：控件布局 / ListView 行数"""
import ctypes
import os
import sys
import ctypes.wintypes as wt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

u = ctypes.windll.user32
LVM_GETITEMCOUNT = 0x1004
LVM_GETITEMSPACING = 0x1028


def tops():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(h, l):
        if u.IsWindowVisible(h) and D._win_proc_name(h) == "winrar.exe":
            out.append((int(h), D._win_class(h), D._win_text(h)))
        return True

    u.EnumWindows(cb, 0)
    return out


print("WinRAR 顶层窗口:")
for h, cls, title in tops():
    print("  hwnd=%-9d cls=%-14r title=%r" % (h, cls, title))

dlg = None
for h, cls, title in tops():
    if "整理密码" in title or "Organize passwords" in title:
        dlg = h
if not dlg:
    print("没有打开的整理密码窗口")
    sys.exit(0)

print("\n整理密码对话框 hwnd=%d" % dlg)
for h, cls, style, text, vis in D._child_windows(dlg):
    if not vis:
        continue
    r = wt.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    print("  cls=%-16s id=%-5s rect=(%4d,%4d)-(%4d,%4d) style=0x%08X text=%r" % (
        cls, u.GetDlgCtrlID(h), r.left, r.top, r.right, r.bottom, style, text[:30]))
    if "SysListView32" in cls or "ListView" in cls:
        print("      ^ 行数 =", u.SendMessageW(h, LVM_GETITEMCOUNT, 0, 0),
              " 行距高 =", u.SendMessageW(h, LVM_GETITEMSPACING, 0, 0) >> 16)
