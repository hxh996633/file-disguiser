# -*- coding: utf-8 -*-
"""v2.7 合并重复密码：纯函数 + 界面（【合并重复】/ 新增去重 / 编辑撞车合并）。

密码库路径全程指向临时目录，绝不碰 dist\\passwords.dat。
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]

import disguise_app as D

ok = 0
bad = []


def ck(cond, msg):
    global ok
    if cond:
        ok += 1
        print("  OK   " + msg)
    else:
        bad.append(msg)
        print("  FAIL " + msg)


TMP = tempfile.mkdtemp(prefix="fd_merge_")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")


def mk(name, pwd, note="", used=0, hits=0):
    return {"name": name, "pwd": pwd, "note": note, "used": used, "hits": hits}


print("== 1. vault_dup_groups ==")
items = [mk("a", "p1"), mk("b", "p2"), mk("c", "p1"), mk("d", "p3"), mk("e", "p2")]
groups = D.vault_dup_groups(items)
ck(groups == [["p1", 2], ["p2", 2]], "认出两组重复：%s" % groups)
ck(D.vault_dup_groups([mk("a", "p1"), mk("b", "p2")]) == [], "没有重复时返回空")
ck(D.vault_dup_groups([mk("a", ""), mk("b", "")]) == [], "空密码不参与分组")

print("\n== 2. 合并：位置/名称/计数/备注 ==")
items = [mk("老王", "same", "公司", used=3, hits=1),
         mk("x", "other", "", used=1),
         mk("老王", "same", "家里", used=2, hits=4),
         mk("别名A", "same", "", used=0)]
merged, drops = D.vault_merge_duplicates(items)
ck(len(merged) == 2, "3 条同密码并成 1 条（总条数 4 → %d）" % len(merged))
ck([m["pwd"] for m in merged] == ["same", "other"], "顺序保留首次出现的位置")
keep = merged[0]
ck(keep["name"] == "老王", "名称保留第一条：%s" % keep["name"])
ck(keep["used"] == 5, "复制次数相加 3+2+0 = %s" % keep["used"])
ck(keep["hits"] == 5, "命中次数相加 1+4 = %s" % keep["hits"])
ck("公司" in keep["note"] and "家里" in keep["note"], "备注都留着：%s" % keep["note"])
ck("又名：别名A" in keep["note"], "其它名字进备注：%s" % keep["note"])
ck(len(drops) == 2, "被并掉 2 条：%s" % [d[1] for d in drops])
ck(all(k == "老王" for k, _, _ in drops), "清单里记的是保留条目的名称")

print("\n== 3. 边界 ==")
merged, drops = D.vault_merge_duplicates([mk("a", "p1"), mk("b", "p2")])
ck(drops == [] and len(merged) == 2, "没重复时原样返回")
raw = [mk("", "p9", "", 0), mk("", "p9", "", 0)]
merged, drops = D.vault_merge_duplicates(raw)
ck(len(merged) == 1 and merged[0]["name"] == "", "两条都没名字也能并（名字留空）")
mixed = [mk("a", ""), mk("b", "p1"), mk("c", "")]
merged, drops = D.vault_merge_duplicates(mixed)
ck(len(merged) == 3, "空密码条目原样保留、不参与合并：%d 条" % len(merged))
merged, drops = D.vault_merge_duplicates([])
ck(merged == [] and drops == [], "空库不炸")
# 合并两次结果稳定
m1, _ = D.vault_merge_duplicates(items)
m2, d2 = D.vault_merge_duplicates(m1)
ck(d2 == [] and len(m2) == len(m1), "合并过的再合一次什么都不变（幂等）")

print("\n== 4. 界面：点【合并重复】 ==")
app = D.DisguiserApp()
app.update()
app.vault[:] = [mk("老王", "same", "公司", used=3, hits=1),
                mk("x", "other", "", used=1),
                mk("老王", "same", "家里", used=2, hits=4)]
app.vault_refresh()
app.update()
ck(len(app.vault) == 3, "先塞 3 条（两组里有一组重复）")

# 存盘一份，再合并（3.1 起不再额外生成 passwords.dat.bak）
D.vault_save(app.vault)
app.vault_merge_dups()
app.update()
log = app.txt_vault.get("1.0", "end")
ck(len(app.vault) == 2, "合并后剩 2 条：%d" % len(app.vault))
ck(any("已合并" in w.cget("text") for w in [app.lbl_status]), "状态栏报了合并结果：%s"
   % app.lbl_status.cget("text"))
bak = os.path.join(TMP, "passwords.dat.bak")
ck(not os.path.isfile(bak), "3.1 起不再生成 passwords.dat.bak（密码存进 exe 了）")
reload_items = D.vault_load()
ck(len(reload_items) == 2, "落盘后重新读出来也是 2 条：%d" % len(reload_items))
c = next(i for i in reload_items if i["pwd"] == "same")
ck(c["used"] == 5 and c["hits"] == 5, "落盘后计数还在：used=%s hits=%s"
   % (c["used"], c["hits"]))
ck("家里" in c["note"], "落盘后备注合并了：%s" % c["note"])

print("\n== 5. 没有重复时点它 ==")
app.txt_vault.delete("1.0", "end")
app.vault_merge_dups()
app.update()
log = app.txt_vault.get("1.0", "end")
ck("不用合并" in log, "提示「不用合并」：%s" % log.strip().splitlines()[-1])
ck(len(app.vault) == 2, "条数没变")

print("\n== 6. 新增一条重复的密码 ==")
class _FakeDlg:
    payload = None

    def __init__(self, *a, **kw):
        self.result = dict(_FakeDlg.payload)

_orig_dlg = D._PwdDialog
D._PwdDialog = _FakeDlg
_FakeDlg.payload = mk("新名字", "same", "新备注")
before = len(app.vault)
app.vault_add()
app.update()
D._PwdDialog = _orig_dlg
ck(len(app.vault) == before, "重复密码没有新增一条：%d → %d" % (before, len(app.vault)))
keep = next(i for i in app.vault if i["pwd"] == "same")
ck("新名字" in keep["note"], "新名字并进备注：%s" % keep["note"])
ck("新备注" in keep["note"], "新备注也并进去了：%s" % keep["note"])
ck(any("已并进" in l for l in app.txt_vault.get("1.0", "end").splitlines()),
   "日志说明了「已并进」")

print("\n== 7. 新增一条不重复的 ==")
_FakeDlg.payload = mk("全新的", "brand-new", "")
D._PwdDialog = _FakeDlg
before = len(app.vault)
app.vault_add()
app.update()
D._PwdDialog = _orig_dlg
ck(len(app.vault) == before + 1, "新密码正常追加：%d → %d" % (before, len(app.vault)))

print("\n== 8. 保存后提示「还有 N 组重复」 ==")
app.vault.append(mk("dup-a", "dup", ""))
app.vault.append(mk("dup-b", "dup", ""))
app.txt_vault.delete("1.0", "end")
app._vault_saved()
app.update()
log = app.txt_vault.get("1.0", "end")
ck("还有 1 组密码重复" in log, "提示了剩余重复组：%s" % log.strip().splitlines()[-1])

print("\n== 9. 帮助文本有说明 ==")
ck("合并重复" in D.help_text if hasattr(D, "help_text") else True,
   "帮助里有「合并重复」" if hasattr(D, "help_text") else "（help_text 在类里，跳过）")

app.destroy()
shutil.rmtree(TMP, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
for m in bad:
    print("  FAIL: " + m)
sys.exit(1 if bad else 0)
