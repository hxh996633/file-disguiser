# -*- coding: utf-8 -*-
"""验证：随包 7-Zip 可用 / 密码库固定在程序目录 / 旧库自动搬家 / AES 打包能用内置 7z"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import disguise_app as D

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


print("== 1. 随包 7-Zip 定位 ==")
seven = D.find_7z()
print("  find_7z() =", seven)
print("  app_dir   =", D.app_dir())
print("  bundle_dir=", D.bundle_dir())
ck(bool(seven) and "tools" in seven.replace("\\", "/") and "7z" in seven,
   "优先返回随包的 tools/7z/7z.exe")

print("== 1.5 随包 UnRAR 定位 ==")
unrar = D.find_unrar()
print("  find_unrar() =", unrar)
ck(bool(unrar) and "tools" in unrar.replace("\\", "/") and "rar" in unrar.lower(),
   "优先返回随包的 tools/rar/UnRAR.exe")
if unrar:
    r = subprocess.run([unrar], capture_output=True, text=True,
                       errors="ignore", timeout=20)
    banner = (r.stdout or "") + (r.stderr or "")
    print("  返回码 =", r.returncode, "首行 =", banner.strip().splitlines()[0] if banner.strip() else "")
    ck("UNRAR" in banner.upper(), "UnRAR 能正常启动并打印版本")
    ck(os.path.isfile(os.path.join(os.path.dirname(unrar), "UnRAR-License.txt")),
       "UnRAR 许可证随包附带")

print("== 2. 密码库在程序目录 ==")
vp = D.vault_path()
print("  vault_path() =", vp)
ck(os.path.dirname(os.path.abspath(vp)) == os.path.abspath(D.app_dir()),
   "密码库就在程序所在目录")

print("== 3. vault_path 只定位、绝不写盘（3.0.1 起删除自动搬家） ==")
tmp = tempfile.mkdtemp(prefix="fd_mig_")
try:
    appd = os.path.join(tmp, "app")
    os.makedirs(os.path.join(appd, "dist"), exist_ok=True)
    # 模拟旧版把库放在「dist 的上一层」：新逻辑下这不该被搬进 dist/
    legacy = os.path.join(appd, "passwords.dat")
    with open(legacy, "wb") as f:
        f.write(b'FDPW2{"version": 1, "items": [{"name": "old", "pwd": "x"}]}')
    # 把 app_dir 指到 dist/，调用 vault_path() 后，dist/ 里绝对不能多出库文件
    orig_app_dir = D.app_dir
    D.app_dir = lambda: os.path.join(appd, "dist")
    try:
        D.vault_path()
    finally:
        D.app_dir = orig_app_dir
    target = os.path.join(appd, "dist", "passwords.dat")
    ck(not os.path.isfile(target),
       "打开时不会把上一级目录的旧库复制进 dist/（不会生成文件）")
    ck(os.path.isfile(legacy), "上一级那份旧库原样不动")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("== 4. AES 打包（用随包 7z）+ 解压回验 ==")
work = tempfile.mkdtemp(prefix="fd_7z_")
try:
    carrier = os.path.join(work, "carrier.mp4")
    with open(carrier, "wb") as f:
        f.write(os.urandom(65536))
    src = os.path.join(work, "secret.txt")
    with open(src, "w", encoding="utf-8") as f:
        f.write("这是一个测试文件 hello-7z\n" * 50)
    out = os.path.join(work, "out.mp4")
    D.pack(carrier, [src], out, password="Test1234", aes=True)
    ck(os.path.isfile(out) and os.path.getsize(out) > 65536, "生成了伪装文件")

    res = D.detect_all(out)
    ck(bool(res), "能检测到尾部压缩包")
    dstdir = os.path.join(work, "x")
    os.makedirs(dstdir, exist_ok=True)
    ok, msg = D.extract_zip(out, dstdir, password="Test1234")
    if not ok:
        ok, msg = D.extract_with_7z(out, dstdir, password="Test1234")
    ck(ok, "用密码解压成功：%s" % msg)
    got = os.path.join(dstdir, "secret.txt")
    ck(os.path.isfile(got), "解出来的 secret.txt 在")
    if os.path.isfile(got):
        with open(got, encoding="utf-8") as f:
            ck("hello-7z" in f.read(), "内容校验通过")

    # 错密码必须失败
    dstdir2 = os.path.join(work, "y")
    os.makedirs(dstdir2, exist_ok=True)
    okbad, msgbad = D.extract_zip(out, dstdir2, password="wrong-pass")
    if okbad:
        okbad, msgbad = D.extract_with_7z(out, dstdir2, password="wrong-pass")
    leaked = os.path.isfile(os.path.join(dstdir2, "secret.txt"))
    ck(not okbad and not leaked, "错密码解不出来（%s）" % msgbad[:40])
finally:
    shutil.rmtree(work, ignore_errors=True)

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
