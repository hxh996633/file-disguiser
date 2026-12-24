# -*- coding: utf-8 -*-
"""v3.5 更新功能 + GitHub 页：纯函数 / 下载 / 助手参数 / 界面状态机。

不联网：Release 信息用假响应打桩；下载走本机临时 HTTP 服务。
GUI 段先隔离 vault_path（绝不碰真库），并设 FD_SKIP_UPDATE 免得启动自动查 GitHub。
"""
import os
import sys
import json
import time
import shutil
import tempfile
import threading
import http.server
import socketserver

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.argv = ["x"]
os.environ["FD_SKIP_UPDATE"] = "1"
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


work = tempfile.mkdtemp(prefix="fd_upd_test_")
print("== 1. 常量与 GitHub 链接 ==")
ck(D.APP_VERSION == "3.5", "APP_VERSION = 3.5")
ck(D.GITHUB_REPO_URL == "https://github.com/hxh996633/file-disguiser", "仓库链接正确")
ck(D.GITHUB_RELEASES_URL.endswith("/releases") and D.GITHUB_ISSUES_URL.endswith("/issues"),
   "发布页 / Issues 链接由仓库链接派生")
ck(D.UPDATE_API.endswith("/releases/latest"), "UPDATE_API 仍是 releases/latest")

print("== 2. pick_release_exe_asset ==")
assets = [
    {"name": "FileDisguiser-v3.5-win64.zip", "browser_download_url": "u-zip", "size": 1},
    {"name": "FileDisguiser-v3.5-win64.exe", "browser_download_url": "u-plain", "size": 2},
    {"name": "FileDisguiser-v3.5-win64-vault.exe", "browser_download_url": "u-vault", "size": 3},
]
a = D.pick_release_exe_asset(assets)
ck(a and a["name"].endswith("-vault.exe") and a["url"] == "u-vault" and a["size"] == 3,
   "优先挑带 vault 的 exe（含密码库）")
a = D.pick_release_exe_asset([{"name": "x.exe", "browser_download_url": "u1"},
                              {"name": "y.exe", "browser_download_url": "u2"}])
ck(a and a["url"] == "u1", "没 vault 时退回第一个 exe")
ck(D.pick_release_exe_asset([{"name": "src.zip", "browser_download_url": "u"}]) is None,
   "没有 exe 返回 None")
ck(D.pick_release_exe_asset([]) is None and D.pick_release_exe_asset(None) is None,
   "空 / None 列表返回 None")

print("== 3. fetch_latest_release 解析（打桩 urlopen）==")
import urllib.request as _ur
import urllib.error


class _FakeResp:
    def __init__(self, obj):
        self._b = json.dumps(obj).encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_orig_urlopen = _ur.urlopen
