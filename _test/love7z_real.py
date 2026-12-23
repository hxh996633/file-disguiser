# -*- coding: utf-8 -*-
"""真机验证用户的场景：迷恋.7z 第一层「39 个密码全不对」那个 bug。

复刻路径：WinRAR 打开 迷恋.7z → 密码框弹出 → 盯梢拿到 deep=False 的状态（archive 空）
→ `_on_pwd_dialog` → 应该自己深搜认出包 → 走 7-Zip → 命中真实密码（用环境变量 FD_TEST_PWD 传入）。

密码库用**副本**，绝不写用户的真库。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]

import disguise_app as D

ARC = (r"C:\Users\Administrator\Videos\1\【SLG动态安卓】我对爵士萝莉的迷恋"
       r"My Jazzy Lolly Crush\迷恋\迷恋.7z")
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
WANT = os.environ.get("FD_TEST_PWD", "demo-pass-q7z9")

ok = 0
bad = []


def ck(cond, msg):
    global ok
    if cond:
        ok += 1
        print("  [ok] " + msg)
    else:
        bad.append(msg)
        print("  [FAIL] " + msg)


TMP = tempfile.mkdtemp(prefix="fd_love_")
vault_copy = os.path.join(TMP, "passwords.dat")
D.vault_path = lambda: vault_copy
# 自造 39 条同规模密码库（39 条正是用户当时库里被谎报成「全试过」的条数）：
# 前面 38 条假密码，最后一条是目标密码。这样测试不依赖用户库现在还剩什么内容。
D.vault_save([{"name": "旧密码 %d" % i, "pwd": "old-%02d-xxxx" % i,
               "note": "", "used": 0, "hits": 0} for i in range(1, 39)]
             + [{"name": "这个包", "pwd": WANT, "note": "", "used": 0, "hits": 1}])

# 用户那个包 2026-12-04 20:06 被他自己删掉了（整层 Videos\1 进了回收站）。
# 所以：原包在就用原包，不在就**现场造一个同构的**（中文名 + .7z + -mhe 连文件名
# 一起加密 + 密码取自真密码库），照样覆盖「deep=False 认不出 → 补深搜 → 7-Zip」这条路径。
if not os.path.isfile(ARC):
    arc_dir = os.path.join(TMP, "迷恋")
    os.makedirs(arc_dir, exist_ok=True)
    with open(os.path.join(TMP, "in.txt"), "w", encoding="utf-8") as f:
        f.write("regression fixture\n")
    ARC = os.path.join(arc_dir, "迷恋.7z")
    seven = D.find_7z()
    rc = subprocess.call([seven, "a", "-t7z", "-mhe=on", "-p" + WANT, "-y",
                          ARC, os.path.join(TMP, "in.txt")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("原包已不存在，现场造了一个同构的：%s（rc=%d）" % (ARC, rc))
    if rc != 0 or not os.path.isfile(ARC):
        print("  [x] 造包失败，本测试没法跑（先确认 tools/7z/7z.exe 在）")
        sys.exit(2)
    # 自造的包在 %TEMP% 里，而 `_search_file_by_name` 只扫桌面/下载/文档/视频那几个根。
    # 这里给搜索函数**追加一个根目录**（不改它的算法、深度、时限），等价于
    # 「用户的包正好放在某个会被扫到的文件夹里」—— 不然这条路径根本走不到 7-Zip。
    _orig_search = D._search_file_by_name

    def _search_with_tmp(name, extra_dirs=None, **kw):
        return _orig_search(name, [TMP] + list(extra_dirs or []), **kw)

    D._search_file_by_name = _search_with_tmp
    D._SEARCH_MEMO.clear()

# 先把残留的 WinRAR 全部关掉：上一次测试留下的实例会让 `WinRAR.exe 包` 变成
# 「交给已有实例处理」，密码框挂在一个我们没预期的地方，测出来的现象会飘
# （踩过：残留实例正在退出的那一瞬间，新弹的密码框跟着它一起没了，
#   投递就扑空 —— 这不是程序 bug，是测试没等干净）。
import ctypes as _ct
_ct.windll.user32.PostMessageW  # 触发一次加载，别在循环里反复 windll


def _winrar_pids():
    """返回还在跑的 WinRAR.exe 进程号（tasklist 输出是 GBK，只认 ASCII 名）。"""
    try:
        out = subprocess.check_output(["tasklist", "/FI", "IMAGENAME eq WinRAR.exe"],
                                      stderr=subprocess.DEVNULL)
        txt = out.decode("gbk", "ignore")
        return [ln.split()[1] for ln in txt.splitlines()
                if ln.lower().startswith("winrar.exe")]
    except Exception:
        return []


for _w in D._top_windows():
    if D._win_proc_name(_w) == "winrar.exe":
        _ct.windll.user32.PostMessageW(_w, 0x0010, 0, 0)
for _ in range(20):                     # 最多等 4 秒，等它们真的退干净
    time.sleep(0.2)
    if not _winrar_pids():
        break
print("残留 WinRAR 已清空：%s" % (_winrar_pids() or "无"))

vault = D.vault_load()
print("密码库副本 %d 条，含目标密码：%s"
      % (len(vault), any(v["pwd"] == WANT for v in vault)))
ck(any(v["pwd"] == WANT for v in vault), "密码库里确实有 %s" % WANT)

# 清空剪贴板：WinRAR 会盯着剪贴板自动用密码，残留会让"投递"这一步看起来扑空
D.clear_clipboard()
time.sleep(0.3)

# 顺序很重要：**先建主窗口和助手，再拉 WinRAR**。
# 反过来（先把密码框弹出来、再建 Tk 窗口）会让 WinRAR 那个框消失 ——
# 那是测试脚本的副作用，不是用户的实际流程（用户是助手开着，WinRAR 后弹框）。
app = D.DisguiserApp()
app.update()
app.vault = vault
app.vault_refresh()
app.update()
h = D._WinRARHelper(app, vault)
app.update()

print("\n拉起 WinRAR 打开 迷恋.7z ...")
p = subprocess.Popen([WINRAR, ARC])
d = {"hwnd": 0}
for _ in range(60):
    time.sleep(0.3)
    d = D._winrar_pwd_dialog()
    if d["hwnd"]:
        break
ck(bool(d["hwnd"]), "WinRAR 密码框已弹出 hwnd=%s" % d["hwnd"])
if p.poll() is not None:
    print("   [warn] 新起的 WinRAR 立刻退出 → 包被交给了别的实例，本轮现象不可信")
print("   提示：%r" % (d.get("hint") or "")[:70])
ck("迷恋.7z" in (d.get("hint") or ""), "提示里有文件名 迷恋.7z")

# 盯梢视角：deep=False，ArcHistory 里没有这个包 → archive 应该是空的
shallow = D.find_winrar_state(deep=False)
print("   deep=False: archive=%r  want_name=%r  source=%r"
      % (shallow.get("archive"), shallow.get("want_name"), shallow.get("source")))

t0 = time.time()
h._on_pwd_dialog(shallow)          # 盯梢发现新密码框时就是这么调的
trace = []
for _ in range(300):
    app.update()
    time.sleep(0.03)
    trace.append((round(time.time() - t0, 2), D._winrar_pwd_dialog()["hwnd"],
                  h.lbl_state.cget("text")))
    if not h.busy and h.lbl_state.cget("text") not in ("", "正在试…"):
        break
dt = time.time() - t0
print("--- 密码框时间线 ---")
last = object()
for t, hw, stt in trace:
    if (hw, stt) != last:
        print("   +%.2fs 框=%s 状态=%s" % (t, hw, stt))
        last = (hw, stt)

log = h.txt.get("1.0", "end")
print("\n--- 日志 ---")
print(log.strip()[-700:])
print("--- 状态行：%s（耗时 %.1fs）---" % (h.lbl_state.cget("text"), dt))

ck("迷恋.7z" in log and "开始试" in log, "认出了包，按名字走 7-Zip（不是盲试）")
ck("盲试" not in log and "认不出包" not in log, "没有退化成盲试")
ck("已填进 WinRAR" in h.lbl_state.cget("text") or "命中" in h.lbl_state.cget("text"),
   "状态行显示填回成功：%s" % h.lbl_state.cget("text"))
ck("密码已填进 WinRAR" in log, "日志确认密码真的写进了 WinRAR（不是靠剪贴板兜底）")
ck(h.last_pwd == WANT, "命中的密码就是 %s（实际 %s）"
   % (WANT, D.mask_password(h.last_pwd or "")))
ck(dt < 8, "整轮 %.1fs 内完成（盲试 39 条要 45s+，一眼能看出走的是快路）" % dt)

# WinRAR 那边应该已经把包打开了
time.sleep(2.0)
st2 = D.find_winrar_state(deep=False)
ck(not st2.get("pwd_hwnd"), "密码被接受，密码框自己关了")
ck("迷恋" in (st2.get("main_title") or ""), "WinRAR 已打开该包：%s" % st2.get("main_title"))

# 收尾
h.close()
app.destroy()
try:
    for x in D._top_windows():
        if D._win_proc_name(x) == "winrar.exe":
            import ctypes
            ctypes.windll.user32.PostMessageW(x, 0x0010, 0, 0)
except Exception:
    pass
time.sleep(0.5)
if p.poll() is None:
    p.terminate()
shutil.rmtree(TMP, ignore_errors=True)

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
for m in bad:
    print("  FAIL: " + m)
