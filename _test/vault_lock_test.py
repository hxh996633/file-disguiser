# -*- coding: utf-8 -*-
"""v3.1 密码库：明文写 exe 尾缀（自存储）下的可读性/兼容性。

- 源码模式（非 frozen）vault_save 退回写明文 FDPW2（方便开发/测试）；
- 老格式 FDENC1 / FDENC2（DPAPI）仍然能读（换机救库/历史兼容）；
- vault_readable 判定；
- vault_load 的优先级：尾缀 > 内置 > 旧 passwords.dat。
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


TMP = tempfile.mkdtemp(prefix="fd_vlock_")
VAULT = os.path.join(TMP, "passwords.dat")
D.vault_path = lambda: VAULT
D.settings_path = lambda: os.path.join(TMP, "settings.json")   # 别读真 settings
# 源码模式下没有 exe，强制 _self_exe_path 为空（本就为空），走明文回退
assert D._self_exe_path() == "", "这个测试必须在源码模式跑"


def mk(name, pwd, note="", used=0, hits=0):
    return {"name": name, "pwd": pwd, "note": note, "used": used, "hits": hits}


def wipe():
    for f in os.listdir(TMP):
        p = os.path.join(TMP, f)
        if os.path.isfile(p):
            os.remove(p)


# ---------------------------------------------------------------- 1 明文往返
print("== 1. 源码模式：明文 FDPW2 保存/读取往返 ==")
wipe()
items = [mk("老王", "demo-pass-q7z9", "现场那个包", used=2, hits=3)]
ok_save, msg = D.vault_save(items)
ck(ok_save, "保存成功：%s" % msg)
raw = open(VAULT, "rb").read()
ck(raw.startswith(D.PLAIN2_MAGIC), "文件头 FDPW2 明文：%r" % raw[:6])
ck(b"demo-pass" in raw, "内容是明文（不依赖钥匙）")

back = D.vault_load()
ck(len(back) == 1 and back[0]["pwd"] == "demo-pass-q7z9", "读回同一条")
ck(back[0]["hits"] == 3, "命中次数还在")

# ---------------------------------------------------------------- 2 老格式仍能读
print("\n== 2. 老格式 FDENC1 / FDENC2 仍能读（历史兼容） ==")
wipe()
payload = D.json.dumps({"version": 1, "items": [mk("old", "legacy-pwd")]},
                       ensure_ascii=False).encode("utf-8")
enc = D._dpapi(payload, protect=True, machine=False)
ck(enc is not None, "造得出账户级密文（本机 DPAPI 可用）")
open(VAULT, "wb").write(D.ENC_MAGIC + enc)
old = D.vault_load()
ck(len(old) == 1 and old[0]["pwd"] == "legacy-pwd",
   "FDENC1 老库读出来：%s" % (old or None))
ck(D.vault_readable(VAULT), "vault_readable 认这份老库")

# 机器级密文：账户级 scope 也能解（钥匙在系统上）
mt = D._dpapi(b"hello-machine", protect=True, machine=True)
ck(mt is not None and D._dpapi(mt, protect=False, machine=False) == b"hello-machine",
   "机器级密文可被任意 scope 解开")

# ---------------------------------------------------------------- 3 解不开的密文
print("\n== 3. 解不开的密文：vault_load 静默退回内置，不崩 ==")
wipe()
open(VAULT, "wb").write(D.ENC2_MAGIC + os.urandom(96))     # 别的机器上的密文
ck(not D.vault_readable(VAULT), "vault_readable 判为解不开")
loaded = D.vault_load()
seedn = len(D.builtin_vault_items())
ck(isinstance(loaded, list) and len(loaded) == seedn,
   "退回内置（%d 条）而不是抛错" % seedn)
ck(not D.vault_readable(os.path.join(TMP, "不存在.dat")), "不存在的文件也是 False")

# ---------------------------------------------------------------- 4 读取优先级
print("\n== 4. vault_load 优先级：尾缀 > 内置 > 旧 passwords.dat ==")
# 源码模式没有尾缀，所以是「内置 vs 旧 passwords.dat」：有明文库时用明文库
wipe()
D.vault_save([mk("本机", "local-pwd")])
loaded2 = D.vault_load()
ck(len(loaded2) == 1 and loaded2[0]["pwd"] == "local-pwd",
   "有可读的本地明文库 → 用它而不是内置")

# ---------------------------------------------------------------- 5 vault_readable 边界
print("\n== 5. vault_readable 边界 ==")
wipe()
open(VAULT, "wb").write(b"FDPW2" + b"not-json")
ck(not D.vault_readable(VAULT), "坏 JSON 判不可读")
open(VAULT, "wb").write(b"FDPW2" + D.json.dumps({"version": 1, "items": []}).encode())
ck(D.vault_readable(VAULT), "0 条但合法 JSON 判可读")
open(VAULT, "wb").write(b"")
ck(not D.vault_readable(VAULT), "空文件判不可读")

shutil.rmtree(TMP, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for b in bad:
        print("  !! " + b)
    sys.exit(1)