try:
    _ur.urlopen = lambda req, timeout=0: _FakeResp({
        "tag_name": "v3.9", "html_url": "https://github.com/x/y/releases/tag/v3.9",
        "body": "notes here", "published_at": "2026-12-25T00:00:00Z",
        "assets": assets})
    rel = D.fetch_latest_release()
    ck(rel and rel["tag"] == "v3.9" and rel["notes"] == "notes here", "解析出 tag / notes")
    ck(rel["html_url"].endswith("/v3.9") and rel["asset"]["url"] == "u-vault",
       "解析出 html_url 与 exe 附件")
    ck(D.check_latest_release() == ("v3.9", "https://github.com/x/y/releases/tag/v3.9"),
       "check_latest_release 兼容返回 (tag, url)")

    def _boom(req, timeout=0):
        raise OSError("offline")

    _ur.urlopen = _boom
    ck(D.fetch_latest_release() is None, "网络异常返回 None")
    ck(D.check_latest_release() == ("", ""), "离线时 check_latest_release 返回 ('','')")
    _ur.urlopen = lambda req, timeout=0: _FakeResp({"tag_name": "", "assets": []})
    ck(D.fetch_latest_release() is None, "tag 为空返回 None")
    _ur.urlopen = lambda req, timeout=0: _FakeResp({"tag_name": "v3.5", "assets": []})
    r = D.fetch_latest_release()
    ck(r and r["asset"] is None and r["html_url"] == D.GITHUB_RELEASES_URL + "/tag/v3.5",
       "缺 html_url 时用仓库 Release 链接兜底")

    print("== 3b. API 403 限流 → /releases/latest 跳转兜底 ==")

    class _FakeHTMLResp:
        def __init__(self, url):
            self._u = url

        def geturl(self):
            return self._u

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    seen = []

    def _api403(req, timeout=0):
        seen.append(getattr(req, "full_url", "") + "|" + str(getattr(req, "method", "")))
        if "api.github.com" in getattr(req, "full_url", ""):
            raise urllib.error.HTTPError(req.full_url, 403, "rate limit exceeded", {}, None)
        return _FakeHTMLResp(D.GITHUB_RELEASES_URL + "/tag/v3.9")

    _ur.urlopen = _api403
    r = D.fetch_latest_release()
    ck(r is not None and r["tag"] == "v3.9", "API 403 时兜底拿到 tag v3.9")
    ck(r and r["asset"] and r["asset"]["name"] == "FileDisguiser-v3.9-win64-vault.exe"
       and r["asset"]["url"] == D.GITHUB_REPO_URL + "/releases/download/v3.9/FileDisguiser-v3.9-win64-vault.exe",
       "兜底按发布约定拼出附件直链：%s" % (r or {}).get("asset"))
    ck(len(seen) == 2 and "HEAD" in seen[1], "兜底用 HEAD 请求 /releases/latest（不耗 API）")
    _ur.urlopen = lambda req, timeout=0: _FakeHTMLResp("https://github.com/x/y")
    ck(D._fetch_latest_release_html() is None, "跳转 URL 里没有 /releases/tag/ 返回 None")
finally:
    _ur.urlopen = _orig_urlopen

print("== 4. update_tmp_bytes / prepare_update_tmp ==")
old_items = [{"name": "旧密码", "pwd": "old-pwd-1", "note": "", "used": 0, "hits": 2}]
big = b"MZ" + b"\x00" * (1024 * 1024 + 100)
new_with_tail = big + D._self_build_tail([{"name": "new", "pwd": "new-builtin", "note": "",
                                           "used": 0, "hits": 0}])
body, carried = D.update_tmp_bytes(new_with_tail, None)
ck(body == big and carried is False, "旧程序没有自存库：剥掉新包自带尾缀、原样使用新包内置库")
body, carried = D.update_tmp_bytes(new_with_tail, old_items)
ck(carried is True and body.startswith(big) and len(body) > len(big),
   "旧程序有自存库：接上旧尾缀")

src = os.path.join(work, "new.exe")
with open(src, "wb") as f:
    f.write(big)
tmp = os.path.join(work, "out.tmp")
r = D.prepare_update_tmp(src, tmp, old_items)
ck(r[0] is True and r[2] == 1 and os.path.isfile(tmp), "prepare_update_tmp 写出 tmp 并报告保留 1 条")
_old_exe = D._self_exe_path
try:
    D._self_exe_path = lambda: tmp
    got = D._read_self_vault()
    ck(got == old_items, "写出的 tmp 尾缀能被 _read_self_vault 读回旧密码")
finally:
    D._self_exe_path = _old_exe

with open(src, "wb") as f:
    f.write(b"<html>not an exe</html>" + b"x" * 50)
r = D.prepare_update_tmp(src, tmp, old_items)
ck(r[0] is False and "不是有效的 Windows 程序" in r[1], "非 MZ 文件被拒绝")
with open(src, "wb") as f:
    f.write(b"MZ" + b"x" * 1000)
r = D.prepare_update_tmp(src, tmp, old_items)
ck(r[0] is False and "太小" in r[1], "过小的 exe 被拒绝")

print("== 5. download_release_asset（本机 HTTP 服务）==")
payload = (b"MZ" + os.urandom(300 * 1024))
hits = {"n": 0}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ok":
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            for i in range(0, len(payload), 8192):
                self.wfile.write(payload[i:i + 8192])
        elif self.path == "/404":
            self.send_response(404)
            self.end_headers()
        else:
            self.send_response(500)
            self.end_headers()

    def log_message(self, *a):
        pass


