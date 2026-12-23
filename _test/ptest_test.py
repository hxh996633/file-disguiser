# -*- coding: utf-8 -*-
"""批量试密码：底层判定 + 界面链路

造几个真压缩包，验证：
  空密码判定 / 错密码 / 对密码 / 未加密包 / 不是压缩包 / 打码函数
以及界面：设 3 条常用密码，第 3 条是对的，跑一遍看能不能命中并回填结果。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D  # noqa: E402

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


TMP = tempfile.mkdtemp(prefix="fd_ptest_")
# 命中密码后界面会「落盘」（vault_promote → vault_save）。测试里那 3 条是假数据，
# 不隔离的话会把真库覆盖成「旧的 / 常用 / 这个包」—— 2026-12-13 踩过，
# 根目录 passwords.dat 被冲成 3 条假密码。**这里的桩不能删。**
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
seven = D.find_7z()
print("7-Zip:", seven)
ck(bool(seven), "找到 7-Zip")

src = os.path.join(TMP, "secret.txt")
with open(src, "w", encoding="utf-8") as f:
    f.write("批量试密码测试 " * 50)


def make_zip(name, password=None, aes=False):
    out = os.path.join(TMP, name)
    kw = D.no_window_kwargs()
    if aes:
        cmd = [seven, "a", "-tzip", "-mem=AES256", out, src]
    else:
        cmd = [seven, "a", "-tzip", out, src]
    if password:
        cmd.insert(1, "-p" + password)
    subprocess.run(cmd, capture_output=True, **kw)
    return out


print("\n== 1. 打码 ==")
ck(D.mask_password("abcdefgh") == "ab****gh", "长密码留首尾：%s" % D.mask_password("abcdefgh"))
ck(D.mask_password("abc") == "a*c", "短密码：%s" % D.mask_password("abc"))
ck(D.mask_password("") == "*", "空密码也有输出：%s" % D.mask_password(""))

print("\n== 2. 加密包（AES）==")
enc = make_zip("enc.zip", "P@ss123456", aes=True)
ck(os.path.isfile(enc), "加密包已生成")
st, msg = D.try_archive_password(enc, "", seven)
ck(st == D.PT_BAD, "空密码 = 不对（%s / %s）" % (st, msg))
st, msg = D.try_archive_password(enc, "wrong", seven)
ck(st == D.PT_BAD, "错密码 = 不对（%s）" % st)
st, msg = D.try_archive_password(enc, "P@ss123456", seven)
ck(st == D.PT_OK, "对密码 = 通过（%s）" % st)

print("\n== 3. 未加密包 ==")
plain = make_zip("plain.zip")
st, msg = D.try_archive_password(plain, "", seven)
ck(st == D.PT_OK, "未加密包空密码就能过（%s）" % st)

print("\n== 4. 不是压缩包 ==")
st, msg = D.try_archive_password(src, "", seven)
ck(st == D.PT_ERR, "普通 txt 报错而不是「密码不对」（%s / %s）" % (st, msg))
st, msg = D.try_archive_password(os.path.join(TMP, "no_such.zip"), "", seven)
ck(st == D.PT_ERR, "文件不存在也报错（%s / %s）" % (st, msg))

print("\n== 5. 界面链路 ==")
calls = {"clip": []}
D.set_clipboard_text = lambda t, *a, **k: (calls["clip"].append(t), True)[1]

app = D.DisguiserApp()
app.update()
# 三条常用密码，第 3 条是对的
app.vault = [
    {"name": "旧的", "pwd": "12345678", "note": "", "used": 0},
    {"name": "常用", "pwd": "Abc12345", "note": "", "used": 0},
    {"name": "这个包", "pwd": "P@ss123456", "note": "", "used": 0},
]
app.vault_refresh()
app.update()
ck(len(app.vtree.get_children()) == 3, "表格里 3 条")

app.var_vtest.set(enc)
app.vault_test_password()
t0 = time.time()
while app.busy and time.time() - t0 < 60:
    app.update()
    time.sleep(0.05)
for _ in range(10):
    app.update()
    time.sleep(0.03)

log = app.txt_vault.get("1.0", "end")
ck("命中" in app.lbl_ptest.cget("text"), "结果标签显示命中：%s" % app.lbl_ptest.cget("text"))
ck("P@ss123456" in log, "日志里写了命中的密码")
ck(calls["clip"] and calls["clip"][-1] == "P@ss123456", "密码已复制：%s" % calls["clip"])
ck(app.lbl_status.cget("text").startswith("找到密码"), "状态栏：%s" % app.lbl_status.cget("text"))
ck(str(app.lbl_ptest.cget("foreground")).lower() == D.OK.lower(), "结果用成功色")

print("\n== 6. 都不对 ==")
app.vault = [{"name": "a", "pwd": "x1", "note": "", "used": 0},
             {"name": "b", "pwd": "x2", "note": "", "used": 0}]
app.var_vtest.set(enc)
app.lbl_ptest.configure(text="")
app.vault_test_password()
t0 = time.time()
while app.busy and time.time() - t0 < 60:
    app.update()
    time.sleep(0.05)
for _ in range(10):
    app.update()
    time.sleep(0.03)
ck("都不对" in app.lbl_ptest.cget("text"), "全部不对的结论：%s" % app.lbl_ptest.cget("text"))

print("\n== 7. 未加密包界面 ==")
app.vault = [{"name": "a", "pwd": "x1", "note": "", "used": 0}]
app.var_vtest.set(plain)
app.vault_test_password()
t0 = time.time()
while app.busy and time.time() - t0 < 60:
    app.update()
    time.sleep(0.05)
for _ in range(10):
    app.update()
    time.sleep(0.03)
ck("没加密" in app.lbl_ptest.cget("text"), "认出没加密：%s" % app.lbl_ptest.cget("text"))

print("\n== 8. 斑马纹 tag ==")
tags = app.vtree.tag_configure("odd")
ck(isinstance(tags, dict) and str(tags.get("background", "")).lower() == D.CARD2.lower(),
   "表格有 odd 底色：%s" % (tags.get("background") if isinstance(tags, dict) else tags))
app.vault = [{"name": "n%d" % i, "pwd": "p%d" % i, "note": "", "used": 0} for i in range(4)]
app.vault_refresh()
app.update()
rows = app.vtree.get_children()
odd_rows = [r for r in rows if "odd" in app.vtree.item(r, "tags")]
ck(len(odd_rows) == 2, "4 行里 2 行是斑马纹行：%d" % len(odd_rows))

app.destroy()
shutil.rmtree(TMP, ignore_errors=True)

print("\n" + ("全部通过" if not FAIL else "失败 %d 项：%s" % (len(FAIL), FAIL)))
sys.exit(1 if FAIL else 0)
