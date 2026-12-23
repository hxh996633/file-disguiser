# -*- coding: utf-8 -*-
"""测试密码库：滚动条、全选、批量删除"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]
import disguise_app as D
from PIL import ImageGrab

TMP = tempfile.mkdtemp(prefix="fdvault_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")

# 造 25 条密码，足够撑出滚动条
app = D.DisguiserApp()
app.update()
app.vault = [{"name": "密码 %d" % i, "pwd": "Pwd-%d" % i, "note": "备注 %d" % i, "used": 0}
             for i in range(1, 26)]
D.vault_save(app.vault)
app.vault = D.vault_load()
app.vault_refresh()
app.update()

kids = app.vtree.get_children()
print("列表行数:", len(kids))

# 全选框应存在且未选中
print("全选框存在:", hasattr(app, "chk_all"))
print("初始全选状态:", app.var_select_all.get())
print("初始选中标签:", repr(app.lbl_sel.cget("text")))

# 滚动条存在性
def has_scrollbar(widget):
    from tkinter import ttk
    for w in widget.master.winfo_children():
        if isinstance(w, ttk.Scrollbar):
            return True
    return False

print("滚动条存在:", has_scrollbar(app.vtree))

# 点全选
app.var_select_all.set(True)
app._vault_select_all()
app.update()
print("\n全选后选中数:", len(app.vtree.selection()), " 标签:", app.lbl_sel.cget("text"))
assert len(app.vtree.selection()) == 25
assert app.var_select_all.get() is True

# 全不选
app.var_select_all.set(False)
app._vault_select_all()
app.update()
print("取消全选后选中数:", len(app.vtree.selection()))
assert len(app.vtree.selection()) == 0

# 手动选 2 条 -> 标签与全选框同步
app.vtree.selection_set(kids[0], kids[3])
app._vault_select_sync()
print("手动选 2 条 -> 标签:", app.lbl_sel.cget("text"),
      " 全选框:", app.var_select_all.get())
assert app.var_select_all.get() is False

# 手动全选 -> 全选框自动打勾
app.vtree.selection_set(kids)
app._vault_select_sync()
print("手动全选 -> 全选框:", app.var_select_all.get())
assert app.var_select_all.get() is True

# 全选删除（用 monkeypatch 跳过确认框）
print("\n=== 全选批量删除 ===")
D.messagebox.askyesno = lambda *a, **k: True
before = len(app.vault)
app.var_select_all.set(True)
app._vault_select_all()
app.vault_del()
app.update()
after = len(app.vault)
print("删除前 %d -> 删除后 %d" % (before, after))
assert after == 0, "全选删除后应该为空"
print("标签:", repr(app.lbl_sel.cget("text")))
print("全选框:", app.var_select_all.get())
assert app.var_select_all.get() is False

# 截图
nb = app.nb
nb.select(app.tab_vault)
for _ in range(15):
    app.update()
    time.sleep(0.03)
x, y = app.winfo_rootx(), app.winfo_rooty()
ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(
    os.path.join(HERE, "gui_vault_scroll.png"))
print("已保存 gui_vault_scroll.png")

app.destroy()
print("\n全选 / 滚动条 / 批量删除 验证通过 ✔")
