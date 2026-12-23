# -*- coding: utf-8 -*-
"""验证 3.1 自存储：密码写回 exe 尾缀区的纯函数正确性。

源码模式（非 frozen）下 _self_exe_path() 返回 ""，所以这里不真读真写 exe，
只测那几个不依赖 exe 的纯函数：_self_build_tail / _self_cut_len / _self_mark_pending 回退。
"""
import os
import sys
import json
import struct
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import disguise_app as D

FAIL = []


def ck(cond, msg):
    if cond:
        print("  OK   %s" % msg)
    else:
        print("  FAIL %s" % msg)
        FAIL.append(msg)


print("== 1. 尾缀拼装与裁切往返 ==")
items = [{"name": "a.com", "pwd": "p1", "note": "", "used": 2, "hits": 1},
         {"name": "中文", "pwd": "密码·含特殊字符", "note": "备注", "used": 0, "hits": 0}]

tail = D._self_build_tail(items)
ck(tail[-4 - len(D.SELF_MAGIC):-4] == D.SELF_MAGIC, "长度字段之前就是 FDSELF（布局正确）")
# 布局：payload + FDSELF + u32(len)
(n,) = struct.unpack("<I", tail[-4:])
payload = tail[:n]
ck(n == len(payload), "长度字段和 payload 一致（%d == %d）" % (n, len(payload)))
ck(tail[n:n + len(D.SELF_MAGIC)] == D.SELF_MAGIC, "magic 正好在 payload 之后")
obj = json.loads(payload.decode("utf-8"))
ck(len(obj["items"]) == 2, "payload 能解回 2 条")
ck(obj["items"][1]["pwd"] == "密码·含特殊字符", "中文/特殊字符原样保留")

# 模拟一个"带旧尾缀的 exe 字节流"，测裁切
print("== 2. 裁掉旧尾缀 ==")
fake_exe_body = b"FAKEEXEBODY" * 100
old_tail = D._self_build_tail([{"name": "old", "pwd": "x", "note": "", "used": 0, "hits": 0}])
blob = fake_exe_body + old_tail
cut = D._self_cut_len(blob)
ck(cut == len(fake_exe_body), "裁切后正好回到原 exe 长度（%d）" % cut)
ck(blob[:cut] == fake_exe_body, "裁切内容一致")

# 没有旧尾缀时，裁切返回原长
print("== 3. 无旧尾缀时不误裁 ==")
blob2 = fake_exe_body + b"\x00" * 20   # 尾部随便塞点东西，但不是 FDSELF
ck(D._self_cut_len(blob2) == len(blob2), "没有 FDSELF 尾缀时返回原长")

# 尾部恰好是 FDSELF 但不完整（防越界/防误判）
print("== 4. 畸形尾缀不崩、不误裁 ==")
for bad in [b"", D.SELF_MAGIC, D.SELF_MAGIC + b"\x01\x00\x00",
            b"x" + D.SELF_MAGIC + b"\xff\xff\xff\xff"]:
    try:
        r = D._self_cut_len(fake_exe_body + bad)
        ck(r >= len(fake_exe_body), "畸形尾缀处理不崩（返回 %d）" % r)
    except Exception as e:
        ck(False, "畸形尾缀抛异常：%r" % e)

print("== 5. 源码模式下 mark_pending 回退（不写 exe）==")
# 源码运行时 _self_exe_path() 是 ""，mark_pending 应返回 False（走明文回退）
ck(D._self_exe_path() == "", "源码模式 _self_exe_path 为空")
ck(D._self_mark_pending(items) is False, "源码模式 mark_pending 返回 False（回退明文）")
ck(D._journal_path() == "", "源码模式 journal 禁用（不写任何文件）")

# ---------------------------------------------------------------- 3.2 journal 兜底
print("== 6. journal：崩溃/被杀后的恢复（模拟 frozen 环境）==")
import shutil
jroot = tempfile.mkdtemp(prefix="fd_journal_")
fake_exe = os.path.join(jroot, "app.exe")
with open(fake_exe, "wb") as f:
    f.write(fake_exe_body)
old_frozen = getattr(sys, "frozen", None)
old_sys_exe = sys.executable
old_local = os.environ.get("LOCALAPPDATA")
os.environ["LOCALAPPDATA"] = os.path.join(jroot, "LocalAppData")
sys.frozen = True
sys.executable = fake_exe


