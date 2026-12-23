# -*- coding: utf-8 -*-
"""v3.3 一键解压 / 嵌套 / 分卷 / 并发试密码 / 版本号 / CLI 测试（非 GUI）"""
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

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


work = tempfile.mkdtemp(prefix="fd_smart_")
print("work:", work)


def w(rel, data):
    p = os.path.join(work, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


print("== 1. 文件名分类 / 版本号工具 ==")
ck(D.archive_kind_of("a.zip") == "zip", "a.zip → zip")
ck(D.archive_kind_of("A.RAR") == "rar", "A.RAR → rar（忽略大小写）")
ck(D.archive_kind_of("x.7z") == "7z", "x.7z → 7z")
ck(D.archive_kind_of("bk.7z.001") == "vol", "bk.7z.001 → vol（分卷第一卷）")
ck(D.archive_kind_of("bk.7z.002") == "", "bk.7z.002 → ''（后续卷不当入口）")
ck(D.archive_kind_of("bk.part1.rar") == "vol", "bk.part1.rar → vol")
ck(D.archive_kind_of("bk.part01.rar") == "vol", "bk.part01.rar → vol")
ck(D.archive_kind_of("bk.part2.rar") == "", "bk.part2.rar → ''")
ck(D.archive_kind_of("movie.mp4") == "", "movie.mp4 → ''")
ck(D._nested_stem("a.zip") == "a", "nest stem a.zip → a")
ck(D._nested_stem("bk.7z.001") == "bk", "nest stem bk.7z.001 → bk")
ck(D._nested_stem("bk.part1.rar") == "bk", "nest stem bk.part1.rar → bk")
ck(D._kind_of_volume_head("x.part1.rar") == "rar", "vol head .part1.rar → rar")
ck(D._kind_of_volume_head("x.zip.001") == "zip", "vol head .zip.001 → zip")
ck(D.version_tuple("v3.10.2") > D.version_tuple("v3.9"), "3.10.2 > 3.9（按数字不比字符串）")
ck(D.version_newer("v3.4", "3.3"), "v3.4 比 3.3 新")
ck(not D.version_newer("v3.3", "3.3"), "同版本不算新")
ck(not D.version_newer("v3.2", "3.3"), "v3.2 不比 3.3 新")

SEVEN = D.find_7z()
ck(bool(SEVEN), "找到 7-Zip")

print("== 2. 普通压缩包（未加密）==")
src = w("src/hello.txt", b"hello smart unpack\n")
plain = os.path.join(work, "plain.zip")
D.make_zip_py([src], plain)
out1 = os.path.join(work, "out1")
r = D.smart_unpack(plain, out1)
ck(r["ok"], "普通 zip 一键解开")
ck(os.path.isfile(os.path.join(out1, "hello.txt")), "文件真的解出来了")
ck(r["hit"] == "" and r["tried"] == 0, "未加密：tried=0、没有密码")
ck(r["layers"] == 1, "layers=1")

print("== 3. 加密伪装文件：自动用密码库试 ==")
disg = os.path.join(work, "disguised.bin")
D.pack(src, [src], disg, password="outerpw", aes=True)
ck(os.path.isfile(disg), "pack 生成伪装文件")
out2 = os.path.join(work, "out2")
r = D.smart_unpack(disg, out2, passwords=["nope", "outerpw"])
ck(r["ok"], "加密伪装文件一键解开")
ck(r["hit"] == "outerpw", "命中密码 outerpw")
ck(os.path.isfile(os.path.join(out2, "hello.txt")), "内容解出")
out2b = os.path.join(work, "out2b")
r = D.smart_unpack(disg, out2b, passwords=["nope1", "nope2"])
ck(not r["ok"], "密码全错 → 失败但不抛异常")
ck("不对" in r["msg"] or "密码" in r["msg"], "失败说明是密码不对：%s" % r["msg"])

print("== 4. 内层压缩包（套娃）==")
inner_src = w("nest/secret.txt", b"inner secret\n")
inner_zip = os.path.join(work, "nest_build", "inner.zip")
os.makedirs(os.path.dirname(inner_zip), exist_ok=True)
D.make_zip_7z([inner_src], inner_zip, password="innerpw", aes=True)
outer_src = w("nest/readme.txt", b"outer file\n")
outer_zip = os.path.join(work, "nest_build", "outer.zip")
D.make_zip_7z([inner_zip, outer_src], outer_zip, password="outerpw", aes=True)
disg2 = os.path.join(work, "nested_disguised.bin")
D.pack(src, [outer_zip], disg2, password="outerpw2", aes=True)
out3 = os.path.join(work, "out3")
r = D.smart_unpack(disg2, out3, passwords=["wrong", "outerpw2", "outerpw", "innerpw"])
ck(r["ok"], "外层解开")
# 三层：payload.zip（1）→ 其中的 outer.zip（2）→ 其中的 inner.zip（3）
ck(r["layers"] >= 3, "连内层一起解开 layers=%d" % r["layers"])
nest_secret = os.path.join(out3, "outer", "inner", "secret.txt")
ck(os.path.isfile(nest_secret), "内层文件在 out3/outer/inner/secret.txt")
ck(os.path.isfile(os.path.join(out3, "outer", "readme.txt")), "外层文件也在 out3/outer/")

print("== 5. 分卷（.7z.001）==")
if SEVEN:
    big = w("vol/random.bin", os.urandom(300 * 1024))
    vol_dir = os.path.join(work, "vol_build")
    os.makedirs(vol_dir, exist_ok=True)
    arc = os.path.join(vol_dir, "bk.7z")
    p = subprocess.run([SEVEN, "a", "-t7z", "-pvolpw", "-mhe=on", "-v100k", arc, big],
                       capture_output=True, **D.no_window_kwargs())
    ck(p.returncode == 0, "7-Zip 造分卷成功")
    parts = sorted(f for f in os.listdir(vol_dir) if f.startswith("bk.7z."))
    ck(len(parts) >= 2, "确实分成多卷：%s" % parts)
    head = os.path.join(vol_dir, "bk.7z.001")
    out4 = os.path.join(work, "out4")
    r = D.smart_unpack(head, out4, passwords=["bad", "volpw"])
    ck(r["ok"], "分卷第一卷一键解开")
    ck(r["hit"] == "volpw", "分卷命中密码")
    got = os.path.join(out4, "random.bin")
    ck(os.path.isfile(got) and open(got, "rb").read() == open(big, "rb").read(),
       "分卷解出的内容字节一致")
else:
    print("  （没有 7-Zip，跳过分卷）")

print("== 6. 并发试密码（B1）==")
if SEVEN:
    z = os.path.join(work, "many.zip")
    D.make_zip_7z([src], z, password="pw-at-29", aes=True)
    pwds = ["wrong-%02d" % i for i in range(29)] + ["pw-at-29"] + ["wrong-x%d" % i for i in range(10)]
    D._crack_workers_orig = D._crack_workers
    got_serial = D.crack_archive_password(z, pwds, workers=1)
    got_par = D.crack_archive_password(z, pwds, workers=4)
    ck(got_serial[0] == "ok" and got_serial[1] == "pw-at-29", "串行：命中")
    ck(got_par[0] == "ok" and got_par[1] == "pw-at-29", "并发 4 路：命中")
    ck(got_serial[2] == got_par[2] == 30, "并发返回的 tried 与串行一致（30）：%s / %s"
       % (got_serial[2], got_par[2]))
    miss_s = D.crack_archive_password(z, ["a1", "a2"], workers=1)
    miss_p = D.crack_archive_password(z, ["a1", "a2"], workers=4)
    ck(miss_s[0] == "miss" and miss_p[0] == "miss", "全错都是 miss")
    ck(D._crack_workers(5) == 1, "候选 <8 条保持串行（兼容旧日志）")
    ck(D._crack_workers(20) >= 2, "候选 20 条时才并发")
else:
    print("  （没有 7-Zip，跳过）")

print("== 7. CLI：unpack / crack / rename ==")
py = sys.executable
r = subprocess.run([py, os.path.join(ROOT, "disguise_app.py"), "unpack", disg,
                    "-d", os.path.join(work, "cli_out"), "-p", "outerpw"],
                   capture_output=True, text=True, encoding="utf-8", errors="ignore")
ck(r.returncode == 0 and "完成" in r.stdout, "CLI unpack 成功")
ck(os.path.isfile(os.path.join(work, "cli_out", "hello.txt")), "CLI unpack 解出文件")

r = subprocess.run([py, os.path.join(ROOT, "disguise_app.py"), "crack", plain],
                   capture_output=True, text=True, encoding="utf-8", errors="ignore")
ck(r.returncode == 0 and "没加密" in r.stdout, "CLI crack 普通包报未加密")

rn_dir = os.path.join(work, "rn")
os.makedirs(rn_dir, exist_ok=True)
f1 = os.path.join(rn_dir, "abc删.txt")
w("rn/abc删.txt", b"x")
r = subprocess.run([py, os.path.join(ROOT, "disguise_app.py"), "rename", rn_dir,
                    "--strip", "删", "--ext", "md"], capture_output=True, text=True,
                   encoding="utf-8", errors="ignore")
ck(r.returncode == 0 and "预览完成" in r.stdout and "1 个可改" in r.stdout, "CLI rename 预览")
ck(os.path.isfile(f1), "预览不真改名")
r = subprocess.run([py, os.path.join(ROOT, "disguise_app.py"), "rename", rn_dir,
                    "--strip", "删", "--ext", "md", "--apply"], capture_output=True,
                   text=True, encoding="utf-8", errors="ignore")
ck(r.returncode == 0 and os.path.isfile(os.path.join(rn_dir, "abc.md")), "CLI rename --apply 生效")

print()
print("通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for m in bad:
        print("  FAILED:", m)
shutil.rmtree(work, ignore_errors=True)
sys.exit(1 if bad else 0)
