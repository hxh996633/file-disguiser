# -*- coding: utf-8 -*-
"""WinRAR 助手窗口截图：造几条密码，把助手窗口建出来，截一张"""
import ctypes
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]
import disguise_app as D  # noqa: E402
from PIL import ImageGrab  # noqa: E402

ctypes.windll.shcore.SetProcessDpiAwareness(2)

TMP = tempfile.mkdtemp(prefix="fd_shot_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
D.vault_save([
    {"name": "常用", "pwd": "Abc12345", "note": "", "used": 3},
    {"name": "网盘", "pwd": "Pan@2026", "note": "百度", "used": 1},
    {"name": "老压缩包", "pwd": "Old-Rar-99", "note": "", "used": 0},
])

app = D.DisguiserApp()
app.update()
app.vault = D.vault_load()
app.vault_refresh()
app.update()

h = D._WinRARHelper(app, app.vault)
for _ in range(20):
    app.update()
    time.sleep(0.05)
h.lift()
h.attributes("-topmost", True)
h.update()
time.sleep(0.3)

x, y = h.winfo_rootx(), h.winfo_rooty()
w, hh = h.winfo_width(), h.winfo_height()
print("dialog bbox", x, y, w, hh)
out = os.path.join(HERE, "gui_winrar_helper.png")
ImageGrab.grab(bbox=(x, y, x + w, y + hh)).save(out)
print("saved", out)

h.close()
app.destroy()
