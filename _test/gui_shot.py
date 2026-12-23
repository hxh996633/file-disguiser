# -*- coding: utf-8 -*-
"""在同一个进程里创建窗口、刷新、截图，确保窗口处于活跃状态"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.argv = ["x"]
import disguise_app as D
from PIL import ImageGrab

app = D.DisguiserApp()
app.update_idletasks()
print("UI_SCALE =", D.UI_SCALE, "geom =", app.geometry())
app.update_idletasks()
app.update()
app.lift()
app.attributes("-topmost", True)
app.update()

for i in range(30):
    app.update()
    time.sleep(0.05)

x, y = app.winfo_rootx(), app.winfo_rooty()
w, h = app.winfo_width(), app.winfo_height()
print("window bbox", x, y, w, h)

im = ImageGrab.grab(bbox=(x, y, x + w, y + h))
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_pack.png")
im.save(out)
print("saved", out, im.size)

# 其余各页各截一张
nb = None
for child in app.winfo_children():
    if child.winfo_class() == "TNotebook":
        nb = child
if nb is not None:
    for idx, name in [(0, "pack"), (1, "unpack"), (2, "rename"),
                      (3, "vault"), (4, "help")]:
        nb.select(idx)
        for i in range(20):
            app.update()
            time.sleep(0.05)
        out2 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "gui_%s.png" % name)
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(out2)
        print("saved", out2)

app.destroy()
print("done")
