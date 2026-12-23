# -*- coding: utf-8 -*-
"""批量改名引擎自测：规则计算 / 冲突检测 / 真实改名 + 撤销"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


print("== 1. 删字 ==")
ck(D.rename_new_name("工具文件.ra删", {"words": ["删"]}) == "工具文件.ra",
   "工具文件.ra删  删「删」-> 工具文件.ra")
ck(D.rename_new_name("vamjxm12203.7z.001删", {"words": ["删"]}) == "vamjxm12203.7z.001",
   "vamjxm12203.7z.001删  删「删」-> 原分卷名")
ck(D.rename_new_name("工具.rar.001", {"words": [".001"]}) == "工具.rar",
   "工具.rar.001  删「.001」-> 工具.rar")
ck(D.rename_new_name("vamjxm12203.7z.002", {"words": [".002"]}) == "vamjxm12203.7z",
   "vamjxm12203.7z.002  删「.002」-> vamjxm12203.7z")

print("== 2. 多条规则一起用 ==")
ck(D.rename_new_name("VAM删.7z.001删", {"words": ["删", ".001"]}) == "VAM.7z",
   "同时删「删」和「.001」")

print("== 3. 大小写 ==")
ck(D.rename_new_name("ABCabc.txt", {"words": ["abc"]}) == ".txt",
   "默认不区分大小写：ABCabc 删 abc -> .txt")
ck(D.rename_new_name("ABCabc.txt", {"words": ["abc"], "match_case": True}) == "ABC.txt",
   "区分大小写：只删小写 abc")

print("== 4. 改后缀 ==")
ck(D.rename_new_name("工具文件.rar", {"ext": "mp4"}) == "工具文件.mp4",
   "rar -> mp4")
ck(D.rename_new_name("工具文件.rar", {"ext": "*.ZIP"}) == "工具文件.ZIP",
   "输入 *.ZIP 也能认，保留大小写")
ck(D.rename_new_name("无后缀文件", {"ext": "zip"}) == "无后缀文件.zip",
   "没有后缀就补上")
ck(D.rename_new_name("a.tar.gz", {"ext": "7z"}) == "a.tar.7z",
   "多段后缀只换最后一段")
ck(D.rename_new_name("a.mp4", {"ext": "不改"}) == "a.mp4",
   "「不改」= 不动")

print("== 5. 只改主文件名 ==")
ck(D.rename_new_name("工具.mp4", {"words": ["mp4"], "name_only": True}) == "工具.mp4",
   "只改主名时后缀里的 mp4 不会被删")
ck(D.rename_new_name("工具.mp4", {"words": ["工具"]}) == ".mp4",
   "不勾选时整名处理（会把主名删空，预览里能看出来）")

print("== 6. 组合：删字 + 改后缀 ==")
ck(D.rename_new_name("xxx删.7z.001", {"words": ["删", ".001"], "ext": "mp4"})
   == "xxx.mp4", "先删字再改后缀，最终 xxx.mp4")

print("== 7. 冲突检测 ==")
tmp = tempfile.mkdtemp(prefix="fd_rn_")
try:
    names = ["a.7z.001", "a.7z.002", "b.txt"]
    for n in names:
        with open(os.path.join(tmp, n), "w") as f:
            f.write(n)
    paths = [os.path.join(tmp, n) for n in names]
    plan = D.rename_plan(paths, {"words": [".001", ".002"]})
    ck(plan[0]["new"] == "a.7z" and plan[0]["status"] == D.RN_OK, "a.7z.001 -> a.7z 可改名")
    ck(plan[1]["new"] == "a.7z" and plan[1]["status"] == D.RN_CONFLICT,
       "a.7z.002 也算出 a.7z，判为冲突")
    ck(plan[2]["status"] == D.RN_SAME, "b.txt 无变化")

    print("== 8. 真实改名 + 撤销（重名那个跳过） ==")
    plan = D.rename_plan(paths, {"words": ["删"], "ext": "mp4"})
    ok, errs = D.rename_execute(plan)
    ck(len(ok) == 2 and not errs, "撞名的那个被跳过，成功 %d 个" % len(ok))
    ck(sorted(os.listdir(tmp)) == ["a.7z.002", "a.7z.mp4", "b.mp4"],
       "目录内容符合预期：%s" % sorted(os.listdir(tmp)))
    n, e = D.rename_undo(ok)
    ck(n == 2 and not e, "撤销 2 个成功")
    ck(sorted(os.listdir(tmp)) == sorted(names), "文件名已还原：%s" % sorted(os.listdir(tmp)))

    print("== 8.5 重名自动加序号 ==")
    plan = D.rename_plan(paths, {"words": ["删"], "ext": "mp4", "auto_index": True})
    names_new = [r["new"] for r in plan]
    ck(names_new == ["a.7z.mp4", "a.7z (1).mp4", "b.mp4"],
       "三个文件都拿到可用名字：%s" % names_new)
    ck(all(r["status"] == D.RN_OK for r in plan), "全部可执行")
    ok, errs = D.rename_execute(plan)
    ck(len(ok) == 3 and not errs, "3 个都改成功")
    D.rename_undo(ok)
    ck(sorted(os.listdir(tmp)) == sorted(names), "已还原")

    print("== 9. 两个文件分别改后缀（互不影响） ==")
    for n in ["a.txt", "b.txt"]:
        with open(os.path.join(tmp, n), "w") as f:
            f.write(n)
    plan = D.rename_plan([os.path.join(tmp, "a.txt"), os.path.join(tmp, "b.txt")],
                         {"words": ["."], "ext": "dat", "name_only": True})
    ok, errs = D.rename_execute(plan)
    ck(len(ok) == 2 and not errs, "两个文件都改成 .dat 成功")
    ck(os.path.exists(os.path.join(tmp, "a.dat")) and os.path.exists(os.path.join(tmp, "b.dat")),
       "a.dat / b.dat 都在")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
if FAIL:
    print("有 %d 项失败：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
