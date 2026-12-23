# -*- coding: utf-8 -*-
"""WinRAR 助手（v2.2）：认出 WinRAR 要开哪个包 → 试密码 → 填回去

三段，默认只跑前两段：
  1. 纯逻辑：标题解析 / 提示文字解析 / 最近列表选包 / 按名字搜索 / 去重 / 试密码
  2. 界面：把 _WinRARHelper 建出来看控件和状态文案，再关掉
  3. 真机（python winrar_helper_test.py --real 才跑）：
     拉起 WinRAR 打开一个 -hp 加密包 → 认出密码框 → 试出密码 → 填回去 →
     WinRAR 自己把包打开（主窗口标题变成包名）

真机段会短暂弹出一个 WinRAR 窗口，跑完自己关掉，不碰你原本开着的那个。
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
REAL = "--real" in sys.argv
sys.argv = ["x"]
import disguise_app as D  # noqa: E402

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


TMP = tempfile.mkdtemp(prefix="fd_winrar_")
seven = D.find_7z()
print("7-Zip:", seven)


# ============================================================ 1. 纯逻辑
print("\n== 1. 从标题里认包 ==")
ck(D._strip_winrar_title(r"D:\a\b.rar - WinRAR") == r"D:\a\b.rar",
   "完整路径 + WinRAR 尾巴")
ck(D._strip_winrar_title("b.zip - WinRAR (加密)") == "b.zip", "括号状态标记")
ck(D._strip_winrar_title('"D:\\a\\c.7z" - WinRAR') == r"D:\a\c.7z", "带引号")
ck(D._strip_winrar_title("Desktop") == "", "不是压缩包 → 空")
ck(D._strip_winrar_title("WinRAR") == "", "光一个 WinRAR → 空")
ck(D._strip_winrar_title("") == "", "空标题 → 空")

print("\n== 2. 从密码框提示里认包 ==")
ck(D._archive_name_in_text("为加密的压缩文件输入密码 secret.rar 输入密码(&E)")
   == "secret.rar", "中文提示")
ck(D._archive_name_in_text("Enter password for the encrypted file a b.ZIP")
   == "b.ZIP", "英文提示，文件名带空格时取不到全名也认得出")
ck(D._archive_name_in_text("为加密的压缩文件输入密码") == "", "没有文件名 → 空")

print("\n== 2b. 路径必须和提示里的文件名对得上 ==")
ck(D.archive_matches_hint(r"C:\a\迷恋.7z", "为加密的压缩文件输入密码 迷恋.7z 输入密码")
   is True, "同名 → 认")
ck(D.archive_matches_hint(r"C:\a\别的.7z", "为加密的压缩文件输入密码 迷恋.7z 输入密码")
   is False, "不同名 → 不认（宁可不用，也不能拿错包去试）")
ck(D.archive_matches_hint(r"C:\a\X.7z", "输入密码 x.7z 输入密码") is True, "大小写不敏感")
ck(D.archive_matches_hint(r"C:\a\x.7z", "") is True, "提示里没名字时不否决")
ck(D.archive_matches_hint("", "输入密码 x.7z") is False, "空路径 → 不认")

print("\n== 3. 最近列表选包 ==")
real_a = os.path.join(TMP, "AAA.rar")
real_b = os.path.join(TMP, "BBB.zip")
for p in (real_a, real_b):
    open(p, "wb").write(b"x")
D.winrar_arc_history = lambda limit=300: [real_a, real_b, os.path.join(TMP, "gone.rar")]
got, rest = D._pick_archive_from_history("")
ck(got == real_a, "没给名字 → 最近那个：%s" % os.path.basename(got))
got, _ = D._pick_archive_from_history("bbb.ZIP")
ck(got == real_b, "按文件名找到（忽略大小写）：%s" % os.path.basename(got))
got, _ = D._pick_archive_from_history("ccc.rar")
ck(got == "", "找不到就返回空（绝不拿别的包顶替）")
got, _ = D._pick_archive_from_history(real_b)
ck(got == real_b, "给的是完整路径 → 直接用")

print("\n== 4. 按名字搜索（-hp 的包没进最近列表时要靠它）==")
nest = os.path.join(TMP, "深", "一层", "两层")
os.makedirs(nest, exist_ok=True)
deep_file = os.path.join(nest, "要找的.rar")
open(deep_file, "wb").write(b"x")
ck(D._search_file_by_name("要找的.rar", extra_dirs=[TMP]) == deep_file, "3 层内能找到")
ck(D._search_file_by_name("压根没有这个.rar", extra_dirs=[TMP]) == "",
   "找不到 → 空（限时 3 秒内返回）")

print("\n== 5. 密码去重 ==")
ck(D.dedup_passwords([{"pwd": "a"}, {"pwd": "a"}, {"pwd": ""}, {"pwd": "b"}])
   == ["a", "b"], "去空去重、保持顺序")
ck(D.dedup_passwords([]) == [], "空库 → 空")

print("\n== 6. 试密码流程 ==")
src = os.path.join(TMP, "s.txt")
open(src, "w", encoding="utf-8").write("winrar helper " * 40)
enc = os.path.join(TMP, "enc.zip")
subprocess.run([seven, "a", "-tzip", "-mem=AES256", "-pREALPWD9", enc, src],
               capture_output=True, **D.no_window_kwargs())
plain = os.path.join(TMP, "plain.zip")
subprocess.run([seven, "a", "-tzip", plain, src], capture_output=True,
               **D.no_window_kwargs())

kind, pwd, tried = D.crack_archive_password(enc, ["x1", "x2", "REALPWD9", "x3"], seven)
ck(kind == D.PT_OK and pwd == "REALPWD9" and tried == 3,
   "第 3 个命中 → %s / %s / %s" % (kind, D.mask_password(pwd), tried))

kind, pwd, tried = D.crack_archive_password(enc, ["x1", "x2"], seven)
ck(kind == "miss" and tried == 2, "都不对 → miss（试了 %d 个）" % tried)

kind, pwd, tried = D.crack_archive_password(plain, ["x1"], seven)
ck(kind == D.PT_OK and pwd == "", "没加密 → 直接放过，不白试")

notarc = os.path.join(TMP, "notarc.txt")
open(notarc, "w").write("hello")
kind, pwd, tried = D.crack_archive_password(notarc, ["x1"], seven)
ck(kind == D.PT_ERR, "不是压缩包 → err（%s）" % pwd)

flag = [False]
kind, pwd, tried = D.crack_archive_password(
    enc, ["x1", "x2", "x3", "x4"], seven,
    log=lambda m, t=None: flag.__setitem__(0, True))
ck(kind == "miss" and flag[0], "日志回调被调用过")

cancel = [True]
kind, pwd, tried = D.crack_archive_password(enc, ["x1", "x2", "x3"], seven, cancel=cancel)
ck(kind == "cancel" and tried == 0, "一上来就取消 → cancel")

print("\n== 7. WinRAR 状态探测 ==")
st = D.find_winrar_state()
need = {"running", "main_title", "main_hwnd", "pwd_hwnd", "pwd_hint",
        "want_name", "archive", "source", "candidates"}
ck(need <= set(st), "返回字段齐全")
ck(isinstance(st["running"], bool), "running 是布尔")
d = D._winrar_pwd_dialog()
ck(isinstance(d, dict) and "hwnd" in d and "hint" in d, "密码框探测返回统一结构")

# ============================================================ 2. 界面
print("\n== 8. 助手窗口 ==")
D.vault_path = lambda: os.path.join(TMP, "passwords.dat")
D.vault_save([{"name": "测试", "pwd": "REALPWD9", "note": "", "used": 0}])

app = D.DisguiserApp()
app.update()
app.vault = D.vault_load()
app.vault_refresh()
app.update()

h = D._WinRARHelper(app, app.vault)
app.update()
ck(h.title() == "WinRAR 助手", "窗口标题")
ck(h.btn_run.cget("text") == "自动试密码", "主按钮文案")
ck(h.btn_extract.cget("text") == "用试出的密码自己解压…", "解压按钮文案")
ck(h.var_feed.get() is True, "默认勾着「试出来自动填回」")
ck(h.var_watch.get() is False, "盯梢默认关着")
ck("WinRAR" in h.lbl_run.cget("text") or "没在运行" in h.lbl_run.cget("text"),
   "状态行有字：%s" % h.lbl_run.cget("text"))

# 界面上真的能走一遍：把包填进去，走 _handle_result 的 hit 分支
h.var_arc.set(enc)
h._handle_result(D.PT_OK, "REALPWD9", 3, 4, enc, False, None)
app.update()
ck("命中" in h.lbl_state.cget("text"), "命中后状态行：%s" % h.lbl_state.cget("text"))
ck(D.get_clipboard_text() == "REALPWD9", "命中后密码进了剪贴板")

h.var_arc.set(enc)
h._handle_result("miss", "", 4, 4, enc, False, None)
app.update()
ck("不对" in h.lbl_state.cget("text"), "都不对时的状态行：%s" % h.lbl_state.cget("text"))

h.var_arc.set(notarc)
h._handle_result(D.PT_ERR, "不是压缩包", 0, 4, notarc, False, None)
app.update()
ck("试不了" in h.lbl_state.cget("text"), "打不开时的状态行：%s" % h.lbl_state.cget("text"))

# 命中后到底走「填回 WinRAR」还是「自己解压」，两条路不能同时走
calls = []
h._do_extract = lambda p, pw, d: calls.append(("extract", p, d))
_orig_deliver = D.deliver_password_to_winrar
D.deliver_password_to_winrar = lambda pw: (calls.append(("feed", pw)), (True, "ok"))[1]
h._handle_result(D.PT_OK, "REALPWD9", 1, 4, enc, True, None)
ck(calls == [("feed", "REALPWD9")], "勾了自动填回 → 只填 WinRAR：%s" % calls)

calls[:] = []
h._handle_result(D.PT_OK, "REALPWD9", 1, 4, enc, True, os.path.join(TMP, "out"))
ck(calls == [("extract", enc, os.path.join(TMP, "out"))],
   "点了【自己解压】→ 只解压、不填 WinRAR：%s" % calls)
D.deliver_password_to_winrar = _orig_deliver      # 后面的真机段还要用真的

h.close()
app.update()
try:
    alive = bool(h.winfo_exists())
except Exception:
    alive = False
ck(not alive, "窗口已关闭")

# 密码库页上那个入口按钮在
ck(hasattr(app, "btn_vwin") and app.btn_vwin.cget("text") == "WinRAR 助手",
   "密码库页有【WinRAR 助手】按钮")

# ============================================================ 3. 盲试（不认包）
print("\n== 9. 认不出包 → 直接把密码喂给 WinRAR ==")
hb = D._WinRARHelper(app, app.vault)
app.update()

warns = []
_orig_warn = D.messagebox.showwarning
D.messagebox.showwarning = lambda *a, **k: warns.append(a[1] if len(a) > 1 else "")

# 9.1 没有密码框 → 不该硬试，要提示用户先把框弹出来
_orig_pwd_dlg = D._winrar_pwd_dialog      # 真机段还要用真的，用完必须还原
D._winrar_pwd_dialog = lambda: {"hwnd": None, "edit": 0, "btn": 0,
                               "edits": [], "hint": "", "desc": ""}
_orig_find_state = D.find_winrar_state
_EMPTY = {"running": False, "main_hwnd": 0, "main_title": "", "pwd_hwnd": 12345,
          "pwd_hint": "", "pwd_desc": "", "want_name": "", "archive": "",
          "source": "", "candidates": []}
D.find_winrar_state = lambda deep=True: dict(_EMPTY)   # 制造「彻底认不出包」
hb.var_arc.set("")
hb.state = {}
hb.run_crack(blind=True)
app.update()
ck(bool(warns) and "密码对话框" in warns[0], "没密码框时给出提示（%d 字）"
   % (len(warns[0]) if warns else 0))
ck(not hb.busy, "没密码框时不进忙碌状态")

# 9.2 有密码框 → 走 winrar_blind_try，不碰 7-Zip
D._winrar_pwd_dialog = lambda: {"hwnd": 12345, "edit": 0, "btn": 0,
                                "edits": [], "hint": "", "desc": ""}
seen = {}
_orig_blind = D.winrar_blind_try
_orig_crack = D.crack_archive_password


def _fake_blind(pwds, log=None, cancel=None, per_try=4.0):
    seen["pwds"] = list(pwds)
    if log:
        log("[1/%d] 第一条 … 不对" % len(pwds), "muted")
    return D.PT_OK, "REALPWD9", 2


def _no_crack(*a, **k):
    seen["used_7z"] = True
    return D.PT_ERR, "不该走这条路", 0


D.winrar_blind_try = _fake_blind
D.crack_archive_password = _no_crack
hb.var_arc.set("")                       # 故意不给包
hb.var_feed.set(True)
hb.run_crack(blind=True)
for _ in range(60):
    app.update()
    time.sleep(0.03)
    if not hb.busy:
        break
ck(seen.get("pwds") == ["REALPWD9"], "盲试用的是密码库里的密码：%s"
   % seen.get("pwds"))
ck(not seen.get("used_7z"), "盲试不碰 7-Zip")
ck("WinRAR 已接受这个密码" in hb.lbl_state.cget("text"),
   "命中后状态行：%s" % hb.lbl_state.cget("text"))
ck("自己会接着往下走" in hb.txt.get("1.0", "end"),
   "日志说明密码已经在 WinRAR 手里了")

# 9.2b 只要认得出包，哪怕调用方传了 blind=True 也必须走 7-Zip
seen.clear()
hb.var_arc.set(enc)
hb.state = {"pwd_hint": "enc.zip"}
hb.run_crack(blind=True)
for _ in range(60):
    app.update()
    time.sleep(0.03)
    if not hb.busy:
        break
ck(seen.get("used_7z") is True and not seen.get("pwds"),
   "认出包时不用盲试（盲试只在不知道包在哪时才有意义）：%s" % seen)

# 9.3 盲试全错
D.winrar_blind_try = lambda pwds, log=None, cancel=None, per_try=4.0: ("miss", "", len(pwds))
hb.var_arc.set("")
hb.state = {}
hb.run_crack(blind=True)
for _ in range(60):
    app.update()
    time.sleep(0.03)
    if not hb.busy:
        break
ck("不对" in hb.lbl_state.cget("text"), "盲试全错时的状态行：%s" % hb.lbl_state.cget("text"))

# 9.4 盯梢发现密码框：不自己拍板，交给 run_crack 按「认不认得出包」决定
D.winrar_blind_try = _orig_blind
D.crack_archive_password = _orig_crack
jumps = []
hb.run_crack = lambda **k: jumps.append(k)
hb._on_pwd_dialog({"archive": "", "pwd_hwnd": 999})
ck(jumps and jumps[0].get("force_feed") is True and "blind" not in jumps[0],
   "盯梢认不出包 → 交给 run_crack 自己判（archive 空时它会转盲试）：%s" % jumps)
ck("盲试" in hb.txt.get("1.0", "end"), "日志已提示要走盲试")
hb._on_pwd_dialog({"archive": enc, "pwd_hwnd": 999})
ck(len(jumps) == 2, "盯梢认得出包 → 正常按包试")

D.messagebox.showwarning = _orig_warn
D._winrar_pwd_dialog = _orig_pwd_dlg       # 不还原的话真机段会看到假密码框
D.find_winrar_state = _orig_find_state     # 同上

# ============================================================ 4. 最小化 / Win+D
print("\n== 10. 助手开着时按 Win+D，主窗口不能被锁在最小化 ==")


def pump(sec=0.35):
    end = time.time() + sec
    while time.time() < end:
        app.update()
        time.sleep(0.01)


hb.run_crack = D._WinRARHelper.run_crack     # 换掉 9.4 里的替身
app._winrar_helper = hb                       # 正常路径是 open_winrar_helper 记的
hb.grab_set()
pump()
ck(app.grab_current() is hb, "助手默认抓着模态：%s" % app.grab_current())

# Win+D 的真实效果：Tk 把抓着 grab 的 Toplevel 藏成 withdrawn，
# 以前这时候 grab 还挂在看不见的窗口上 → 主窗口再也还原不了
hb.withdraw()
pump()
ck(app.grab_current() is None,
   "窗口被藏起来时立刻放掉抓取（不放就会锁死主窗口）：%s" % app.grab_current())

# 主窗口还原 → 助手要跟着回来，并且把模态抓回去
app.deiconify()
app.event_generate("<Map>")
pump(0.6)
ck(hb.wm_state() == "normal", "主窗口回来后助手跟着显示：%s" % hb.wm_state())
ck(app.grab_current() is hb, "抓取自动恢复：%s" % app.grab_current())

# 用户主动把它藏起来（没动主窗口）时，看门狗不许自作聪明弹回来
hb.withdraw()
pump(0.2)
ck(app.grab_current() is None, "再藏一次，抓取照样放掉")
time.sleep(1.0)          # 跨过一次 800ms 的检查周期
pump(0.2)
ck(hb.wm_state() == "withdrawn",
   "没动主窗口时，被藏起来的助手不会自己蹦出来：%s" % hb.wm_state())
hb.deiconify()
pump(0.4)

# 同一套保险也挂在「新增/编辑密码」和「从库里挑一个」这两个对话框上
tmp = D.tk.Toplevel(app)
tmp.grab_set()
D.guard_modal_grab(tmp)
pump(0.15)
ck(app.grab_current() is tmp, "普通对话框挂上保险后照样抓着")
tmp.withdraw()
pump(0.2)
ck(app.grab_current() is None, "★ 对话框被藏起来也必须放掉抓取（同一个坑）")
tmp.destroy()

# 重复点入口按钮不该开出第二个助手
app._winrar_helper = hb
app.open_winrar_helper()
pump(0.2)
ck(app._winrar_helper is hb, "再点【WinRAR 助手】复用已有窗口，不叠新的")
hb.close()
app.destroy()

# ============================================================ 5. 真机
if REAL:
    print("\n== 11. 真机：让 WinRAR 自己把 -hp 包打开 ==")
    rar = r"C:\Program Files\WinRAR\Rar.exe"
    winrar = r"C:\Program Files\WinRAR\WinRAR.exe"
    pwd = "RealMachine-2026"
    work = os.path.join(HERE, "rarhelper")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    open(os.path.join(work, "in.txt"), "w", encoding="utf-8").write("real machine\n")
    arc = os.path.join(work, "hp.rar")
    subprocess.run([rar, "a", "-hp" + pwd, arc, os.path.join(work, "in.txt")],
                   capture_output=True, **D.no_window_kwargs())
    ck(os.path.isfile(arc), "造好 -hp 加密包")

    DETACHED = 0x00000008
    subprocess.Popen([winrar, arc], creationflags=DETACHED, close_fds=True)
    st = None
    end = time.time() + 30
    while time.time() < end:
        time.sleep(0.5)
        s = D.find_winrar_state()
        if s["pwd_hwnd"]:
            st = s
            break
    ck(bool(st), "认出 WinRAR 的密码框")
    if st:
        print("     提示文字：", st["pwd_hint"][:60])
        ck(st["want_name"].lower().endswith(".rar"), "从提示里认出了包名：%s"
           % st["want_name"])
        kind, hit, tried = D.crack_archive_password(arc, ["nope", pwd], D.find_7z())
        ck(kind == D.PT_OK and hit == pwd, "试出密码（第 %d 个）" % tried)
        ok, msg = D.deliver_password_to_winrar(pwd)
        ck(ok, "填回 WinRAR：%s" % msg)
        time.sleep(2.5)
        s2 = D.find_winrar_state()
        ck(s2["pwd_hwnd"] is None, "密码框已经关掉（说明密码被接受了）")
        ck("hp" in (s2["main_title"] or "").lower(),
           "WinRAR 已打开这个包，主窗口标题：%s" % s2["main_title"])
        # 收尾：关掉我们拉起来的那个窗口
        u = ctypes.windll.user32
        for hwnd in D._top_windows():
            if D._win_proc_name(hwnd) == "winrar.exe" and "hp" in (D._win_text(hwnd) or "").lower():
                u.PostMessageW(hwnd, 0x0010, 0, 0)     # WM_CLOSE

print("\n" + ("全部通过 ✔" if not FAIL else "失败 %d 项 ✘" % len(FAIL)))
for m in FAIL:
    print("  - " + m)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)
