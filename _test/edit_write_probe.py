# -*- coding: utf-8 -*-
"""精确探测：.7z 密码框那个 ComboBox 内嵌 Edit，怎么才能把字写进去。

对比三种写法：Edit.WM_SETTEXT / Edit.SetWindowTextW / ComboBox.WM_SETTEXT，
每种都看返回值 + 点开「显示密码」后的真实内容。
"""
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]

import disguise_app as D

ARC = (r"C:\Users\Administrator\Videos\1\【SLG动态安卓】我对爵士萝莉的迷恋"
       r"My Jazzy Lolly Crush\迷恋\迷恋.7z")
u = ctypes.windll.user32
send = D._send_msg()


def fresh():
    p = subprocess.Popen([r"C:\Program Files\WinRAR\WinRAR.exe", ARC])
    d = {"hwnd": 0}
    for _ in range(60):
        time.sleep(0.3)
        d = D._winrar_pwd_dialog()
        if d["hwnd"]:
            return p, d
    p.terminate()
    return None, {"hwnd": 0}


def real_content(d):
    """点开「显示密码」读明文，读完点回去"""
    dlg, btn = D._reveal_button(d["edit"])
    if not btn:
        return None
    if send(btn, D.BM_GETCHECK, 0, None):
        return "(本来就明文)"
    D._post_msg()(btn, D.BM_CLICK, 0, None)
    time.sleep(0.25)
    got = [D._edit_text(h) for h in D._dialog_edits(dlg)]
    D._post_msg()(btn, D.BM_CLICK, 0, None)
    time.sleep(0.1)
    return got


def trial(name, fn):
    p, d = fresh()
    if not d["hwnd"]:
        print("%-22s 密码框没弹出来" % name)
        return
    n = fn(d)
    time.sleep(0.25)
    print("%-22s 返回=%-3s 回读=%r 明文=%r"
          % (name, n, D._edit_text(d["edit"]), real_content(d)))
    for h in D._top_windows():
        if D._win_proc_name(h) == "winrar.exe":
            u.PostMessageW(h, 0x0010, 0, 0)
    time.sleep(0.5)
    if p.poll() is None:
        p.terminate()


PWD = os.environ.get("FD_TEST_PWD", "demo-pass-q7z9")


def t_edit_wm(d):
    buf = ctypes.create_unicode_buffer(PWD)
    return send(d["edit"], D.WM_SETTEXT, 0, ctypes.cast(buf, ctypes.c_void_p))


def t_edit_set(d):
    return u.SetWindowTextW(d["edit"], PWD)


def t_combo_wm(d):
    buf = ctypes.create_unicode_buffer(PWD)
    combo = u.GetParent(d["edit"])
    return send(combo, D.WM_SETTEXT, 0, ctypes.cast(buf, ctypes.c_void_p))


def t_combo_cb_settext(d):
    combo = u.GetParent(d["edit"])
    # CB_SETCURSEL / CB_SETEDITSEL 之类不行，试 CB_SETITEMDATA? 用文本消息：
    return send(combo, 0x0142, 0, ctypes.cast(
        ctypes.create_unicode_buffer(PWD), ctypes.c_void_p))     # CB_SETLBTEXT? 占位


trial("Edit WM_SETTEXT", t_edit_wm)
trial("Edit SetWindowTextW", t_edit_set)
trial("ComboBox WM_SETTEXT", t_combo_wm)
