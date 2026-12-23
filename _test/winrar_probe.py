# -*- coding: utf-8 -*-
"""探查 WinRAR 密码对话框的内部控件，并逐个尝试写入"""
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

WORK = os.path.join(HERE, "rarwork")
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
PWD = "RarPass-2026-中文"
u = ctypes.windll.user32

WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH = 0x000C, 0x000D, 0x000E


def get_text(hwnd):
    try:
        buf = ctypes.create_unicode_buffer(1024)
        u.SendMessageW(hwnd, WM_GETTEXT, 1024, buf)
        return buf.value
    except Exception as e:
        return "<err %s>" % e


def set_text(hwnd, s):
    buf = ctypes.create_unicode_buffer(s)
    r = u.SendMessageW(hwnd, WM_SETTEXT, 0, ctypes.cast(buf, ctypes.c_void_p))
    return r


def main():
    arc = os.path.join(WORK, "secret.rar")
    p = subprocess.Popen([WINRAR, arc])
    hwnd = None
    for _ in range(60):
        w = D.find_password_dialog()
        if w["hwnd"]:
            hwnd = w["hwnd"]
            break
        time.sleep(0.5)
    if not hwnd:
        print("没找到密码框")
        p.kill()
        return

    print("对话框: hwnd=%d class=%s title=%r" % (hwnd, D._win_class(hwnd), D._win_text(hwnd)))
    print("\n--- 子控件 ---")
    kids = D._child_windows(hwnd)
    for h, cls, style, text, vis in kids:
        print("hwnd=%-10d cls=%-14s style=0x%08X vis=%s text=%r" % (h, cls, style, vis, text))

    print("\n--- 逐个 Edit 尝试写入 ---")
    for h, cls, style, text, vis in kids:
        if cls != "Edit":
            continue
        print("Edit %d (vis=%s, ES_PASSWORD=%s):" % (h, vis, bool(style & D.ES_PASSWORD)))
        print("   当前文本:", repr(get_text(h)))
        r = set_text(h, PWD)
        time.sleep(0.1)
        print("   WM_SETTEXT 返回:", r, " 写入后读回:", repr(get_text(h)))
        print("   GetWindowTextW 读回:",
              repr(ctypes.create_unicode_buffer(256))[0:0] or "")
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        print("   GetWindowText:", repr(buf.value))

    print("\n--- 当前剪贴板（应已被写入密码） ---")
    print(repr(D.get_clipboard_text()))

    time.sleep(1)
    for h, cls, style, text, vis in kids:
        if cls == "Button":
            print("Button %d style=0x%08X text=%r 默认样式=%s" % (
                h, style, text, (style & 0xF) == 1))

    # 关掉
    for h, t, pn in [(0, "", "")]:
        pass
    u.PostMessageW(hwnd, 0x0010, 0, 0)
    time.sleep(1)
    if p.poll() is None:
        p.kill()


if __name__ == "__main__":
    main()
