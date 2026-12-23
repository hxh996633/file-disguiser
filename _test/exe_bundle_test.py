# -*- coding: utf-8 -*-
"""打包版验证：exe 内确实解出 7-Zip / CLI 用内置 7z 做 AES 打包 / 密码库落在 exe 同目录"""
import ctypes
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
EXE = os.path.join(PROJ, "dist", "文件伪装器.exe")
FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


print("== 1. exe 存在 ==")
ck(os.path.isfile(EXE), "找到了 dist\\文件伪装器.exe（%.1f MB）" %
   (os.path.getsize(EXE) / 1048576.0))

print("== 2. CLI 用内置 7-Zip 做 AES 打包 ==")
work = tempfile.mkdtemp(prefix="fd_exe_")
try:
    carrier = os.path.join(work, "c.mp4")
    with open(carrier, "wb") as f:
        f.write(os.urandom(40000))
    src = os.path.join(work, "s.txt")
    with open(src, "w", encoding="utf-8") as f:
        f.write("packed-by-bundled-7z\n" * 20)
    out = os.path.join(work, "o.mp4")
    r = subprocess.run([EXE, "pack", carrier, src, "-o", out,
                        "-p", "Pw123456", "--aes"],
                       capture_output=True, timeout=180)
    ck(os.path.isfile(out) and os.path.getsize(out) > 40000,
       "AES 伪装文件已生成（returncode=%s）" % r.returncode)

    dstdir = os.path.join(work, "x")
    os.makedirs(dstdir, exist_ok=True)
    r2 = subprocess.run([EXE, "unzip", out, "-d", dstdir, "-p", "Pw123456"],
                        capture_output=True, timeout=180)
    got = os.path.join(dstdir, "s.txt")
    ck(os.path.isfile(got), "打包版自己解回来了（returncode=%s）" % r2.returncode)
    if os.path.isfile(got):
        with open(got, encoding="utf-8") as f:
            ck("packed-by-bundled-7z" in f.read(), "内容一致")
finally:
    shutil.rmtree(work, ignore_errors=True)

print("== 3. 运行时确实解出了内置 7-Zip / UnRAR ==")
p = subprocess.Popen([EXE])
found_7z = None
found_rar = None
try:
    for _ in range(30):
        time.sleep(1)
        for d in glob.glob(os.path.join(tempfile.gettempdir(), "_MEI*")):
            cand = os.path.join(d, "tools", "7z", "7z.exe")
            if os.path.isfile(cand):
                found_7z = cand
            rar = os.path.join(d, "tools", "rar", "UnRAR.exe")
            if os.path.isfile(rar):
                found_rar = rar
        if found_7z and found_rar:
            break
    ck(bool(found_7z), "临时解包目录里有 tools\\7z\\7z.exe：%s" % found_7z)
    if found_7z:
        ck(os.path.isfile(os.path.join(os.path.dirname(found_7z), "7z.dll")),
           "7z.dll 也在（否则 7z 跑不起来）")
        lic = os.path.join(os.path.dirname(found_7z), "License.txt")
        ck(os.path.isfile(lic), "License.txt 随包（LGPL 要求）")

    ck(bool(found_rar), "临时解包目录里有 tools\\rar\\UnRAR.exe：%s" % found_rar)
    if found_rar:
        ck(os.path.isfile(os.path.join(os.path.dirname(found_rar),
                                       "UnRAR-License.txt")),
           "UnRAR 许可证随包")
        r = subprocess.run([found_rar], capture_output=True, text=True,
                           errors="ignore", timeout=20)
        ck("UNRAR" in ((r.stdout or "") + (r.stderr or "")).upper(),
           "解出来的 UnRAR 能启动")

    print("== 3.5 打包版的窗口启用了拖放 ==")
    _u = ctypes.windll.user32
    _hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(h, l):
        if _u.IsWindowVisible(h):
            n = _u.GetWindowTextLengthW(h)
            b = ctypes.create_unicode_buffer(n + 2)
            _u.GetWindowTextW(h, b, n + 2)
            if "文件伪装器" in b.value:
                _hits.append(int(h))
        return True
    for _ in range(25):          # onefile 要解包几秒，窗口不会立刻出现
        _hits.clear()
        _u.EnumWindows(_cb, 0)
        if _hits:
            break
        time.sleep(1)
    ck(bool(_hits), "找到了打包版主窗口（共 %d 个）" % len(_hits))
    if _hits:
        _u.GetWindowLongPtrW.restype = ctypes.c_longlong
        _u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        ex = 0
        for _ in range(10):        # install() 是窗口建好后 200ms 才挂上去的
            ex = _u.GetWindowLongPtrW(ctypes.c_void_p(_hits[0]), -20)   # GWL_EXSTYLE
            if ex & 0x10:
                break
            time.sleep(0.5)
        ck(bool(ex & 0x10),
           "WS_EX_ACCEPTFILES 已设置（DragAcceptFiles 生效，能接拖入）exstyle=0x%x" % ex)

    print("== 4. 打开 exe 不生成 passwords.dat（3.0.2 起） ==")

    dist_vault = os.path.join(os.path.dirname(EXE), "passwords.dat")
    # 先确保 dist 里没有这份文件（有就删掉，模拟「只拷一个 exe」的干净现场）
    if os.path.isfile(dist_vault):
        os.remove(dist_vault)
    for _ in range(15):
        if os.path.isfile(dist_vault):
            break
        time.sleep(1)
    ck(not os.path.isfile(dist_vault),
       "打开 exe 后没有在它旁边生成 passwords.dat（本地没库就只读内置）")
    # 用只读诊断命令确认此刻用的是内置那份、且没落地
    probe = subprocess.run(
        [EXE, "vault"], capture_output=True, text=True, timeout=30)
    out = probe.stdout or ""
    ck("exists" in out and "no" in out.split("exists")[-1][:12],
       "vault 诊断报 exists=no（没有生成文件）实际 %r" % out.strip())
    ck("source" in out and "builtin" in out,
       "vault 诊断报 source=builtin（用的是 exe 内置那份）实际 %r" % out.strip())
finally:
    # 关掉窗口
    u = ctypes.windll.user32
    targets = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(h, l):
        if u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 2)
            u.GetWindowTextW(h, buf, n + 2)
            if "文件伪装器" in buf.value:
                targets.append(int(h))
        return True
    u.EnumWindows(cb, 0)
    for h in targets:
        u.PostMessageW(h, 0x0010, 0, 0)
    time.sleep(1.5)
    try:
        p.kill()
    except Exception:
        pass

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
