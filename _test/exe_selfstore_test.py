# -*- coding: utf-8 -*-
"""端到端验证 3.2 自存储：退出写回 exe（PowerShell helper）+ journal 兜底 + 单实例 + 残留清理。

流程（模拟真实「加密码→退出」）：
1. 复制主 exe 到临时目录（英文名，避免 taskkill /IM 中文进程名的 GBK 匹配问题）；
2. 预置一个残留的 .self.tmp；启动主 exe GUI → 残留 tmp 应被清掉、不生成 passwords.dat / journal；
3. 再启动同一个 exe 的第二个实例 → 应立刻退出（单实例），第一个还活着；
4. 模拟 vault_save：_self_mark_pending 写内存 + journal；再 _commit_self_if_pending
   （传 GUI 的 PID 当「主程序进程」）→ 写 .self.tmp 并拉起 PowerShell helper；
5. 杀掉 GUI → helper 等进程退干净 → 替换 exe、删 journal；
6. 验证：exe 尾缀是新密码、journal/tmp 都没了、旁边没有 passwords.dat；
7. 用真 exe 的 `vault` 诊断（frozen）验证 journal 优先级：塞一份 journal → source=self /
   items=2 / journal=yes；删 journal → 回到尾缀 items=1 / journal=no。
"""
import os, sys, time, json, struct, shutil, subprocess, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]
import disguise_app as D

EXE = os.path.join(ROOT, "dist", "文件伪装器.exe")
PS1 = os.path.join(ROOT, "selfcommit_helper.ps1")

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
        (n,) = struct.unpack("<I", head[len(b"FDSELF"):])
        f.seek(-(len(b"FDSELF") + 4 + n), os.SEEK_END)
        payload = f.read(n)
    return json.loads(payload.decode("utf-8"))["items"]


work = tempfile.mkdtemp(prefix="fd_self_e2e_")
test_exe = os.path.join(work, "self.exe")
shutil.copy2(EXE, test_exe)
loc = os.path.join(work, "LocalAppData")
env = dict(os.environ)
env["LOCALAPPDATA"] = loc
journal_disk = os.path.join(loc, "FileDisguiser", "pending_vault.json")
journal = os.path.join(work, "pending_vault.json")      # 测试进程里打桩用的 journal 路径
tmp = test_exe + ".self.tmp"

# 测试进程里把「当前 exe」指到测试副本（源码模式默认没有 exe）
D._self_exe_path = lambda: test_exe
D._journal_path = lambda: journal
D._pending_self_items = None
D._journal_recovered = False

print("== 1. 启动主 exe GUI（预置残留 .self.tmp）==")
with open(tmp, "wb") as f:
    f.write(b"leftover-from-last-run")
gui = subprocess.Popen([test_exe], env=env)
t0 = time.time()
while time.time() - t0 < 12 and os.path.exists(tmp):
    time.sleep(0.2)
ck(gui.poll() is None, "GUI 起来了（还在跑）")
ck(not os.path.exists(tmp), "启动时清掉了残留的 .self.tmp")

print("== 2. 单实例：再启动一份同样的 exe ==")
second = subprocess.Popen([test_exe], env=env)
try:
    rc2 = second.wait(timeout=15)
except subprocess.TimeoutExpired:
    rc2 = None
ck(rc2 == 0, "第二个实例自己退出了（returncode=%r）" % (rc2,))
ck(gui.poll() is None, "第一个实例还活着")
ck(not os.path.exists(journal_disk), "只开界面不写 journal（不保存就不产生文件）")

print("== 3. 模拟 vault_save：journal + .self.tmp + 拉起 helper ==")
new_items = [{"name": "端到端新密码", "pwd": "e2e-committed-pwd", "note": "验证用",
              "used": 0, "hits": 7}]
ck(D._self_mark_pending(new_items) is True, "mark_pending 成功（内存 + journal）")
ck(os.path.isfile(journal), "journal 已落盘")
launched = D._commit_self_if_pending(pid=gui.pid)
ck(launched is True, "_commit_self_if_pending 发起了 helper")
ck(os.path.isfile(tmp), "tmp 写好了（%d 字节）" % (os.path.getsize(tmp) if os.path.isfile(tmp) else -1))

print("== 4. 杀掉 GUI（模拟主进程退出）==")
subprocess.run(["taskkill", "/F", "/IM", os.path.basename(test_exe)], capture_output=True)
deadline = time.time() + 45
done = False
while time.time() < deadline:
    try:
        cur = read_tail(test_exe)
    except Exception:
        cur = None
    if cur and cur[0].get("pwd") == "e2e-committed-pwd" and not os.path.exists(journal):
        done = True
        break
    time.sleep(0.3)
ck(done, "helper 在 GUI 退出后完成了替换（journal 已删）")

print("== 5. 验证结果 ==")
ck(not os.path.isfile(tmp), "tmp 已被 helper 消费（替换完成）")
ck(not os.path.exists(journal), "journal 已被 helper 删掉")
items_tail = read_tail(test_exe)
ck(items_tail is not None and items_tail[0]["pwd"] == "e2e-committed-pwd",
   "exe 尾缀里是新密码")
ck(not os.path.isfile(os.path.join(work, "passwords.dat")), "旁边没有生成 passwords.dat")
ck(sorted(os.listdir(work)) == ["LocalAppData", "self.exe"] or
   set(os.listdir(work)) <= {"LocalAppData", "self.exe"},
   "工作目录里只有 exe 和 LocalAppData：%s" % os.listdir(work))

print("== 6. frozen `vault` 诊断：journal 优先 ==")
r = subprocess.run([test_exe, "vault"], capture_output=True, text=True,
                   errors="replace", timeout=40, env=env)
out = r.stdout or ""
ck("source : self" in out, "替换后 vault 诊断 source=self")
ck("items  : 1" in out, "替换后读到 1 条（新密码）")
ck("journal: no" in out, "没有 journal")

# 伪造「崩溃留下的 journal」：真实 frozen 进程读它 → 比尾缀优先
os.makedirs(os.path.dirname(journal_disk), exist_ok=True)
os.remove(journal_disk) if os.path.isfile(journal_disk) else None
with open(journal_disk, "w", encoding="utf-8") as f:
    json.dump({"version": 1, "exe": test_exe,
               "items": [{"name": "a", "pwd": "journal-pwd-1", "note": "", "used": 0, "hits": 0},
                         {"name": "b", "pwd": "journal-pwd-2", "note": "", "used": 0, "hits": 0}]},
              f, ensure_ascii=False)
r = subprocess.run([test_exe, "vault"], capture_output=True, text=True,
                   errors="replace", timeout=40, env=env)
out = r.stdout or ""
ck("source : self" in out and "items  : 2" in out and "journal: yes" in out,
   "frozen 下 journal 优先于尾缀：%s" % " | ".join(out.splitlines()))
os.remove(journal_disk)
r = subprocess.run([test_exe, "vault"], capture_output=True, text=True,
                   errors="replace", timeout=40, env=env)
out = r.stdout or ""
ck("items  : 1" in out and "journal: no" in out, "删掉 journal 后回到尾缀那份")

shutil.rmtree(work, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for b in bad:
        print("  !! " + b)
    sys.exit(1)
