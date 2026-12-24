# -*- coding: utf-8 -*-
"""端到端验证 3.5 更新助手：selfcommit_helper.ps1 的第 5 个参数 restart。

用真 exe 副本（英文名，避免中文进程名匹配问题）：
  A. restart=0：替换 exe、删 journal/tmp，不启动任何新进程（退出写库的老行为）
  B. restart=1：替换 exe 后自动把新 exe 启动起来；新 exe 尾部的自存密码库还在
"""
import os
import sys
import time
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]
import disguise_app as D

EXE = os.path.join(ROOT, "dist", "文件伪装器.exe")
PS1 = os.path.join(ROOT, "selfcommit_helper.ps1")
PS = D._powershell_exe() or "powershell.exe"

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


def read_tail(path):
    with open(path, "rb") as f:
        f.seek(-(len(b"FDSELF") + 4), os.SEEK_END)
        head = f.read(len(b"FDSELF") + 4)
        if head[:len(b"FDSELF")] != b"FDSELF":
            return None
        (n,) = __import__("struct").unpack("<I", head[len(b"FDSELF"):])
        f.seek(-(len(b"FDSELF") + 4 + n), os.SEEK_END)
        payload = f.read(n)
    return __import__("json").loads(payload.decode("utf-8"))["items"]


def has_proc(name):
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % name],
                       capture_output=True, text=True, errors="ignore")
    return name.lower() in (r.stdout or "").lower()


def kill_proc(name):
    subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)


def make_tmp(path, items):
    with open(EXE, "rb") as fi, open(path, "wb") as fo:
        fo.write(fi.read())
        fo.write(D._self_build_tail(items))


work = tempfile.mkdtemp(prefix="fd_upd_e2e_")
marker = [{"name": "更新保留", "pwd": "upd-keep-pwd", "note": "e2e", "used": 0, "hits": 3}]

print("== A. restart=0：只替换、不重启（原有行为）==")
exe0 = os.path.join(work, "upd0.exe")
tmp0 = exe0 + ".self.tmp"
journal0 = os.path.join(work, "journal0.json")
shutil.copy2(EXE, exe0)
make_tmp(tmp0, marker)
with open(journal0, "w", encoding="utf-8") as f:
    f.write("{}")
before = os.path.getsize(exe0)
r = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-WindowStyle", "Hidden", "-File", PS1,
                    "0", tmp0, exe0, journal0, "0"],
                   capture_output=True, timeout=90)
ck(r.returncode == 0, "助手退出码 0（实际 %r）" % r.returncode)
ck(not os.path.exists(tmp0), "tmp 已被替换消费")
ck(not os.path.exists(journal0), "journal 已删")
items0 = read_tail(exe0)
ck(items0 == marker, "upd0.exe 尾部是替换后的新密码库")
ck(not has_proc("upd0.exe"), "restart=0 没有把 exe 启动起来")

print("== B. restart=1：替换后自动启动新 exe ==")
exe1 = os.path.join(work, "upd1.exe")
tmp1 = exe1 + ".self.tmp"
journal1 = os.path.join(work, "journal1.json")
shutil.copy2(EXE, exe1)
make_tmp(tmp1, marker)
with open(journal1, "w", encoding="utf-8") as f:
    f.write("{}")
p = subprocess.Popen([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                      "-WindowStyle", "Hidden", "-File", PS1,
                      "0", tmp1, exe1, journal1, "1"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
deadline = time.time() + 40
gone = False
while time.time() < deadline:
    if not os.path.exists(tmp1) and not os.path.exists(journal1):
        gone = True
        break
    time.sleep(0.25)
ck(gone, "助手完成了替换并清掉 tmp / journal")
try:
    p.wait(timeout=10)
except Exception:
    pass
items1 = read_tail(exe1)
ck(items1 == marker, "upd1.exe 尾部仍是新密码库（替换没有丢尾缀）")

started = False
deadline = time.time() + 25
while time.time() < deadline:
    if has_proc("upd1.exe"):
        started = True
        break
    time.sleep(0.3)
ck(started, "restart=1 把新 exe 自动启动起来了（进程 upd1.exe 存在）")

# 新 exe 的 CLI 诊断：尾缀密码库读得到（说明这个被启动的 exe 是完整的）
env = dict(os.environ)
env["FD_SKIP_UPDATE"] = "1"
try:
    r = subprocess.run([exe1, "vault"], capture_output=True, text=True,
                       errors="replace", timeout=60, env=env)
    out = r.stdout or ""
except Exception as e:
    out = ""
    print("  （vault 诊断异常：%s）" % e)
ck("source : self" in out and "items  : 1" in out,
   "启动的新 exe 自带被保留的密码库：%s" % " | ".join((out or "").splitlines()))

kill_proc("upd1.exe")
kill_proc("upd0.exe")
deadline = time.time() + 10
while time.time() < deadline and has_proc("upd1.exe"):
    time.sleep(0.3)
time.sleep(0.5)
shutil.rmtree(work, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for b in bad:
        print("  !! " + b)
    sys.exit(1)
