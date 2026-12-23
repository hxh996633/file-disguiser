# -*- coding: utf-8 -*-
"""验证：键盘消息移动 ListView 选中行 + 读取每条的密码信息对话框。
只打印名称与长度，不打印密码本身。"""
import ctypes
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

u = ctypes.windll.user32
WM_KEYDOWN, WM_KEYUP, WM_COMMAND = 0x0100, 0x0101, 0x0111
LVM_GETITEMCOUNT, LVM_GETNEXTITEM = 0x1004, 0x100C
LVNI_FOCUSED, LVNI_SELECTED = 1, 8
VK_HOME, VK_DOWN = 0x24, 0x28
ID_EDIT, ID_CANCEL, ID_OK = 104, 2, 1


def get_text(hwnd):
    buf = ctypes.create_unicode_buffer(1024)
    u.SendMessageW(hwnd, 0x000D, 1024, buf)   # WM_GETTEXT
    return buf.value


def winrar_tops():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(h, l):
        if u.IsWindowVisible(h) and D._win_proc_name(h) == "winrar.exe":
            out.append(int(h))
        return True

    u.EnumWindows(cb, 0)
    return out


def find_org():
    for h in winrar_tops():
        if "整理密码" in D._win_text(h) or "Organize passwords" in D._win_text(h):
            return h
    return None


def find_info_dialog(exclude):
    """找新弹出的 密码信息 对话框"""
    for h in winrar_tops():
        if h == exclude:
            continue
        t = D._win_text(h)
        if "密码" in t or "assword" in t:
            yield h, t


def child_by_id(dlg, cid, cls=None):
    for h, c, style, text, vis in D._child_windows(dlg):
        if vis and u.GetDlgCtrlID(h) == cid and (cls is None or cls == c):
            return h
    return None


def listctrl(dlg):
    for h, c, style, text, vis in D._child_windows(dlg):
        if vis and "SysListView32" in c:
            return h
    return None


def edits_by_y(dlg):
    import ctypes.wintypes as wt
    rows = []
    for h, c, style, text, vis in D._child_windows(dlg):
        if vis and c == "Edit":
            r = wt.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            rows.append((r.top, r.left, h))
    rows.sort()
    return [h for _, _, h in rows]


def statics(dlg):
    import ctypes.wintypes as wt
    rows = []
    for h, c, style, text, vis in D._child_windows(dlg):
        if vis and c == "Static" and text:
            r = wt.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            rows.append((r.top, r.left, text))
    rows.sort()
    return rows


def main():
    dlg = find_org()
    if not dlg:
        print("没有打开的整理密码窗口")
        return
    lst = listctrl(dlg)
    cnt = u.SendMessageW(lst, LVM_GETITEMCOUNT, 0, 0)
    print("ListView 行数:", cnt)

    # 键盘消息移动选中行
    for vk, want in [(VK_HOME, 0), (VK_DOWN, 1), (VK_DOWN, 2)]:
        u.PostMessageW(lst, WM_KEYDOWN, vk, 0)
        u.PostMessageW(lst, WM_KEYUP, vk, 0)
        time.sleep(0.15)
        got_f = u.SendMessageW(lst, LVM_GETNEXTITEM, LVNI_FOCUSED, 0)
        got_s = u.SendMessageW(lst, LVM_GETNEXTITEM, LVNI_SELECTED, 0)
        print("  发送 vk=0x%02X -> 焦点行=%s 选中行=%s (期望 %s)" % (vk, got_f, got_s, want))

    # 逐行读取
    u.PostMessageW(lst, WM_KEYDOWN, VK_HOME, 0)
    u.PostMessageW(lst, WM_KEYUP, VK_HOME, 0)
    time.sleep(0.2)
    for i in range(min(3, cnt)):
        u.PostMessageW(dlg, WM_COMMAND, ID_EDIT, 0)
        time.sleep(0.6)
        info = None
        for _ in range(10):
            for h, t in find_info_dialog(dlg):
                cls = D._win_class(h)
                if cls == "#32770":
                    info = (h, t)
            if info:
                break
            time.sleep(0.3)
        if not info:
            print("第 %d 行：没有等到密码信息对话框" % i)
            break
        h, t = info
        print("\n第 %d 行 -> 对话框 %r" % (i, t))
        print("  静态文字:", [s[2] for s in statics(h)][:8])
        es = edits_by_y(h)
        print("  可见 Edit 数:", len(es))
        for k, e in enumerate(es):
            v = get_text(e)
            print("    Edit[%d] id=%s 长度=%d %s" % (
                k, u.GetDlgCtrlID(e), len(v),
                repr(v) if k != 0 and len(v) < 30 else "<内容略>"))
        u.PostMessageW(h, WM_COMMAND, ID_CANCEL, 0)
        time.sleep(0.5)
        u.PostMessageW(lst, WM_KEYDOWN, VK_DOWN, 0)
        u.PostMessageW(lst, WM_KEYUP, VK_DOWN, 0)
        time.sleep(0.2)

    print("\n对话框仍在:", bool(find_org()))


if __name__ == "__main__":
    main()
