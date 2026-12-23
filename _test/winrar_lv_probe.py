# -*- coding: utf-8 -*-
"""诊断：跨进程读整理密码列表的单元格文本，并与密码信息对话框对比，弄清字段对应关系"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

u = ctypes.windll.user32
k = ctypes.windll.kernel32
LVM_GETITEMCOUNT, LVM_GETNEXTITEM, LVM_SETITEMSTATE = 0x1004, 0x100C, 0x102B
LVM_GETITEMTEXTW = 0x1073
LVIF_TEXT = 0x0001


def lv_get_text(hwnd, item, sub):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    hproc = k.OpenProcess(0x0008 | 0x0010 | 0x0020, False, pid.value)
    if not hproc:
        return "<no proc>"
    remote = None
    try:
        it = D.LVITEM(mask=LVIF_TEXT, iItem=item, iSubItem=sub,
                      pszText=None, cchTextMax=256)
        size = ctypes.sizeof(D.LVITEM) + 1024
        remote = k.VirtualAllocEx(hproc, None, size, 0x3000, 0x04)
        if not remote:
            return "<no alloc>"
        it.pszText = remote + ctypes.sizeof(D.LVITEM)
        buf = ctypes.create_string_buffer(bytes(it), size)
        w = ctypes.c_size_t(0)
        if not k.WriteProcessMemory(hproc, remote, buf, size, ctypes.byref(w)):
            return "<no write>"
        raw = ctypes.WinDLL("user32")
        raw.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
        n = raw.SendMessageW(hwnd, LVM_GETITEMTEXTW, item, remote)
        out = ctypes.create_string_buffer(1024)
        r = ctypes.c_size_t(0)
        k.ReadProcessMemory(hproc, remote + ctypes.sizeof(D.LVITEM), out, 1024,
                            ctypes.byref(r))
        return ctypes.wstring_at(ctypes.addressof(out))
    finally:
        if remote:
            k.VirtualFreeEx(hproc, remote, 0, 0x8000)
        k.CloseHandle(hproc)


def find_org():
    for h, cls, title in D._winrar_tops():
        if "整理密码" in title:
            return h
    return None


org = find_org()
if not org:
    print("整理密码窗口没开")
    sys.exit(0)
lst = None
for h, c, style, text, vis in D._child_windows(org):
    if vis and "SysListView32" in c:
        lst = h
cnt = u.SendMessageW(lst, LVM_GETITEMCOUNT, 0, 0)
print("行数:", cnt)
print("前 5 行的列文本（第一列 = 标签/密码，第二列 = 掩码）:")
for i in range(min(5, cnt)):
    c0 = lv_get_text(lst, i, 0)
    c1 = lv_get_text(lst, i, 1)
    print("  行%d: 列0 长度=%d %r   列1 长度=%d %r" % (
        i, len(c0), c0[:20], len(c1), c1[:20]))

# 打开第 0 行的编辑对话框，看看三个 Edit 各自读出什么
print("\n--- 打开行 0 的密码信息对话框 ---")
ok = D._lv_select_row(lst, 0)
print("选中行 0:", ok, " 焦点行:", u.SendMessageW(lst, LVM_GETNEXTITEM, 1, 0))
known = set(h for h, c, t in D._winrar_tops())
u.PostMessageW(org, 0x0111, 104, 0)
info = None
for _ in range(20):
    for h, cls, title in D._winrar_tops():
        if h not in known and cls == "#32770" and "密码信息" in title:
            info = h
    if info:
        break
    time.sleep(0.3)
print("对话框:", D._win_text(info) if info else None)
if info:
    import ctypes.wintypes as wt
    for h, c, style, text, vis in D._child_windows(info):
        r = wt.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        t = ""
        if c in ("Edit", "Static", "Button"):
            buf = ctypes.create_unicode_buffer(256)
            u.SendMessageW(h, 0x000D, 256, buf)
            t = buf.value
        print("  cls=%-10s id=%-5s vis=%-5s y=%4d len=%d text=%r" % (
            c, u.GetDlgCtrlID(h), vis, r.top, len(t), t[:24]))
    u.PostMessageW(info, 0x0111, 2, 0)
