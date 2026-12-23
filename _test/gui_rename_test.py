# -*- coding: utf-8 -*-
"""批量改名页 GUI 自测：删字 / 改后缀+自动序号 / 执行 / 撤销 / 截图"""
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

TMP = tempfile.mkdtemp(prefix="fd_gui_rn_")
NAMES = ["工具文件.ra删", "工具.rar.001删", "vamjxm12203.7z.001删",
         "vamjxm12203.7z.002删", "vamjxm12203.7z.003删"]
SPLIT = ["vamjxm12203.7z.001", "vamjxm12203.7z.002", "vamjxm12203.7z.003"]
for n in NAMES + SPLIT:
    with open(os.path.join(TMP, n), "wb") as f:
        f.write(b"x" * 16)


def shot(app, name):
    try:
        from PIL import ImageGrab
        app.lift()
        app.attributes("-topmost", True)
        app.update()
        time.sleep(0.5)
        x, y = app.winfo_rootx(), app.winfo_rooty()
        w, h = app.winfo_width(), app.winfo_height()
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
        p = os.path.join(HERE, name)
        img.save(p)
        print("截图:", p, img.size)
        app.attributes("-topmost", False)
    except Exception as e:
        print("截图失败:", e)


def main():
    app = D.DisguiserApp()
    app.nb.select(app.tab_rename)
    app.update()

    # 第一幕：批量删字
    app._rn_add([os.path.join(TMP, n) for n in NAMES])
    app.var_rn_word.set("删")
    app.rn_add_word()
    app.update()
    print("删字预览：")
    for r in app.rn_plan:
        print("  %-26s -> %-22s [%s] %s" % (r["old"], r["new"], r["status"], r["note"]))
    shot(app, "gui_rename.png")

    D.messagebox.askyesno = lambda *a, **k: True
    app.rn_apply()
    app.update()
    left = sorted(os.listdir(TMP))
    ok1 = all(not n.endswith("删") for n in left)
    print("改名后:", left, "删字正确 =", ok1)

    app.rn_undo_last()
    app.update()
    ok1b = sorted(os.listdir(TMP)) == sorted(NAMES + SPLIT)
    print("撤销完整 =", ok1b)

    # 第二幕：三个分卷统一改成 mp4（重名自动加序号）
    app.rn_clear()
    app._rn_add([os.path.join(TMP, n) for n in SPLIT])
    app.rn_clear_words()
    app.var_rn_ext.set("mp4")
    app.rn_refresh_plan()
    app.update()
    print("改后缀预览：")
    for r in app.rn_plan:
        print("  %-26s -> %-22s [%s] %s" % (r["old"], r["new"], r["status"], r["note"]))
    shot(app, "gui_rename_ext.png")

    ok2 = all(r["status"] == D.RN_OK for r in app.rn_plan)
    app.rn_apply()
    app.update()
    after = sorted(os.listdir(TMP))
    print("改后缀后:", after)
    ok2 = ok2 and sum(n.endswith(".mp4") for n in after) == 3

    app.destroy()
    print("结果 =", ok1 and ok1b and ok2)
    return 0 if (ok1 and ok1b and ok2) else 1


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