srv = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % port
dest = os.path.join(work, "dl.bin")
prog = []
n = D.download_release_asset(base + "/ok", dest, progress=lambda d, t: prog.append((d, t)))
ck(n == len(payload) and open(dest, "rb").read() == payload, "下载内容与源一致")
ck(not os.path.exists(dest + ".part"), "完成后 .part 已改名")
ck(prog and prog[-1][0] == len(payload) and prog[-1][1] == len(payload),
   "进度回调最后一条 = 总长度")

try:
    D.download_release_asset(base + "/ok", dest, expect_size=len(payload) + 1)
    ck(False, "大小不符应报错")
except RuntimeError as e:
    ck("下载不完整" in str(e), "expect_size 不符报『下载不完整』：%s" % e)

try:
    D.download_release_asset(base + "/ok", os.path.join(work, "c.bin"),
                             cancel=lambda: True)
    ck(False, "取消应报错")
except RuntimeError as e:
    ck("已取消" in str(e) and not os.path.exists(os.path.join(work, "c.bin.part")),
       "取消后抛错并清掉 .part")

try:
    D.download_release_asset(base + "/404", os.path.join(work, "e.bin"))
    ck(False, "404 应报错")
except Exception:
    ck(True, "HTTP 404 抛出异常")
try:
    D.download_release_asset("", dest)
    ck(False, "空链接应报错")
except RuntimeError as e:
    ck("没有下载链接" in str(e), "空链接报『没有下载链接』")
srv.shutdown()
srv.server_close()

print("== 6. 助手参数（restart 标志）==")
exe_fake = os.path.join(work, "fake.exe")
with open(exe_fake, "wb") as f:
    f.write(b"MZ" + b"x" * 100)
tmp_fake = exe_fake + ".self.tmp"
with open(tmp_fake, "wb") as f:
    f.write(b"tmp")
captured = []


class _FakePopen:
    def __init__(self, args, **kw):
        captured.append(list(args))


_orig_popen = D.subprocess.Popen
_orig_exe = D._self_exe_path
_orig_helper = D._self_helper_path
_orig_ps = D._powershell_exe
try:
    D._self_exe_path = lambda: exe_fake
    D._self_helper_path = lambda: os.path.join(ROOT, "selfcommit_helper.ps1")
    D._powershell_exe = lambda: "powershell.exe"
    D.subprocess.Popen = _FakePopen
    ck(D._self_commit_pending(tmp_fake, "", restart=True) is True, "restart=True 发起助手")
    ck(captured and captured[-1][-1] == "1", "restart=True 末尾参数是 1")
    ck(D._self_commit_pending(tmp_fake, "") is True, "默认（退出写库）发起助手")
    ck(captured and captured[-1][-1] == "0", "默认末尾参数是 0")
    ck(D._self_commit_pending(os.path.join(work, "nope.tmp"), "") is False,
       "tmp 不存在不发起")
finally:
    D.subprocess.Popen = _orig_popen
    D._self_exe_path = _orig_exe
    D._self_helper_path = _orig_helper
    D._powershell_exe = _orig_ps

ps1 = os.path.join(ROOT, "selfcommit_helper.ps1")
raw = open(ps1, "rb").read()
ck(all(b < 128 for b in raw), "selfcommit_helper.ps1 纯 ASCII（PS 5.1 无 BOM 安全）")
txt = raw.decode("ascii")
ck("$Restart = 0" in txt and "Start-Process -FilePath $Exe" in txt, "助手脚本支持 Restart 并会重启新 exe")

