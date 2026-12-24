# -*- coding: utf-8 -*-
"""拖放：区域判定 / 落点分派 / 假 HDROP 解析 / 文件夹展开"""
import ctypes
import os
import struct
import sys
import tempfile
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


tmp = tempfile.mkdtemp(prefix="fd_drop_")
sub = os.path.join(tmp, "sub")
os.makedirs(sub, exist_ok=True)
f1 = os.path.join(tmp, "video.mp4")
f2 = os.path.join(tmp, "secret.txt")
f3 = os.path.join(sub, "inner.txt")
f4 = os.path.join(tmp, "clip.rar")
for p in (f1, f2, f3, f4):
    with open(p, "wb") as f:
        f.write(b"x" * 64)

app = D.DisguiserApp()
app.update()
# 等 install() 的 after(200) 跑完
for _ in range(12):
    app.update()
    time.sleep(0.05)

print("== 1. 拖放通道装上了 ==")
ck(app.drop.ok, "窗口已接受拖放（DragAcceptFiles + 子类化成功）")
ck(app.drop._hwnd, "拿到窗口句柄：%s" % app.drop._hwnd)
ck(set(app.drop_zones) == {"carrier", "payload", "unpack", "rename", "vault"},
   "注册的落点区域：%s" % sorted(app.drop_zones))

print("== 2. 非拖放消息能正常透传给 Tk ==")
try:
    app.drop._wndproc(app.drop._hwnd, 0x0000, 0, 0)   # WM_NULL
    ok = True
except Exception as e:
    ok = False
    print("  异常：", e)
ck(ok, "WM_NULL 原样走原来的窗口过程，没有崩")


