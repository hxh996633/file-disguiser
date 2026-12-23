# -*- coding: utf-8 -*-
"""文档门禁：开发文档跟不上时，打包必须被拦住"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
sys.path.insert(0, PROJ)
import build_exe as B  # noqa: E402

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


real = B.DOC
print("== 1. 当前仓库状态 ==")
ver = B.app_version()
ck(bool(ver), "能从 disguise_app.py 读到版本号：%s" % ver)
ck(os.path.isfile(real), "开发文档存在：%s" % os.path.relpath(real, PROJ))
problems = B.check_doc()
print("  check_doc() =", problems)
ck(problems == [], "文档与代码同步（门禁放行）")

tmpdir = tempfile.mkdtemp(prefix="fd_doc_")
try:
    print("== 2. 文档不存在 ==")
    B.DOC = os.path.join(tmpdir, "不存在.md")
    p = B.check_doc()
    ck(any("缺少开发文档" in x for x in p), "拦住了：%s" % p)

    print("== 3. 文档没写版本号 / 章节缺失 ==")
    stale = os.path.join(tmpdir, "开发文档.md")
    with open(stale, "w", encoding="utf-8") as f:
        f.write("# 文件伪装器 · 开发文档\n\n随便写点东西。\n")
    B.DOC = stale
    p = B.check_doc()
    print("  ", p)
    ck(len(p) >= 3, "同时报出了版本号与章节缺失（%d 条）" % len(p))
    ck(any("版本号" in x for x in p), "报了版本号没同步")
    ck(any("当前版本" in x for x in p), "报了开头「当前版本」不对")
    ck(any("## 10. 变更记录" in x for x in p), "报了缺变更记录章节")

    print("== 4. 只改版本号不改文档，也要被拦住 ==")
    bad = os.path.join(tmpdir, "v2.md")
    with open(bad, "w", encoding="utf-8") as f:
        f.write("# 文档\n\n当前版本：**9.9**\n\n"
                "## 5. 关键机制\n## 7. 测试\n## 8. 发布流程\n## 10. 变更记录\n\nv9.9\n")
    B.DOC = bad
    p = B.check_doc()
    ck(any("不是 %s" % ver in x for x in p),
       "版本号对不上会被拦：%s" % p)

    print("== 5. 补全后放行 ==")
    ok = os.path.join(tmpdir, "ok.md")
    with open(ok, "w", encoding="utf-8") as f:
        f.write("# 文档\n\n当前版本：**%s**\n\n" % ver
                + "## 5. 关键机制\n## 7. 测试\n## 8. 发布流程\n## 10. 变更记录\n\n"
                + "### v%s（今天）\n- 测试\n" % ver)
    B.DOC = ok
    p = B.check_doc()
    ck(p == [], "完整对齐后通过：%s" % p)
finally:
    B.DOC = real

print("== 6. 打包脚本的开关 ==")
ck("--skip-doc" in open(os.path.join(PROJ, "build_exe.py"), encoding="utf-8").read(),
   "保留 --skip-doc 紧急通道")

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