print("== 7. 界面：GitHub 与更新页 ==")
_vdir = tempfile.mkdtemp(prefix="fd_upd_vault_")
_vp = os.path.join(_vdir, "passwords.dat")
shutil.copy2(D.vault_path(), _vp) if os.path.isfile(D.vault_path()) else None
_orig_vpath = D.vault_path
D.vault_path = lambda: _vp
app = None
try:
    app = D.DisguiserApp()
    app.update()
    ck(len(app.nb.pages) == 6, "侧栏 6 个页面（新增 GitHub 与更新）")
    labels = [it["lbl"].cget("text") for it in app.nb._items]
    ck("GitHub 与更新" in labels, "侧栏有『GitHub 与更新』：%s" % labels)
    app.nb.select(app.tab_github)
    app.update()
    ck(app.nb._cur is app.tab_github, "能切到 GitHub 与更新页")
    ck(str(app.btn_up_go.cget("state")) == "disabled", "没查到新版本时【下载并更新】不可点")
    ck(app.var_github_url.get() == D.GITHUB_REPO_URL, "页面显示 GitHub 仓库链接")
    ck(app.var_up_url.get().startswith("（"), "还没检查时下载链接是占位文案")

    # 自动检查结果：有新版本
    rel = {"tag": "v9.9", "html_url": "https://github.com/x/y/releases/tag/v9.9",
           "notes": "", "published": "",
           "asset": {"name": "FileDisguiser-v9.9-win64-vault.exe",
                     "url": "https://github.com/x/y/releases/download/v9.9/FileDisguiser-v9.9-win64-vault.exe",
                     "size": 13569932}}
    app._apply_update_info(rel, manual=False)
    app.update()
    ck("v9.9" in app.lbl_up_latest.cget("text"), "最新版本标签更新为 v9.9")
    ck(str(app.btn_up_go.cget("state")) == "normal", "有新版本时【下载并更新】可点")
    ck(app.var_up_url.get() == rel["asset"]["url"], "下载链接直接是 GitHub Release 附件 URL")
    ck("v9.9" in app.lbl_update.cget("text") and "点此更新" in app.lbl_update.cget("text"),
       "状态栏提示有新版本：%s" % app.lbl_update.cget("text"))
    # 状态栏点一下 → 跳到 GitHub 页
    app.nb.select(app.tab_pack)
    app._open_update()
    app.update()
    ck(app.nb._cur is app.tab_github, "点状态栏更新提示跳到 GitHub 与更新页")

    # 手动检查：已是最新
    app._apply_update_info({"tag": "v3.5", "html_url": D.GITHUB_RELEASES_URL,
                            "asset": None}, manual=True)
    app.update()
    ck("已是最新版本" in app.lbl_up_state.cget("text"), "手动检查到同版本提示已是最新")
    ck(str(app.btn_up_go.cget("state")) == "disabled", "已是最新时按钮禁用")
    ck(app.lbl_update.cget("text") == "", "已是最新时清掉状态栏提示")

    # 手动检查失败
    app._apply_update_info(None, manual=True)
    app.update()
    ck("检查失败" in app.lbl_up_state.cget("text"), "连不上时页面提示检查失败")

    # 没有 exe 附件的版本
    app._apply_update_info({"tag": "v9.9", "html_url": "https://x/y", "asset": None},
                           manual=True)
    app.update()
    ck(str(app.btn_up_go.cget("state")) == "disabled" and "没有可下载的 exe 附件" in app.lbl_up_asset.cget("text"),
       "新版本没有 exe 附件时禁用按钮并提示走发布页")

    # 复制下载链接（桩掉剪贴板）
    _orig_clip = D.set_clipboard_text
    D.set_clipboard_text = lambda s: True
    try:
        app._copy_update_url()
        app.update()
        ck("已复制下载链接" in app.lbl_status.cget("text"), "复制下载链接有状态栏反馈")
    finally:
        D.set_clipboard_text = _orig_clip

    print("== 8. 下载并更新（打桩替换助手 + 本机 HTTP 服务）==")
    # 8a. 下载失败分支：404 → _update_failed 弹错、状态复位
    errs = []
    _orig_ask = D.messagebox.askyesno
    _orig_err = D.messagebox.showerror
    _orig_exe_path = D._self_exe_path
    _orig_commit = D._self_commit_pending
    fake_exe = os.path.join(work, "fake_app.exe")
    with open(fake_exe, "wb") as f:
        f.write(b"MZ" + b"\x00" * (1024 * 1024 + 50))
        f.write(D._self_build_tail([{"name": "旧自存", "pwd": "old-self-pwd", "note": "",
                                     "used": 0, "hits": 1}]))
    pending = [{"name": "待提交", "pwd": "pending-pwd", "note": "", "used": 0, "hits": 0}]
    new_payload = b"MZ" + b"\x01" * (1024 * 1024 + 5000)

    class _Handler2(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/new.exe":
                self.send_response(200)
                self.send_header("Content-Length", str(len(new_payload)))
                self.end_headers()
                self.wfile.write(new_payload)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):
            pass

    try:
        D.messagebox.askyesno = lambda *a, **k: True
        D.messagebox.showerror = lambda *a, **k: errs.append((a, k))
        D._self_exe_path = lambda: fake_exe
        D._pending_self_items = None

        app._apply_update_info({"tag": "v9.9", "html_url": "https://x/y",
                                "asset": {"name": "bad.exe", "url": base + "/404", "size": 0}},
                               manual=True)
        app.start_update()
        deadline = time.time() + 10
        while time.time() < deadline and not errs:
            app.update()
            time.sleep(0.02)
        ck(bool(errs), "下载 404 时走了 _update_failed 弹错")
        ck(app._updating is False and str(app.btn_up_go.cget("state")) == "normal",
           "失败后状态复位、按钮恢复")
        ck("更新失败" in app.lbl_up_state.cget("text"), "页面状态行写明更新失败")
    finally:
        D.messagebox.askyesno = _orig_ask
        D.messagebox.showerror = _orig_err
        D._self_exe_path = _orig_exe_path
        D._pending_self_items = None

    # 8b. 成功分支：本地 HTTP 供新 exe → 下载 → 保留待提交密码库 → 交给助手 restart=True
    srv2 = socketserver.TCPServer(("127.0.0.1", 0), _Handler2)
    port2 = srv2.server_address[1]
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    captured_commit = []
    _orig_read = D._read_self_vault
    try:
        D.messagebox.askyesno = lambda *a, **k: True
        D.messagebox.showerror = lambda *a, **k: errs.append((a, k))
        D._self_exe_path = lambda: fake_exe
        D._pending_self_items = pending

        def _fake_commit(tmp, journal="", pid=None, restart=False):
            captured_commit.append({"tmp": tmp, "journal": journal, "pid": pid,
                                    "restart": restart, "exists": os.path.isfile(tmp)})
            return True

        D._self_commit_pending = _fake_commit
        app._apply_update_info({
            "tag": "v9.9", "html_url": "https://x/y",
            "asset": {"name": "FileDisguiser-v9.9-win64-vault.exe",
                      "url": "http://127.0.0.1:%d/new.exe" % port2,
                      "size": len(new_payload)}}, manual=True)
        app.start_update()
        deadline = time.time() + 15
        while time.time() < deadline and not captured_commit:
            try:
                app.update()
            except Exception:
                pass
            time.sleep(0.02)
        ck(len(captured_commit) == 1, "下载完成后发起了一次替换助手")
        if captured_commit:
            cc = captured_commit[0]
            ck(cc["exists"] and cc["tmp"] == fake_exe + ".self.tmp", "tmp 写在 exe 同目录的 .self.tmp")
            ck(cc["restart"] is True, "助手参数 restart=True（替换后重启）")
            ck(cc["pid"] == os.getpid(), "等待的是当前进程 PID")
            D._self_exe_path = lambda: cc["tmp"]
            tail_items = D._read_self_vault()
            ck(tail_items == pending, "新 exe 尾部带的是待提交的密码库（不是旧尾缀）")
            raw = open(cc["tmp"], "rb").read()
            ck(raw.startswith(new_payload) and len(raw) > len(new_payload),
               "tmp = 下载的新 exe 主体 + 密码库尾缀")
        ck(D._pending_self_items is None, "发起替换后清空待提交标记，退出时不会重复提交")
    finally:
        srv2.shutdown()
        srv2.server_close()
        D._self_commit_pending = _orig_commit
        D._self_exe_path = _orig_exe_path
        D.messagebox.askyesno = _orig_ask
        D.messagebox.showerror = _orig_err
        D._pending_self_items = None
finally:
    D.vault_path = _orig_vpath
    if app is not None:
        try:
            app.destroy()
        except Exception:
            pass

shutil.rmtree(work, ignore_errors=True)
try:
    shutil.rmtree(_vdir, ignore_errors=True)
except Exception:
    pass

print("\n通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for b in bad:
        print("  !! " + b)
    sys.exit(1)
