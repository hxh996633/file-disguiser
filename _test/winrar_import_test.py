# -*- coding: utf-8 -*-
"""真机验证：从 WinRAR 整理密码窗口逐条读出密码（只显示名称与长度）"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

before = [(h, D._win_text(h)) for h, c, t in D._winrar_tops()]
print("读取前 WinRAR 窗口数:", len(before))

items = D.winrar_read_organizer(log=lambda m: print("   " + m))

print("\n读到的条目数:", len(items))
for i, it in enumerate(items, 1):
    print("  %2d  名称=%-16r 密码长度=%-3d 掩码=%r" % (
        i, it["name"] or "(无)", len(it["pwd"]), it["note"] or "-"))

assert len(items) >= 10, "条目数异常"
assert all(it["pwd"] for it in items), "有空的密码"
# 名称不能和密码相同（说明字段映射错了）
same = [it for it in items if it["name"] and it["name"] == it["pwd"]]
assert not same, "有记录的名称等于密码，字段映射可能错了：%r" % same
# 密码里不该出现「密码文本」这类字段提示文字
bad = [it for it in items if "密码" in it["pwd"] or "Password" in it["pwd"]]
assert not bad, "疑似读到了界面文字而不是密码：%r" % [i["pwd"][:20] for i in bad]

# 不留下破坏：整理密码窗口应该还在
time.sleep(1)
after = [(h, D._win_text(h)) for h, c, t in D._winrar_tops()]
print("\n读取后 WinRAR 窗口数:", len(after), "(读取前 %d)" % len(before))
print("整理密码窗口仍在:", any("整理密码" in t for _, t in after))

print("\n导入功能验证通过 ✔")
