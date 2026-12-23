# -*- coding: utf-8 -*-
"""实验：密码投错一次之后，WinRAR 的密码框还会不会重新弹？

.rar 和 .7z 分开测。全部在同一个进程里跑完（bash 工具的 job object 会把
Popen 起的 GUI 子进程一起收掉）。
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]

import disguise_app as D

RAR = r"C:\Program Files\WinRAR\Rar.exe"
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
SEVEN = r"C:\Program Files\7-Zip\7z.exe"
PWD = os.environ.get("FD_TEST_PWD", "demo-pass-q7z9")


def make(dirpath, kind):
    os.makedirs(dirpath, exist_ok=True)
    src = os.path.join(dirpath, "in.txt")
    open(src, "w", encoding="utf-8").write("hello\n")
    if kind == "rar":
        arc = os.path.join(dirpath, "t.rar")
        subprocess.run([RAR, "a", "-hp" + PWD, "-y", arc, src],
                       capture_output=True, creationflags=0x08000000)
    else:
        arc = os.path.join(dirpath, "t.7z")
        subprocess.run([SEVEN, "a", "-t7z", "-mhe=on", "-p" + PWD, arc, src],
                       capture_output=True, creationflags=0x08000000)
    return arc


def probe(arc, wrong="definitely-wrong"):
    print("\n" + "=" * 60)
    print("探测", os.path.basename(arc))
    p = subprocess.Popen([WINRAR, arc])
    d = {"hwnd": 0}
    for _ in range(60):
        time.sleep(0.2)
        d = D._winrar_pwd_dialog()
        if d["hwnd"]:
            break
    if not d["hwnd"]:
        print("  !! 密码框没弹出来")
        p.terminate()
        return
    print("  密码框 hwnd=%s" % d["hwnd"])
    print("  hint=%r" % (d.get("hint") or "")[:70])
    print("  文件名 =", D._archive_name_in_text(d.get("hint") or ""))

    ok, msg = D.deliver_password_to_winrar(wrong)
    print("  投错密码:", ok, msg)

    t0 = time.time()
    seen = []
    for i in range(40):                 # 采样 6 秒
        time.sleep(0.15)
        dd = D._winrar_pwd_dialog()
        box = D._winrar_msgbox()
        seen.append((round(time.time() - t0, 2),
                     dd["hwnd"], (box or {}).get("text", "")[:40]))
    # 压缩一下，只打印变化点
    last = None
    for t, h, b in seen:
        cur = (h, b)
        if cur != last:
            print("   +%.2fs 密码框=%s 提示框=%r" % (t, h, b))
            last = cur
    print("  6 秒后：密码框=%s 提示框=%r" % (D._winrar_pwd_dialog()["hwnd"],
                                          (D._winrar_msgbox() or {}).get("text", "")[:40]))
    try:
        u = ctypes.windll.user32
        for h in D._top_windows():
            if D._win_proc_name(h) == "winrar.exe":
                u.PostMessageW(h, 0x0010, 0, 0)
    except Exception:
        pass
    time.sleep(0.6)
    if p.poll() is None:
        p.terminate()


tmp = tempfile.mkdtemp(prefix="fd_fmt_")
for kind in ("rar", "7z"):
    probe(make(os.path.join(tmp, kind), kind))
print("\n临时目录", tmp)