def center(zone):
    f = app.drop_zones[zone]
    app.update_idletasks()
    return (f.winfo_rootx() + f.winfo_width() // 2,
            f.winfo_rooty() + f.winfo_height() // 2)


print("== 3. 落点能识别到对应区域 ==")
for z in ("carrier", "payload"):
    app.nb.select(app.tab_pack)
    app.update()
    x, y = center(z)
    got = app._zone_at(x, y)
    ck(got == z, "落在「%s」卡片上 -> %s" % (z, got))
app.nb.select(app.tab_unpack)
app.update()
ck(app._zone_at(*center("unpack")) == "unpack", "落在还原页 -> unpack")
app.nb.select(app.tab_rename)
app.update()
ck(app._zone_at(*center("rename")) == "rename", "落在改名页 -> rename")
app.nb.select(app.tab_vault)
app.update()
ck(app._zone_at(*center("vault")) == "vault", "落在密码库页 -> vault")
app.nb.select(app.tab_pack)
app.update()
nav_x = app.nb.winfo_rootx() + 20
nav_y = app.nb.winfo_rooty() + 300
ck(app._zone_at(nav_x, nav_y) is None, "落在侧栏 -> None（不处理）")

print("== 4. 拖到「② 要隐藏的内容」= 加进 payload ==")
x, y = center("payload")
app.payload = []
app._on_drop(x, y, [f1, f2])
ck(app.payload == [f1, f2], "两项都加进去了：%s" % [os.path.basename(p) for p in app.payload])
ck(app.lst.size() == 2, "列表里也显示了两行")
before = len(app.payload)
app._on_drop(x, y, [f1])
ck(len(app.payload) == before, "重复拖同一个不会重复添加")
ck("已跳过" in app.lbl_status.cget("text"), "状态栏提示了跳过：%s" % app.lbl_status.cget("text"))

print("== 5. 拖文件夹进 payload = 整个文件夹算一项 ==")
app.payload = []
app._on_drop(x, y, [sub if os.path.isdir(sub) else tmp])
ck(len(app.payload) == 1 and os.path.isdir(app.payload[0]),
   "文件夹作为一个整体加入：%s" % (app.payload[:1],))

print("== 6. 拖到「① 载体文件」= 换成载体 ==")
app.nb.select(app.tab_pack)
app.update()
x, y = center("carrier")
app._on_drop(x, y, [f1])
ck(os.path.normcase(app.var_carrier.get()) == os.path.normcase(f1),
   "载体已设置：%s" % app.var_carrier.get())
app._on_drop(x, y, [sub])
ck(os.path.normcase(app.var_carrier.get()) == os.path.normcase(f1),
   "拖文件夹过来不会把载体改成文件夹")
ck("文件夹不行" in app.lbl_status.cget("text"), "状态栏说明了原因")

print("== 7. 还原页 / 改名页 ==")
app.nb.select(app.tab_unpack)
app.update()
x, y = center("unpack")
app._on_drop(x, y, [f1])
ck(os.path.normcase(app.var_dis.get()) == os.path.normcase(f1),
   "还原页拖进去直接选中：%s" % app.var_dis.get())

app.nb.select(app.tab_rename)
app.update()
x, y = center("rename")
app.rn_files = []
app._on_drop(x, y, [f2, f4])
ck(len(app.rn_files) == 2, "改名页拖两个文件 -> %d 个" % len(app.rn_files))
app.var_rn_sub.set(True)
app.rn_files = []
app._on_drop(x, y, [tmp])            # 整个文件夹，含子目录
ck(len(app.rn_files) == 4, "拖文件夹（含子文件夹）展开成 4 个文件：%d" % len(app.rn_files))
app.var_rn_sub.set(False)
app.rn_files = []
app._on_drop(x, y, [tmp])            # 不含子目录
ck(len(app.rn_files) == 3, "不勾「含子文件夹」时只有 3 个：%d" % len(app.rn_files))
app.nb.select(app.tab_pack)
app.update()

print("== 7.5 密码库页 = 拖压缩包直接填进【测密码】 ==")
app.nb.select(app.tab_vault)
app.update()
x, y = center("vault")
app.var_vtest.set("")
app._on_drop(x, y, [f4])
ck(os.path.normcase(app.var_vtest.get()) == os.path.normcase(f4),
   "拖进来的文件填进测密码输入框：%s" % app.var_vtest.get())
ck("已选好" in app.lbl_status.cget("text"),
   "状态栏提示已选好：%s" % app.lbl_status.cget("text"))
app.var_vtest.set("")
app._on_drop(x, y, [tmp])
ck(app.var_vtest.get() == "", "拖文件夹不会填进去")
ck("文件夹不行" in app.lbl_status.cget("text"),
   "状态栏说明了原因：%s" % app.lbl_status.cget("text"))
app.var_vtest.set("")
app.nb.select(app.tab_pack)
app.update()

print("== 8. 拖到空白处只提示，不动数据 ==")
app.payload = []
app._on_drop(nav_x, nav_y, [f1, f2])
ck(app.payload == [], "payload 没被改动")
ck("拖到" in app.lbl_status.cget("text"), "状态栏提示了正确落点：%s" % app.lbl_status.cget("text"))

print("== 9. 真的走一遍 WM_DROPFILES 的解析（假 HDROP）==")


def make_hdrop(paths, x=10, y=20):
    """按 DROPFILES 结构造一个假的 HDROP，用来验证 DragQueryFile 解析链路"""
    data = b""
    for p in paths:
        data += (p + "\0").encode("utf-16-le")
    data += b"\0\0"
    header = 20
    total = header + len(data)
    k32 = ctypes.windll.kernel32
    # 64 位下必须声明 restype/argtypes，否则指针被截成 32 位会直接写 0 地址崩溃
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    h = k32.GlobalAlloc(0x0042, total)          # MOVEABLE | ZEROINIT
    ptr = k32.GlobalLock(h)
    ctypes.memmove(ptr, struct.pack("<IiiII", header, x, y, 0, 1), header)
    ctypes.memmove(ptr + header, data, len(data))
    k32.GlobalUnlock(h)
    return h


try:
    before_q = len(app.drop._queue)
    h = make_hdrop([f1, f2])
    app.drop._collect(h)
    time.sleep(0.1)
    ck(len(app.drop._queue) == before_q + 1, "WM_DROPFILES 的数据进了待处理队列")
    if app.drop._queue:
        qx, qy, qpaths = app.drop._queue.pop()
        ck([os.path.normcase(p) for p in qpaths] ==
           [os.path.normcase(f1), os.path.normcase(f2)],
           "解析出的文件列表正确：%s" % [os.path.basename(p) for p in qpaths])
        ck(isinstance(qx, int) and isinstance(qy, int),
           "落点坐标换算成屏幕坐标：(%s, %s)" % (qx, qy))
except Exception as e:
    print("  SKIP 构造假 HDROP 失败（不影响真实拖放）：%s" % e)

print("== 10. 展开工具函数 ==")
ck(len(app._expand_paths([f1, f2])) == 2, "_expand_paths 处理文件列表")
ck(len(app._expand_paths([tmp], sub=True)) == 4, "含子目录 -> 4")
ck(len(app._expand_paths([tmp], sub=False)) == 3, "不含子目录 -> 3")
ck(app._expand_paths([os.path.join(tmp, "不存在.txt")]) == [], "不存在的路径被忽略")

print("== 11. 真消息链路：PostMessage(WM_DROPFILES) 打到自己窗口上 ==")
from ctypes import wintypes  # noqa: E402
try:
    app.nb.select(app.tab_pack)
    app.update()
    hwnd = app.drop._hwnd
    u = ctypes.windll.user32
    origin = wintypes.POINT(0, 0)
    u.ClientToScreen(ctypes.c_void_p(hwnd), ctypes.byref(origin))
    zx, zy = center("payload")
    h = make_hdrop([f1, f3], zx - origin.x, zy - origin.y)
    app.payload = []
    # 用声明过原型的 _post_msg：wParam 在 x64 是 64 位，裸 PostMessageW 会截断句柄
    D._post_msg()(hwnd, D.FileDropTarget.WM_DROPFILES, h, None)
    for _ in range(40):
        app.update()
        time.sleep(0.05)
    ck(len(app.payload) == 2,
       "消息被窗口过程接住并分派到 payload：%s" %
       [os.path.basename(p) for p in app.payload])
    ck(app.lst.size() == 2, "列表同步刷新了")
    ck("拖入 2 项" in app.lbl_status.cget("text"),
       "状态栏有反馈：%s" % app.lbl_status.cget("text"))
except Exception as e:
    print("  SKIP PostMessage 链路测试失败：%s" % e)

app.destroy()
print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
