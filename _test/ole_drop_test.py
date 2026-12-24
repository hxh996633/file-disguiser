# -*- coding: utf-8 -*-
"""OLE 拖放（IDropTarget）：注册成功、悬停高亮、离开恢复、Drop 解析 CF_HDROP

真实资源管理器拖拽没法在脚本里自动完成，这里直接调注册给 OLE 的那张
COM vtable 上的回调（DragEnter / DragOver / DragLeave / Drop），并造一个
最小 IDataObject（只实现 vtable[3] GetData → CF_HDROP）验证：
  · RegisterDragDrop 返回 S_OK
  · 拖到卡片上 → 卡片描边变 ACCENT；拖到另一张 → 前一张恢复、后一张高亮
  · 拖到侧栏/空白 → 全部恢复
  · DragLeave → 恢复
  · Drop → 文件落进对应区域、悬停清掉、短闪后描边恢复
"""
import ctypes
import os
import shutil
import struct
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
sys.path.insert(0, PROJ)
import disguise_app as D  # noqa: E402

# 只读保护：界面起来会读密码库，测试不能碰真库
_repo_vp = D.vault_path()
_probe_dir = tempfile.mkdtemp(prefix="fd_ole_ro_")
_probe_vault = os.path.join(_probe_dir, "passwords.dat")
if os.path.isfile(_repo_vp):
    try:
        shutil.copy2(_repo_vp, _probe_vault)
    except Exception:
        pass
D.vault_path = lambda: _probe_vault

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


def pump(app, n=10, dt=0.03):
    for _ in range(n):
        app.update()
        time.sleep(dt)


def make_hdrop(paths):
    """按 DROPFILES 结构造一个真 HGLOBAL（ReleaseStgMedium 会负责 GlobalFree）"""
    data = b"".join((p + "\0").encode("utf-16-le") for p in paths) + b"\0\0"
    header = 20
    total = header + len(data)
    k = ctypes.windll.kernel32
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    h = k.GlobalAlloc(0x0042, total)       # GMEM_MOVEABLE | GMEM_ZEROINIT
    ptr = k.GlobalLock(h)
    ctypes.memmove(ptr, struct.pack("<IiiII", header, 0, 0, 0, 1), header)
    ctypes.memmove(ptr + header, data, len(data))
    k.GlobalUnlock(h)
    return h


def build_fake_dataobj():
    """最小 IDataObject：vtable[3] GetData 返回当前要拖的文件列表"""
    state = {"paths": []}
    GETDATA = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                 ctypes.POINTER(D._OleFormatEtc),
                                 ctypes.POINTER(D._OleStgMedium))

    def getdata(this, fmt, stg):
        if not fmt or fmt.contents.cfFormat != 15 or fmt.contents.tymed != 1:
            return -2147467262            # E_NOINTERFACE
        h = make_hdrop(state["paths"])
        stg.contents.tymed = 1            # TYMED_HGLOBAL
        stg.contents.hGlobal = h
        stg.contents.pUnkForRelease = None
        return 0

    gd = GETDATA(getdata)
    vtbl = (ctypes.c_void_p * 12)()
    vtbl[3] = ctypes.cast(gd, ctypes.c_void_p).value
    com = D._OleComObject(lpVtbl=ctypes.addressof(vtbl))
    # 保持 gd / vtbl / com 引用
    return state, gd, vtbl, com


tmp = tempfile.mkdtemp(prefix="fd_ole_")
f1 = os.path.join(tmp, "normal.txt")
f2 = os.path.join(tmp, "中文 文件.txt")
for p in (f1, f2):
    with open(p, "wb") as f:
        f.write(b"x")

app = D.DisguiserApp()
pump(app, 14)
state, _gd, _vtbl, _com = build_fake_dataobj()
dobj = ctypes.addressof(_com)
cb = app.drop._ole_cbs


def pt_of(widget):
    x = widget.winfo_rootx() + widget.winfo_width() // 2
    y = widget.winfo_rooty() + widget.winfo_height() // 2
    return (y << 32) | (x & 0xffffffff), x, y


def outer(zone):
    z = app.drop_zones[zone]
    return z.master if z.master is not None else z


print("== 1. OLE 拖放目标已注册 ==")
ck(app.drop.ok, "WM_DROPFILES 兜底通道已装上")
ck(app.drop.ole_ok, "RegisterDragDrop 成功（OLE IDropTarget 可用）hr=%s" % getattr(app.drop, "_ole_hr", None))
ck(len(app.drop._ole_cbs) == 7, "COM vtable 7 个入口齐全（IUnknown 3 + IDropTarget 4）")

print("== 2. IUnknown 基本行为 ==")
this_val = 0x12345678
ppv = ctypes.c_void_p()
hriid = (ctypes.c_byte * 16).from_buffer_copy(D.FileDropTarget.IID_IDROPTARGET)
hr = cb[0](this_val, ctypes.cast(hriid, ctypes.c_void_p), ctypes.byref(ppv))
ck(hr == 0 and ppv.value == this_val, "QueryInterface(IDropTarget) 返回自己")
bad = (ctypes.c_byte * 16)()
hr_bad = cb[0](this_val, ctypes.cast(bad, ctypes.c_void_p), ctypes.byref(ppv))
ck(hr_bad == -2147467262 and not ppv.value, "QueryInterface(未知 IID) 返回 E_NOINTERFACE")
r0 = app.drop._ole_refs
cb[1](this_val)
ck(app.drop._ole_refs == r0 + 1, "AddRef +1")
cb[2](this_val)
ck(app.drop._ole_refs == r0, "Release -1")

