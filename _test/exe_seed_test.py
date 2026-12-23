# -*- coding: utf-8 -*-
"""v3.0.1 打包版验证：只拷一个 exe 到空文件夹，**密码看得到、但一个文件都不生成**。

用户明确要求「不要生成这个（passwords.dat）」，所以这里除了验证「读得到 43 条」，
还要验证「打开程序之后那个文件夹里还是只有 exe」。
"""
import ctypes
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
SEED = os.path.join(PROJ, "passwords.seed.dat")
FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


def count_items(path):
    with open(path, "rb") as f:
        raw = f.read()
    body = raw[5:] if raw[:5] in (b"FDPW2", b"FDPW1") else raw
    return json.loads(body.decode("utf-8")).get("items", []), raw


def run_vault(exe, cwd, env):
    """跑 `exe vault`，返回 {path/exists/source/items} 字典"""
    r = subprocess.run([exe, "vault"], cwd=cwd, env=env,
                       capture_output=True, timeout=180)
    out = (r.stdout or b"").decode("utf-8", "replace")
    if not out.strip():
        out = (r.stderr or b"").decode("utf-8", "replace")
    info = {"_raw": out, "_rc": r.returncode}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip()] = v.strip()
    return info


def close_windows(p, wait=2.0):
    u = ctypes.windll.user32
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(h, l):
        if u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h)
            b = ctypes.create_unicode_buffer(n + 2)
            u.GetWindowTextW(h, b, n + 2)
            if "文件伪装器" in b.value:
                hits.append(int(h))
        return True

    u.EnumWindows(_cb, 0)
    for h in hits:
        u.PostMessageW(h, 0x0010, 0, 0)      # WM_CLOSE
    time.sleep(wait)
    try:
        p.kill()
    except Exception:
        pass


print("== 0. 前提：exe 与内置快照都在 ==")
ck(os.path.isfile(EXE), "dist\\文件伪装器.exe 在（%.1f MB）"
   % (os.path.getsize(EXE) / 1048576.0 if os.path.isfile(EXE) else 0))
ck(os.path.isfile(SEED), "打包时生成了 passwords.seed.dat")
seed_items, _ = count_items(SEED) if os.path.isfile(SEED) else ([], b"")
seed_n = len(seed_items)
print("  内置条数 = %d" % seed_n)
ck(seed_n > 0, "内置快照里确实有密码（%d 条）" % seed_n)

work = tempfile.mkdtemp(prefix="fd_portable_")
try:
    appdata = os.path.join(work, "appdata")      # 空 %APPDATA%：断掉「从别处搬库」的路
    os.makedirs(appdata)
    env = os.environ.copy()
    env["APPDATA"] = appdata

    print("== 1. 空文件夹只有 exe：读得到密码，但不生成 passwords.dat ==")
    portable = os.path.join(work, "portable")
    os.makedirs(portable)
    exe_copy = os.path.join(portable, "文件伪装器.exe")
    shutil.copyfile(EXE, exe_copy)
    ck(sorted(os.listdir(portable)) == ["文件伪装器.exe"],
       "这个文件夹里干干净净，只有 exe")

    info = run_vault(exe_copy, portable, env)
    print("  " + " | ".join(l.strip() for l in info["_raw"].splitlines()))
    ck(info.get("items") == str(seed_n), "命令行读到 %s 条（应为 %d）"
       % (info.get("items"), seed_n))
    ck(info.get("source") == "builtin", "来源是 exe 内置那份（source=%s）"
       % info.get("source"))
    ck(info.get("exists") == "no", "命令行报告「本地库不存在」")
    ck(sorted(os.listdir(portable)) == ["文件伪装器.exe"],
       "**跑完 exe 之后文件夹里还是只有 exe**（没有 passwords.dat）")

    print("== 2. 真的打开界面，也不会生成文件 ==")
    p = subprocess.Popen([exe_copy], cwd=portable, env=env)
    win = 0
    _u = ctypes.windll.user32
    for _ in range(40):
        time.sleep(1)
        hits = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(h, l):
            if _u.IsWindowVisible(h):
                n = _u.GetWindowTextLengthW(h)
                b = ctypes.create_unicode_buffer(n + 2)
                _u.GetWindowTextW(h, b, n + 2)
                if "文件伪装器" in b.value:
                    hits.append(int(h))
            return True

        _u.EnumWindows(_cb, 0)
        if hits:
            win = len(hits)
            break
    ck(win > 0, "界面起来了（%d 个窗口）" % win)
    time.sleep(4)                                # 多等一会儿，看它会不会偷偷落盘
    ck(not os.path.exists(os.path.join(portable, "passwords.dat")),
       "**界面打开 + 等 4 秒，仍然没有 passwords.dat**")
    ck(not os.path.isfile(os.path.join(appdata, "FileDisguiser", "passwords.dat")),
       "也没往 %APPDATA% 写一份")
    _mei = None
    for d in os.listdir(tempfile.gettempdir()):
        if d.startswith("_MEI"):
            cand = os.path.join(tempfile.gettempdir(), d, "passwords.seed.dat")
            if os.path.isfile(cand):
                _mei = cand
                break
    ck(bool(_mei), "内置库确实在解包目录里（只读源）：%s" % _mei)
    close_windows(p)

    print("== 3. 已有本地库：本地优先、不覆盖 ==")
    keep = os.path.join(work, "keep")
    os.makedirs(keep)
    keep_exe = os.path.join(keep, "文件伪装器.exe")
    shutil.copyfile(EXE, keep_exe)
    mine = [{"name": "mine-only", "pwd": "keep-this", "note": "用户的",
             "used": 9, "hits": 4}]
    mine_path = os.path.join(keep, "passwords.dat")
    body = json.dumps({"version": 1, "items": mine}, ensure_ascii=False).encode("utf-8")
    with open(mine_path, "wb") as f:
        f.write(b"FDPW2" + body)
    before = open(mine_path, "rb").read()

    info2 = run_vault(keep_exe, keep, env)
    print("  " + " | ".join(l.strip() for l in info2["_raw"].splitlines()))
    ck(info2.get("source") == "file", "用的是本地 passwords.dat（source=%s）"
       % info2.get("source"))
    ck(info2.get("items") == "1", "只有用户那 1 条（items=%s）" % info2.get("items"))
    ck(open(mine_path, "rb").read() == before, "本地库一个字节没被内置库替换")

    print("== 4. 本地空库（0 条）：内置库不许顶上来 ==")
    with open(mine_path, "wb") as f:
        f.write(b"FDPW2" + json.dumps({"version": 1, "items": []}).encode("utf-8"))
    info3 = run_vault(keep_exe, keep, env)
    ck(info3.get("items") == "0", "读到 0 条（items=%s）" % info3.get("items"))
    ck(info3.get("source") == "file", "仍然算「有本地库」")
finally:
    shutil.rmtree(work, ignore_errors=True)

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
