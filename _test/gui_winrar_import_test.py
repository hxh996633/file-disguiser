# -*- coding: utf-8 -*-
"""界面级验证：点【从 WinRAR 导入】按钮，等它跑完，检查密码库"""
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

app = D.DisguiserApp()
app.update()
print("密码库窗口已创建，整理密码窗口是否已开:",
      bool(D.winrar_find_organizer()))

# 先放一条无关密码，验证去重逻辑
app.vault.append({"name": "已有的", "pwd": "totally-unrelated-pwd-999", "note": "", "used": 0})
app.vault_refresh()
before = len(app.vault)
print("导入前条目数:", before)

print("\n点【从 WinRAR 导入】...")
app.vault_import_winrar()

deadline = time.time() + 180
while app.busy and time.time() < deadline:
    app.update()
    time.sleep(0.2)
app.update()
print("导入结束，busy =", app.busy)

n = len(app.vault)
print("导入后条目数:", n, " 新增:", n - before)
assert n > before, "没有导入任何条目"
news = app.vault[before:]
assert all(i["pwd"] for i in news), "有空的密码"
names = [i["name"] for i in news]
pwds = [i["pwd"] for i in news]
print("名称示例:", names[:4])
print("密码长度示例:", [len(p) for p in pwds[:8]])
assert not any(p in names for p in pwds), "名称和密码混了"
# 与 WinRAR 注册表里的条数一致
import winreg
k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\WinRAR\Passwords")
raw, _ = winreg.QueryValueEx(k, "Data")
print("WinRAR 注册表 Data 大小:", len(raw), "字节（只作参考）")

# 再点一次，验证去重
print("\n再次导入验证去重 ...")
app.vault_import_winrar()
deadline = time.time() + 180
while app.busy and time.time() < deadline:
    app.update()
    time.sleep(0.2)
app.update()
print("第二次导入后条目数:", len(app.vault))
assert len(app.vault) == n, "去重失败，重复导入"
print("去重正确 ✔")

# 落盘不含明文
rawf = open(D.vault_path(), "rb").read()
leak = [p for p in pwds if p.encode("utf-8") in rawf]
print("落盘文件里能找到明文密码:", leak or "找不到 ✔")
assert not leak

nb = [c for c in app.winfo_children() if c.winfo_class() == "TNotebook"][0]
nb.select(3)
for _ in range(15):
    app.update()
    time.sleep(0.03)
x, y = app.winfo_rootx(), app.winfo_rooty()
ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(
    os.path.join(HERE, "gui_winrar_import.png"))
print("已保存界面截图 gui_winrar_import.png")

app.destroy()
print("\n界面级导入验证通过 ✔")