def reset_self():
    D._pending_self_items = None
    D._journal_recovered = False


try:
    reset_self()
    ck(D._journal_path() == os.path.join(jroot, "LocalAppData", "FileDisguiser",
                                         "pending_vault.json"),
       "journal 在 %%LOCALAPPDATA%%\\FileDisguiser 下（不在 exe 旁边）")

    # 6.1 frozen 下 mark_pending 同时写 journal
    saved = [{"name": "新加的", "pwd": "journal-pwd", "note": "n", "used": 3, "hits": 2}]
    ck(D._self_mark_pending(saved) is True, "frozen 下 mark_pending 返回 True")
    ck(os.path.isfile(D._journal_path()), "journal 立刻落盘了")
    ck(not os.path.exists(fake_exe + ".self.tmp"), "写 journal 不在 exe 旁边留任何文件")
    back = D._journal_read()
    ck(back is not None and len(back) == 1 and back[0]["pwd"] == "journal-pwd"
       and back[0]["used"] == 3 and back[0]["hits"] == 2,
       "journal 读回同一条（含 used/hits）")

    # 6.2 journal 比 exe 尾缀新：vault_load 优先 journal，source 仍是 self
    with open(fake_exe, "wb") as f:
        f.write(fake_exe_body)
        f.write(D._self_build_tail([{"name": "old", "pwd": "old-tail-pwd",
                                     "note": "", "used": 0, "hits": 0}]))
    got = D.vault_load()
    ck(got[0]["pwd"] == "journal-pwd", "vault_load 优先 journal（不是 exe 里的旧尾缀）")
    ck(D.vault_source() == "self", "journal 存在时 vault_source 仍是 self")

    # 6.3 journal 绑定 exe 路径：别的 exe 拷贝不认这份 journal
    other_exe = os.path.join(jroot, "other.exe")
    shutil.copyfile(fake_exe, other_exe)
    sys.executable = other_exe
    ck(D._journal_read() is None, "别的路径的 exe 读不到这份 journal")
    ck(D.vault_load()[0]["pwd"] == "old-tail-pwd", "别的 exe 退回读自己的尾缀")
    sys.executable = fake_exe

    # 6.4 启动恢复：把 journal 变成待提交 + 清掉残留 .self.tmp
    reset_self()
    tmp_path = fake_exe + ".self.tmp"
    with open(tmp_path, "wb") as f:
        f.write(b"half-written")
    ck(D._recover_pending_on_start() is True, "启动时恢复出上次没写回的改动")
    ck(not os.path.exists(tmp_path), "残留的 .self.tmp 被清掉")
    ck(D._pending_self_items == D._normalize_items(saved), "恢复的改动挂成了待提交")
    ck(D._journal_recovered is True, "标记 journal_recovered（界面要提示）")

    # 6.5 journal 与尾缀内容一致 = 其实已写进去（helper 没来得及删）→ 清掉 journal，不重复提交
    reset_self()
    with open(fake_exe, "wb") as f:
        f.write(fake_exe_body)
        f.write(D._self_build_tail(saved))
    ck(D._recover_pending_on_start() is False, "内容和尾缀一致：不算未提交")
    ck(D._pending_self_items is None, "不挂待提交")
    ck(not os.path.isfile(D._journal_path()), "多余 journal 被清掉")

    # 6.6 journal 损坏 / 指向已不存在的 exe → 当作没有，不崩
    with open(D._journal_path(), "w", encoding="utf-8") as f:
        f.write("{broken json")
    ck(D._journal_read() is None, "坏 journal 读成 None 不崩")
    os.remove(D._journal_path())
    os.makedirs(os.path.dirname(D._journal_path()), exist_ok=True)
    with open(D._journal_path(), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "exe": os.path.join(jroot, "gone.exe"),
                   "items": saved}, f, ensure_ascii=False)
    ck(D._journal_read() is None, "别的 exe 的 journal 不认")
finally:
    reset_self()
    sys.executable = old_sys_exe
    if old_frozen is None:
        try:
            del sys.frozen
        except Exception:
            pass
    else:
        sys.frozen = old_frozen
    if old_local is None:
        os.environ.pop("LOCALAPPDATA", None)
    else:
        os.environ["LOCALAPPDATA"] = old_local
    shutil.rmtree(jroot, ignore_errors=True)

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
