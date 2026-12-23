# -*- coding: utf-8 -*-
"""探查 WinRAR 主窗口类名 / 菜单结构 / 整理密码对话框的控件布局"""
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
u = ctypes.windll.user32

LVM_FIRST = 0x1000
LVM_GETITEMCOUNT = LVM_FIRST + 4


def tops():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(h, l):
        if u.IsWindowVisible(h):
            out.append((int(h), D._win_class(h), D._win_text(h), D._win_proc_name(h)))
        return True

    u.EnumWindows(cb, 0)
    return out


def menu_tree(menu, depth=0, out=None):
    if out is None:
        out = []
    n = u.GetMenuItemCount(menu)
    for i in range(n):
        sub = u.GetSubMenu(menu, i)
        ln = u.GetMenuStringW(sub if sub else menu, i, None, 0, 0x400)
        buf = ctypes.create_unicode_buffer(ln + 2)
        u.GetMenuStringW(sub if sub else menu, i, buf, ln + 2, 0x400)
        tid = u.GetMenuItemID(sub if sub else menu, i)
        out.append(("  " * depth) + "%r id=%s" % (buf.value, tid))
        if sub:
            menu_tree(sub, depth + 1, out)
    return out


def dump_children(hwnd, indent="  "):
    for h, cls, style, text, vis in D._child_windows(hwnd):
        if not vis and cls not in ("SysListView32",):
            continue
        import ctypes.wintypes as wt
        r = wt.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        print("%scls=%-16s vis=%-5s rect=(%d,%d,%d,%d) id=%s text=%r" % (
            indent, cls, vis, r.left, r.top, r.right, r.bottom,
            u.GetDlgCtrlID(h), text[:40]))


def main():
    p = subprocess.Popen([WINRAR])
    time.sleep(3)
    mains = [w for w in tops() if w[3] == "winrar.exe"]
    print("WinRAR 顶层窗口:")
    for h, cls, title, pn in mains:
        print("   hwnd=%d cls=%r title=%r" % (h, cls, title))

    main_hwnd = None
    for h, cls, title, pn in mains:
        if u.GetMenu(h):
            main_hwnd = h
            break
    if not main_hwnd:
        print("没找到带菜单的窗口")
        p.kill()
        return
    print("\n主窗口 class=%r" % D._win_class(main_hwnd))
    print("\n--- 菜单 ---")
    for line in menu_tree(u.GetMenu(main_hwnd)):
        print("  " + line)

    # 找 整理密码 菜单项并触发
    menu = u.GetMenu(main_hwnd)
    target = None
    for i in range(u.GetMenuItemCount(menu)):
        sub = u.GetSubMenu(menu, i)
        for j in range(u.GetMenuItemCount(sub)):
            ln = u.GetMenuStringW(sub, j, None, 0, 0x400)
            buf = ctypes.create_unicode_buffer(ln + 2)
            u.GetMenuStringW(sub, j, buf, ln + 2, 0x400)
            if "整理密码" in buf.value or "Organize passwords" in buf.value:
                target = u.GetMenuItemID(sub, j)
                print("\n找到菜单项: %r  ID=%s" % (buf.value, target))
    if target is None or target in (0, 0xFFFFFFFF):
        print("没找到 整理密码 菜单项")
        p.kill()
        return

    u.PostMessageW(main_hwnd, 0x0111, target, 0)   # WM_COMMAND
    time.sleep(2)

    print("\n--- 触发后的 WinRAR 窗口 ---")
    for h, cls, title, pn in tops():
        if pn == "winrar.exe":
            print("   hwnd=%d cls=%r title=%r" % (h, cls, title))

    dlg = None
    for h, cls, title, pn in tops():
        if pn == "winrar.exe" and ("整理密码" in title or "Organize" in title):
            dlg = h
    if not dlg:
        print("整理密码窗口没弹出来（可能设置了主密码）")
        for h, cls, title, pn in tops():
            if pn == "winrar.exe":
                dump_children(h)
        p.kill()
        return

    print("\n整理密码对话框 hwnd=%d title=%r" % (dlg, D._win_text(dlg)))
    print("子控件:")
    dump_children(dlg)
    lst = None
    for h, cls, style, text, vis in D._child_windows(dlg):
        if "SysListView32" in cls or "ListView" in cls:
            lst = h
    if lst:
        cnt = u.SendMessageW(lst, LVM_GETITEMCOUNT, 0, 0)
        sp = u.SendMessageW(lst, LVM_GETITEMSPACING, 0, 0)
        print("ListView hwnd=%d 行数=%s 行距高=%s" % (lst, cnt, sp >> 16))

    time.sleep(1)
    u.PostMessageW(dlg, 0x0010, 0, 0)
    time.sleep(1)
    try:
        p.kill()
    except Exception:
        pass


if __name__ == "__main__":
    main()
