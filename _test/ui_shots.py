# -*- coding: utf-8 -*-
"""新界面截图：逐页截一张，检查排版与配色

截图优先用 PrintWindow（窗口被挡在前面也能截到），失败再退回 ImageGrab。
同时打印版面自检数据：页面内容高度 vs 可视高度、主按钮是否在首屏。
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D  # noqa: E402

# 只读保护：界面起来会读密码库。万一将来哪条交互触发落盘，
# 也不能写回用户的真库 —— 这里指向副本，真库只读。
_repo_vp = D.vault_path()
import shutil as _sh, tempfile as _tf
_probe_dir = _tf.mkdtemp(prefix="fd_readonly_")
_probe_vault = os.path.join(_probe_dir, "passwords.dat")
if os.path.isfile(_repo_vp):
    try:
        _sh.copy2(_repo_vp, _probe_vault)
    except Exception:
        pass
D.vault_path = lambda: _probe_vault

from PIL import Image  # noqa: E402

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def capture(hwnd):
    """用 PrintWindow 抓窗口位图，返回 PIL 图或 None"""
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetWindowDC(hwnd)
    mfc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mfc, bmp)
    ok = user32.PrintWindow(hwnd, mfc, 2)  # PW_RENDERFULLCONTENT
    bi = _BMIH()
    bi.biSize = ctypes.sizeof(_BMIH)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mfc)
    user32.ReleaseDC(hwnd, hdc)
    if not ok:
        return None
    return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")


app = D.DisguiserApp()
app.update()
app.lift()
app.attributes("-topmost", True)
for _ in range(10):
    app.update()
    time.sleep(0.02)

# FD_THEME=light / dark 可以把整套页面按指定主题截一遍
_forced = os.environ.get("FD_THEME")
if _forced in ("light", "dark"):
    app.set_theme(_forced, persist=False)
    for _ in range(6):
        app.update()
        time.sleep(0.03)
_SUFFIX = "" if not _forced else "_" + _forced

pages = [("pack", app.tab_pack), ("unpack", app.tab_unpack),
         ("rename", app.tab_rename), ("vault", app.tab_vault),
         ("github", app.tab_github), ("help", app.tab_help)]

# 造点数据，截图不至于太空
app._rn_add([os.path.join(os.path.dirname(HERE), "disguise_app.py")])
app.var_rn_word.set("删")
app.rn_add_word()

hwnd = int(app.wm_frame(), 16)

for name, page in pages:
    app.nb.select(page)
    for _ in range(14):
        app.update()
        time.sleep(0.03)
    out = os.path.join(HERE, "ui_%s%s.png" % (name, _SUFFIX))
    img = capture(hwnd)
    if img is None:
        from PIL import ImageGrab
        x, y = app.winfo_rootx(), app.winfo_rooty()
        img = ImageGrab.grab(bbox=(x, y, x + app.winfo_width(),
                                   y + app.winfo_height()))
        print("  （PrintWindow 失败，改用 ImageGrab）")
    img.save(out)
    need = page.inner.winfo_reqheight()
    view = page.canvas.winfo_height()
    print("saved %-22s %dx%d  内容高=%d 可视高=%d %s" % (
        os.path.basename(out), app.winfo_width(), app.winfo_height(),
        need, view, "需滚动" if need > view + 2 else "一屏放得下"))

# 主按钮是否在首屏
app.nb.select(app.tab_pack)
for _ in range(10):
    app.update()
y_btn = app.btn_go.winfo_rooty() - app.tab_pack.canvas.winfo_rooty()
bottom = y_btn + app.btn_go.winfo_height()
print("开始伪装按钮：距页面顶部 %d，底边 %d，可视高 %d -> %s" % (
    y_btn, bottom, app.tab_pack.canvas.winfo_height(),
    "首屏可见" if bottom <= app.tab_pack.canvas.winfo_height() else "被挤出首屏"))

print("窗口尺寸:", app.winfo_width(), "x", app.winfo_height())
print("7z:", app.seven or D.find_7z())
print("unrar:", D.find_unrar())
print("侧栏项数:", len(app.nb.pages))
app.destroy()
