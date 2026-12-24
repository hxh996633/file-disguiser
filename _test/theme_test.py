# -*- coding: utf-8 -*-
"""主题切换：调色板一致性 / 切换后控件颜色 / 设置持久化 / 跟随系统识别 / 截图"""
import ctypes
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
sys.path.insert(0, PROJ)
import disguise_app as D  # noqa: E402

# 只读保护：界面起来会读密码库。万一将来哪条交互触发落盘，
# 也不能写回用户的真库 —— 这里指向副本，真库只读。
_repo_vp = D.vault_path()
import shutil as _sh, tempfile as _tf
_probe_dir = _tf.mkdtemp(prefix="fd_readonly_")
_probe_vault = os.path.join(_probe_dir, "passwords.dat")
if os.path.isfile(_repo_vp):
    try:
        _sh.copy2(_repo_vp, _probe_vault)
    except Exception:
        pass
D.vault_path = lambda: _probe_vault


FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


print("== 1. 调色板一致性 ==")
ck(not D.missing_keys(), "深色/浅色两套的键完全对应：%s" % (D.missing_keys() or "无缺项"))
ck(not D.palette_conflicts(), "颜色值没有跨角色重复：%s" % (D.palette_conflicts() or "无冲突"))
ck(len(D.DARK) >= 25, "调色板角色数 %d 个" % len(D.DARK))


print("== 2. 跟随系统能读到 Windows 设置 ==")
sys_theme = D.system_theme()
print("  system_theme() =", sys_theme, "（注册表 AppsUseLightTheme）")
ck(sys_theme in ("dark", "light"), "系统主题解析结果合法")
ck(D.resolve_theme("dark") == "dark" and D.resolve_theme("light") == "light"
   and D.resolve_theme("auto") == sys_theme, "auto 解析成系统主题")


OPS = ("background", "foreground", "activebackground", "selectbackground",
       "highlightbackground", "insertbackground")


def walk(w, out):
    for c in w.winfo_children():
        out.append(c)
        walk(c, out)
    return out


def stale(root, target):
    """切到 target 之后，不该再有「只属于另一套调色板的颜色」残留"""
    other = "light" if target == "dark" else "dark"
    other_vals = {v.lower() for v in D.PALETTES[other].values()}
    cur_vals = {v.lower() for v in D.PALETTES[target].values()}
    only_other = other_vals - cur_vals
    bad = []
    for w in walk(root, []):
        cls = ""
        try:
            cls = w.winfo_class()
        except Exception:
            continue
        if cls in ("TFrame", "TLabel", "TButton", "TEntry", "TCombobox", "TCheckbutton",
                   "Treeview", "TScrollbar", "TProgressbar"):
            continue
        for opt in OPS:
            try:
                v = w.cget(opt)
            except Exception:
                continue
            if isinstance(v, str) and v.lower() in only_other:
                bad.append((cls, opt, v))
    return bad


app = D.DisguiserApp()
app.update()
print("== 3. 启动时按保存的模式上色 ==")
ck(app._theme_name == D.current_palette_name(), "启动主题 = %s" % app._theme_name)
ck(app.cget("bg").lower() == D.PALETTES[app._theme_name]["BG"].lower(),
   "窗口底色跟调色板一致：%s" % app.cget("bg"))

print("== 4. 切到浅色 ==")
app.set_theme("light")
app.update()
time.sleep(0.2)
app.update()
ck(D.BG.lower() == D.LIGHT["BG"].lower(), "全局 BG 已换成浅色 %s" % D.BG)
ck(app.cget("bg").lower() == D.LIGHT["BG"].lower(), "窗口底色已变浅：%s" % app.cget("bg"))
ck(app.nb.cget("bg").lower() == D.LIGHT["NAV"].lower(),
   "侧栏底色已变浅：%s" % app.nb.cget("bg"))
sel_bg = app.nb._items[0]["lbl"].cget("bg")
ck(sel_bg.lower() == D.LIGHT["ACCENT_SOFT"].lower(),
   "侧栏选中项底色跟着换：%s" % sel_bg)
ck(app.txt_pack.cget("bg").lower() == D.LIGHT["INPUT_BG"].lower(),
   "日志框底色换成了浅色：%s" % app.txt_pack.cget("bg"))
bad = stale(app, "light")
ck(not bad, "没有残留深色：%s" % (bad[:4] or "无残留"))
w, h = app.winfo_width(), app.winfo_height()
x, y = app.winfo_rootx(), app.winfo_rooty()
app.attributes("-topmost", True)
app.update()
from PIL import ImageGrab  # noqa: E402
ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(os.path.join(HERE, "theme_light.png"))
print("  截图 _test/theme_light.png")

print("== 5. 切回深色 ==")
app.set_theme("dark")
app.update()
time.sleep(0.2)
app.update()
ck(app.cget("bg").lower() == D.DARK["BG"].lower(), "窗口底色回到深色：%s" % app.cget("bg"))
ck(app.txt_pack.cget("bg").lower() == D.DARK["INPUT_BG"].lower(),
   "日志框回到深色：%s" % app.txt_pack.cget("bg"))
bad = stale(app, "dark")
ck(not bad, "没有残留浅色：%s" % (bad[:4] or "无残留"))
ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(os.path.join(HERE, "theme_dark.png"))
print("  截图 _test/theme_dark.png")

print("== 6. 切到跟随系统 ==")
app.set_theme("auto")
app.update()
ck(app._theme_name == sys_theme, "auto 实际用的是 %s（= 系统主题 %s）" % (app._theme_name, sys_theme))
ck(app.theme_switch.mode == "auto", "顶栏切换器停在「跟随系统」")

print("== 7. 设置已落盘 ==")
sp = D.settings_path()
ck(os.path.isfile(sp), "设置文件已生成：%s" % sp)
with open(sp, encoding="utf-8") as f:
    data = json.load(f)
ck(data.get("theme") == "auto", "存的是 mode=auto：%s" % data)
ck(D.load_settings().get("theme") == "auto", "重新读出来还是 auto")

print("== 8. 主题切换不影响数据 ==")
ck(len(app.nb.pages) == 6, "六个页面都还在")
ck(app.lst.winfo_exists() and app.vtree.winfo_exists(), "控件没有被重建/销毁")

print("== 9. 跟随系统：系统变了要自动跟上 ==")
app.set_theme("auto")
app.update()
real_sys = D.system_theme()
fake = "light" if real_sys == "dark" else "dark"
_orig = D.system_theme
D.system_theme = lambda: fake          # 假装系统切到了另一个模式
try:
    app._tick_theme()                  # 模拟 3 秒一次的轮询
    app.update()
    ck(app._theme_name == fake,
       "系统切到 %s 后，程序自动跟着变成 %s" % (fake, app._theme_name))
    ck(app.cget("bg").lower() == D.PALETTES[fake]["BG"].lower(),
       "界面真的重绘了：%s" % app.cget("bg"))
finally:
    D.system_theme = _orig
    app.set_theme("auto")
    app.update()
ck(app._theme_name == real_sys, "恢复成真实系统主题 %s" % real_sys)

app.destroy()

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
