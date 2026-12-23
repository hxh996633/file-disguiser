# -*- coding: utf-8 -*-
"""密码库界面功能测试：列表、双击复制、选择器、界面截图"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]
import disguise_app as D
from PIL import ImageGrab

# 别把测试密码写进项目目录
TMP = tempfile.mkdtemp(prefix="fdvault_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")

ITEMS = [
    {"name": "网盘资料", "pwd": "PanPass#2026", "note": "别人给的压缩包", "used": 5},
    {"name": "工作归档", "pwd": "Work-Archive-8888", "note": "部门共享", "used": 2},
    {"name": "私人", "pwd": "私人密码-1234", "note": "", "used": 0},
]

app = D.DisguiserApp()
app.update_idletasks()
app.update()

print("=== [1] 初始状态 ===")
print("密码库条目数:", len(app.vault))
assert len(app.vault) == 0, "初始应为空"

print("\n=== [2] 加入 3 条密码 ===")
for it in ITEMS:
    app.vault.append(dict(it))
D.vault_save(app.vault)
app.vault = D.vault_load()
app.vault_refresh()
app.update()
rows = app.vtree.get_children()
print("列表行数:", len(rows))
for r in rows:
    print("   ", app.vtree.item(r, "values"))
assert len(rows) == 3, "应该显示 3 行"

print("\n=== [3] 双击第 2 行 -> 复制那个位置的密码 ===")
app.vtree.selection_set(rows[1])
app.vault_copy()
time.sleep(0.4)
clip = D.get_clipboard_text()
print("剪贴板内容:", repr(clip))
assert clip == ITEMS[1]["pwd"], "复制的密码不对：%r" % clip
print("复制正确 ✔   用过次数已累加:", app.vault[1]["used"])

print("\n=== [4] 显示密码 / 搜索 ===")
app.var_vshow.set(True)
app.vault_refresh()
app.update()
print("显示后第 1 行:", app.vtree.item(app.vtree.get_children()[0], "values"))
app.var_vsearch.set("工作")
app.vault_refresh()
app.update()
print("搜索『工作』命中行数:", len(app.vtree.get_children()))
assert len(app.vtree.get_children()) == 1
app.var_vsearch.set("")
app.var_vshow.set(False)
app.vault_refresh()

print("\n=== [5] 从密码库选（模拟弹出选择器并双击第 3 条）===")
holder = {"var": None}


def auto_use(attempt=[0]):
    for w in app.winfo_children():
        if isinstance(w, D.tk.Toplevel) and hasattr(w, "tree"):
            kids = w.tree.get_children()
            w.tree.selection_set(kids[2])
            w._use()
            return
    attempt[0] += 1
    if attempt[0] < 40:
        app.after(100, auto_use)


app.after(300, auto_use)
var = D.tk.StringVar()
app.vault_pick(var)
app.update()
print("选择器填入的密码:", repr(var.get()))
assert var.get() == ITEMS[2]["pwd"], "选择器返回值不对"
print("选择器正常 ✔")

print("\n=== [6] 界面截图 ===")
nb = [c for c in app.winfo_children() if c.winfo_class() == "TNotebook"][0]
x, y = app.winfo_rootx(), app.winfo_rooty()
w, h = app.winfo_width(), app.winfo_height()

nb.select(3)          # 常用密码页（0伪装 1还原 2批量改名 3常用密码 4帮助）
for _ in range(15):
    app.update()
    time.sleep(0.03)
ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(
    os.path.join(HERE, "gui_vault.png"))
print("已保存 gui_vault.png")

nb.select(0)          # 伪装页
for _ in range(15):
    app.update()
    time.sleep(0.03)
ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(
    os.path.join(HERE, "gui_pack2.png"))
print("已保存 gui_pack2.png")

print("\n=== [7] 落盘文件不含明文 ===")
raw = open(D.vault_path(), "rb").read()
leak = [i["pwd"] for i in ITEMS if i["pwd"].encode("utf-8") in raw]
print("落盘文件里能找到明文密码吗:", leak or "找不到 ✔")
assert not leak

app.destroy()
print("\n全部通过 ✔  临时密码库目录:", TMP)