print("== 3. 拖到卡片上 → 悬停高亮 ==")
app.nb.select(app.tab_pack)
pump(app, 6)
payload = outer("payload")
carrier = outer("carrier")
old_p = str(payload.cget("highlightbackground"))
old_c = str(carrier.cget("highlightbackground"))
pt_p, xp, yp = pt_of(payload)
pt_c, xc, yc = pt_of(carrier)
eff = ctypes.c_uint32(7)                 # 源允许 COPY|MOVE|LINK
ck(cb[3](0, dobj, 1, pt_p, ctypes.byref(eff)) == 0 and eff.value == 1,
   "DragEnter 返回 0，效果选 COPY（effect=%s）" % eff.value)
pump(app, 8)
ck(app._drop_hover == "payload", "悬停区域识别为 payload：%s" % app._drop_hover)
ck(str(payload.cget("highlightbackground")) == str(D.ACCENT), "payload 卡片描边变强调色")
ck(str(carrier.cget("highlightbackground")) == old_c, "其它卡片没被误高亮")

print("== 4. 拖到另一张卡片 → 换高亮 ==")
ck(cb[4](0, 1, pt_c, ctypes.byref(eff)) == 0, "DragOver 返回 0")
pump(app, 8)
ck(app._drop_hover == "carrier", "悬停区域切到 carrier：%s" % app._drop_hover)
ck(str(carrier.cget("highlightbackground")) == str(D.ACCENT), "carrier 卡片描边变强调色")
ck(str(payload.cget("highlightbackground")) == old_p, "payload 描边已恢复原色")

print("== 5. 拖到侧栏/空白 → 全部恢复 ==")
nav_x = app.nb.winfo_rootx() + 20
nav_y = app.nb.winfo_rooty() + 300
pt_nav = (nav_y << 32) | (nav_x & 0xffffffff)
cb[4](0, 1, pt_nav, ctypes.byref(eff))
pump(app, 8)
ck(app._drop_hover is None, "空白处悬停区域为 None")
ck(str(carrier.cget("highlightbackground")) == old_c, "离开卡片后描边恢复原色")

print("== 6. DragLeave → 悬停清空 ==")
cb[3](0, dobj, 1, pt_p, ctypes.byref(eff))
pump(app, 6)
ck(app._drop_hover == "payload", "再次进入 payload 卡片并高亮")
cb[5](0)
pump(app, 8)
ck(app._drop_hover is None, "DragLeave 后悬停清空")
ck(str(payload.cget("highlightbackground")) == old_p, "DragLeave 后描边恢复原色")

print("== 7. 效果协商 ==")
for allowed, expect in ((1, 1), (2, 2), (4, 4), (0, 0)):
    e = ctypes.c_uint32(allowed)
    app.drop._set_ole_effect(ctypes.byref(e))
    ck(e.value == expect, "allowed=%d -> effect=%d" % (allowed, e.value))

print("== 8. Drop → 解析 CF_HDROP 并落进 payload ==")
state["paths"] = [f1, f2]
app.payload = []
cb[3](0, dobj, 1, pt_p, ctypes.byref(eff))
pump(app, 6)
ck(app._drop_hover == "payload", "Drop 前悬停高亮在 payload")
e = ctypes.c_uint32(1)
ck(cb[6](0, dobj, 1, pt_p, ctypes.byref(e)) == 0, "Drop 返回 0")
pump(app, 12)
ck([os.path.normcase(p) for p in app.payload] ==
   [os.path.normcase(f1), os.path.normcase(f2)],
   "两个文件（含中文空格名）都进了 payload：%s" %
   [os.path.basename(p) for p in app.payload])
ck(app.lst.size() == 2, "列表控件同步两行")
ck(app._drop_hover is None, "松手后悬停清掉")
ck("拖入 2 项" in app.lbl_status.cget("text"),
   "状态栏提示正确：%s" % app.lbl_status.cget("text"))
pump(app, 25, 0.04)                      # 等 _flash 的 700ms 过去
ck(str(payload.cget("highlightbackground")) == old_p, "短闪结束后描边恢复原色")

print("== 9. Drop 到空白处：不误加 ==")
app.payload = []
state["paths"] = [f1]
cb[6](0, dobj, 1, pt_nav, ctypes.byref(e))
pump(app, 10)
ck(app.payload == [], "空白处松手不会改 payload")
ck("拖到" in app.lbl_status.cget("text"), "状态栏提示该拖到哪")

print("== 10. 拖到密码库页：填进【测密码】 ==")
app.nb.select(app.tab_vault)
pump(app, 6)
pt_v, _, _ = pt_of(outer("vault"))
state["paths"] = [f2]
app.var_vtest.set("")
cb[6](0, dobj, 1, pt_v, ctypes.byref(e))
pump(app, 10)
ck(os.path.normcase(app.var_vtest.get()) == os.path.normcase(f2),
   "文件填进测密码输入框：%s" % app.var_vtest.get())

app.destroy()
shutil.rmtree(tmp, ignore_errors=True)
shutil.rmtree(_probe_dir, ignore_errors=True)

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
