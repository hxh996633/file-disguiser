# -*- coding: utf-8 -*-
"""密码库底层能力测试：DPAPI 加解密 / 剪贴板 / 存取往返"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import disguise_app as D

print("=== [1] DPAPI 加解密 ===")
data = "这是密码 Abc123!@# 中文也要能过".encode("utf-8")
enc = D._dpapi(data, protect=True)
print("加密结果:", "可用，%d 字节密文" % len(enc) if enc else "不可用（将降级为明文）")
if enc:
    assert b"Abc123" not in enc, "密文里居然能直接看到明文！"
    dec = D._dpapi(enc, protect=False)
    assert dec == data, "解密结果不一致"
    print("解密校验: OK（密文不含明文特征）")

print("\n=== [2] 剪贴板 ===")
assert D.set_clipboard_text("测试密码-中文-English-123"), "写剪贴板失败"
got = D.get_clipboard_text()
print("回读:", repr(got))
assert got == "测试密码-中文-English-123", "剪贴板内容不一致"
print("OK")

print("\n=== [3] 密码库存取往返 ===")
tmpdir = tempfile.mkdtemp()
D.vault_path = lambda: os.path.join(tmpdir, "passwords.dat")
items = [{"name": "常用", "pwd": "MyPass123", "note": "网盘压缩包", "used": 3},
         {"name": "备用", "pwd": "另一个密码-中文", "note": "", "used": 0}]
ok, msg = D.vault_save(items)
print("保存:", msg)
assert ok, msg
raw = open(D.vault_path(), "rb").read()
print("文件头:", raw[:6])
assert b"MyPass123" not in raw, "落盘文件里出现了明文密码！"
back = D.vault_load()
print("读回:", [(i["name"], i["pwd"], i["used"]) for i in back])
assert back == items, "往返数据不一致"
print("OK（落盘内容不含明文密码）")

print("\n=== [4] 导出 / 导入 ===")
exp = os.path.join(tmpdir, "exp.json")
D.vault_export(items, exp)
back2 = D.vault_import(exp)
assert back2 == items
print("OK")

print("\n=== [5] 密码窗口探测（当前若无 WinRAR 密码框应返回空） ===")
hwnd, edit, btn, desc = D.find_password_dialog()
print("结果:", desc if hwnd else "未找到密码输入窗口（符合预期）")

print("\n全部通过 ✔")
