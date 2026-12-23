# -*- coding: utf-8 -*-
"""密码排序（v2.3）：试对一个密码，就把它在库里往前挪

三段：
  1. 纯函数 promote_in_vault：上移一位 / 置顶 / 不动、已在首位、库里没有这条、
     命中次数累加、乱传 mode 回落到上移一位
  2. 落盘：vault_save → vault_load 之后顺序和 hits 都还在
  3. 界面：命中后列表真的换了位置 + 光标跟着走 + 日志写清楚；
     两个勾选互斥且记进 settings.json；右键「上移一位 / 置顶」；
     编辑一条不会把命中次数清零
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.argv = ["x"]
import disguise_app as D  # noqa: E402

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


TMP = tempfile.mkdtemp(prefix="fd_promote_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
_setfile = os.path.join(TMP, "settings.json")
with open(_setfile, "w", encoding="utf-8") as f:
    json.dump({"theme": D.THEME_MODE, "vault_promote": "one"}, f)
D.settings_path = lambda: _setfile


def mk(pwds):
    return [{"name": p, "pwd": p, "note": "", "used": 0, "hits": 0} for p in pwds]


def order(items):
    return [it["pwd"] for it in items]


# ============================================================ 1. 纯函数
print("== 1. 上移一位 ==")
it = mk(["A", "B", "C", "D"])
act, old, new = D.promote_in_vault(it, "C", "one")
ck((act, old, new) == ("one", 3, 2), "第 3 条 → 第 2 位：%s" % ((act, old, new),))
ck(order(it) == ["A", "C", "B", "D"], "顺序变成 A C B D：%s" % order(it))
ck(it[1]["hits"] == 1, "命中次数 +1")

act, old, new = D.promote_in_vault(it, "C", "one")
ck((act, old, new) == ("one", 2, 1) and order(it) == ["C", "A", "B", "D"],
   "再命中一次 → 升到第一位：%s" % order(it))
ck(it[0]["hits"] == 2, "命中次数累加到 2")

act, old, new = D.promote_in_vault(it, "C", "one")
ck((act, old, new) == ("", 1, 1) and order(it)[0] == "C",
   "已经在第一位就不动：%s" % ((act, old, new),))
ck(it[0]["hits"] == 3, "没挪也要记一次命中")

print("\n== 2. 直接置顶 ==")
it = mk(["A", "B", "C", "D"])
act, old, new = D.promote_in_vault(it, "D", "top")
ck((act, old, new) == ("top", 4, 1), "第 4 条 → 第 1 位：%s" % ((act, old, new),))
ck(order(it) == ["D", "A", "B", "C"], "顺序变成 D A B C：%s" % order(it))

print("\n== 3. 只记次数不动顺序 ==")
it = mk(["A", "B", "C"])
act, old, new = D.promote_in_vault(it, "B", "off")
ck(act == "" and order(it) == ["A", "B", "C"], "顺序没动：%s" % order(it))
ck(it[1]["hits"] == 1, "但那一条的命中次数 +1")

print("\n== 4. 边界 ==")
it = mk(["A", "B"])
ck(D.promote_in_vault(it, "没有这个", "one") == ("", 0, 0), "库里没有这条 → 什么都不做")
ck(D.promote_in_vault([], "A", "one") == ("", 0, 0), "空库不崩")
ck(D.promote_in_vault(it, "B", "乱写的模式") == ("one", 2, 1),
   "mode 乱传就按上移一位处理")
it2 = mk(["A"])
it2[0]["hits"] = 7
D.promote_in_vault(it2, "A", "one")
ck(it2[0]["hits"] == 8 and len(it2) == 1, "单条库里只涨计数，不越界")

# ============================================================ 2. 落盘
print("\n== 5. 存盘再读回来 ==")
items = mk(["A", "B", "C"])
D.promote_in_vault(items, "C", "one")
D.vault_save(items)
back = D.vault_load()
ck(order(back) == ["A", "C", "B"], "顺序持久化了：%s" % order(back))
ck(back[1]["hits"] == 1, "命中次数也持久化了")
ck(all("hits" in x for x in back), "每一条都带 hits 字段（老库读进来补 0）")

# ============================================================ 3. 界面
print("\n== 6. 界面：命中之后列表真的换位置 ==")
D.vault_save(mk(["A", "B", "C"]))
app = D.DisguiserApp()
app.update()
app.vault = D.vault_load()
app.vault_refresh()
app.update()


def rows():
    return [app.vtree.item(i, "values")[1] for i in app.vtree.get_children()]


ck(rows() == ["A", "B", "C"], "初始顺序 A B C：%s" % rows())
ck(app.promote_mode() == "one", "默认策略是上移一位（settings 里存的）")

app._after_ptest(("hit", "C", 3, 3))
app.update()
ck(rows() == ["A", "C", "B"], "命中 C 之后变成 A C B：%s" % rows())
ck(order(app.vault) == ["A", "C", "B"], "内存里的 vault 也跟着换了")
sel = app.vtree.selection()
ck(len(sel) == 1 and app.vtree.item(sel[0], "values")[1] == "C",
   "光标跟着挪到了 C 上，不用自己找")
ck(D.vault_load()[1]["hits"] == 1, "这次命中已经写进文件了")
val = app.vtree.item(sel[0], "values")
ck(str(val[4]) == "1", "「命中」列显示 1：%s" % (val,))

print("\n== 7. 置顶档 ==")
D.vault_save(mk(["A", "B", "C", "D"]))
app.vault = D.vault_load()
app.vault_refresh()
# 模拟用户点勾：变量先翻转，再触发 command
app.var_vtop.set(True)
app._promote_changed("top", app.var_vtop.get())
app.update()
ck(app.promote_mode() == "top", "切成置顶")
ck(app.var_vpromote.get() is False, "勾置顶时「上移一位」自动取消")
ck(json.load(open(_setfile, encoding="utf-8"))["vault_promote"] == "top",
   "策略记进 settings.json 了")
app._after_ptest(("hit", "D", 4, 4))
app.update()
ck(rows()[0] == "D", "D 直接被提到第一位：%s" % rows())

print("\n== 8. 两档都关 ==")
app.var_vtop.set(False)
app._promote_changed("top", app.var_vtop.get())     # 取消置顶
app.update()
ck(app.promote_mode() == "off", "两档都关 → 不动顺序")
before = rows()
app._after_ptest(("hit", "B", 3, 4))
ck(rows() == before, "顺序不变：%s" % rows())

print("\n== 9. 右键手动挪 ==")
D.vault_save(mk(["A", "B", "C"]))
app.vault = D.vault_load()
app.vault_refresh()
app.vtree.selection_set(app.vtree.get_children()[2])     # 选中 C
app.vault_move(False)
app.update()
ck(rows() == ["A", "C", "B"], "右键上移一位：%s" % rows())
app.vtree.selection_set(app.vtree.get_children()[1])     # 选中 C（现在在第二位）
app.vault_move(True)
app.update()
ck(rows() == ["C", "A", "B"], "右键置顶：%s" % rows())

print("\n== 10. 编辑不清零计数 ==")
app.vault[0]["used"] = 5
app.vault[0]["hits"] = 9
D.vault_save(app.vault)
app.vault = D.vault_load()
app.vault_refresh()
app.vtree.selection_set(app.vtree.get_children()[0])


class FakeDialog:
    def __init__(self, *a, **k):
        self.result = {"name": "改过的", "pwd": "C", "note": "新备注",
                       "used": 0, "hits": 0}


_orig = D._PwdDialog
D._PwdDialog = FakeDialog
try:
    app.vault_edit()
finally:
    D._PwdDialog = _orig
app.update()
ck(app.vault[0]["used"] == 5, "复制次数没被清掉：%s" % app.vault[0]["used"])
ck(app.vault[0]["hits"] == 9, "命中次数没被清掉：%s" % app.vault[0]["hits"])
ck(app.vault[0]["name"] == "改过的", "名字改成功了")

app.destroy()

print("\n" + ("全部通过 ✔" if not FAIL else "失败 %d 项 ✘" % len(FAIL)))
for m in FAIL:
    print("  - " + m)
sys.exit(1 if FAIL else 0)
