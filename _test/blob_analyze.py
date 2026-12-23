# -*- coding: utf-8 -*-
"""分析 WinRAR 密码库 Data blob 的结构。
只输出结构性结论（是否明文、是否某编码），不输出具体内容。"""
import winreg

LABELS = ["sample-aaa", "sample-bbb", "sample-ccc"]  # 脱敏示例


def blob():
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\WinRAR\Passwords")
    v, t = winreg.QueryValueEx(k, "Data")
    return v


b = blob()
print("总长:", len(b), "字节")
print("前 64 字节 hex:", b[:64].hex())
print("后 32 字节 hex:", b[-32:].hex())

print("\n--- 是否明文 ---")
for enc, name in [("utf-8", "UTF-8"), ("utf-16-le", "UTF-16LE"), ("gbk", "GBK")]:
    hit = []
    for lab in LABELS:
        needle = lab.encode(enc)
        if needle in b:
            hit.append(lab)
    print("%-9s 直接命中 %d/%d %s" % (name, len(hit), len(LABELS), hit or ""))

print("\n--- 单字节 XOR 猜测（拿 'probe' 当探针） ---")
probe = "probe".encode("utf-8")
found = []
for k in range(1, 256):
    dec = bytes(c ^ k for c in b)
    if probe in dec:
        found.append(("xor8", k))
probe16 = "probe".encode("utf-16-le")
for k in range(1, 256):
    dec = bytes(c ^ k for c in b)
    if probe16 in dec:
        found.append(("xor16", k))
print("命中:", found or "没有")

print("\n--- 结构观察 ---")
# 每个字节取值分布
from collections import Counter
c = Counter(b)
print("不同字节值个数:", len(c), " 出现最多:", c.most_common(4))
zeros = [i for i, x in enumerate(b) if x == 0]
print("0x00 的个数:", len(zeros), " 前 20 个位置:", zeros[:20])
# 找 4 字节对齐的重复模式
print("\n按 8 字节一行看前 96 字节（hex）:")
for i in range(0, 96, 8):
    print("  %04d  %s" % (i, b[i:i + 8].hex()))
