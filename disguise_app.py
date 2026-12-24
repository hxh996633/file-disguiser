# -*- coding: utf-8 -*-
"""
文件伪装器 (File Disguiser)

原理：把压缩包（ZIP）的二进制数据直接拼接到视频/图片文件末尾。
  - 视频/图片播放器从头解析，读完有效数据就忽略尾部多余字节，照常播放/显示。
  - ZIP 的中央目录索引 (EOCD) 位于文件末尾，解压软件从尾部倒着找签名定位，
    文件前面有多少无关数据都不影响。

本程序提供：
  1) 伪装：选载体（mp4/jpg/png...）+ 选要隐藏的文件/文件夹 -> 生成伪装文件
  2) 还原：自动定位伪装文件里藏着的压缩包 -> 提取出来 / 直接解压
  3) 批量改名：统一改后缀（mp4/rar/zip...）+ 批量删掉文件名里的指定文字
  4) 常用密码库：一键复制、直填 WinRAR、从 WinRAR「整理密码」整批导入
     （3.0 起打包时把当时的密码库一起封进 exe，换电脑只拷 exe 就有密码；
       3.0.1 起**只读加载、不落地**，打开不会生成 passwords.dat）

仅供学习与合法用途。请遵守当地法律法规，不要用于传播非法内容。
"""

import os
import re
import sys
import json
import ctypes
import struct
import shutil
import zipfile
import tempfile
import subprocess
import threading
import queue
import traceback
import time
from concurrent.futures import ThreadPoolExecutor

APP_NAME = "文件伪装器"
APP_VERSION = "3.5"

# 3.3：启动后后台查一次最新 Release（只读公开 API，离线/失败静默）
UPDATE_API = "https://api.github.com/repos/hxh996633/file-disguiser/releases/latest"
# 3.5：软件更新直接走 GitHub Release 附件；GitHub 链接单独一页展示
GITHUB_REPO_URL = "https://github.com/hxh996633/file-disguiser"
GITHUB_RELEASES_URL = GITHUB_REPO_URL + "/releases"
GITHUB_ISSUES_URL = GITHUB_REPO_URL + "/issues"

# ---------------------------------------------------------------- 常量

CHUNK = 4 * 1024 * 1024          # 拷贝缓冲区 4MB
EOCD_SIG = b"PK\x05\x06"          # ZIP 中央目录结束记录
EOCD_MIN = 22
ZIP64_EOCD_SIG = b"PK\x06\x06"
ZIP64_LOC_SIG = b"PK\x06\x07"

SIG_TABLE = [
    (b"PK\x03\x04", "zip"),
    (b"Rar!\x1a\x07\x01\x00", "rar5"),
    (b"Rar!\x1a\x07\x00", "rar4"),
    (b"7z\xbc\xaf\x27\x1c", "7z"),
]

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".webm", ".ts", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
CARRIER_EXT = VIDEO_EXT | IMAGE_EXT
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".xz"}

# 不同载体的尾部附加数据兼容性
CARRIER_NOTE = {
    "video": "MP4 兼容性最好；AVI 良好；MKV/MOV 部分播放器可能异常。",
    "image": "JPG/PNG 尾部附加数据基本不影响显示，兼容性很好。",
}


# ---------------------------------------------------------------- 工具函数

def human_size(n):
    if n is None:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    f = float(n)
    i = 0
    while f >= 1024 and i < len(units) - 1:
        f /= 1024.0
        i += 1
    return ("%.0f %s" if i == 0 else "%.2f %s") % (f, units[i])


def app_dir():
    """程序所在目录：打包后是 exe 所在目录，源码运行时是脚本目录"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def bundle_dir():
    """随程序打包的资源目录：onefile 解包到临时目录时返回该目录，否则返回脚本目录"""
    return getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))


def find_7z():
    """找 7z.exe：优先用随程序带的那份（别人不用另装 7-Zip），再找系统安装的"""
    cands = []
    for base in (bundle_dir(), app_dir()):
        cands.append(os.path.join(base, "tools", "7z", "7z.exe"))
    cands += [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "7-Zip", "7z.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "7-Zip", "7z.exe"),
        os.path.join(os.environ.get("ProgramW6432", r"C:\Program Files"), "7-Zip", "7z.exe"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return shutil.which("7z") or shutil.which("7za")


def find_unrar():
    """找 UnRAR：优先用随程序带的那份（解 RAR 不用另装 WinRAR），再找系统安装的"""
    cands = []
    for base in (bundle_dir(), app_dir()):
        cands.append(os.path.join(base, "tools", "rar", "UnRAR.exe"))
    cands += [r"C:\Program Files\WinRAR\UnRAR.exe", r"C:\Program Files\WinRAR\Rar.exe",
              r"C:\Program Files (x86)\WinRAR\UnRAR.exe"]
    for c in cands:
        if os.path.isfile(c):
            return c
    return shutil.which("unrar")


def file_kind(path):
    """按扩展名给载体分类"""
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    return "other"


def no_window_kwargs():
    """Windows 下不弹黑框，并且绝不允许子进程等待交互输入（否则会挂死）。
    仅用于控制台子进程（如 7z）。GUI 程序（如 WinRAR）请用 gui_launch_kwargs()。"""
    kw = {"stdin": subprocess.DEVNULL}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0            # SW_HIDE：不弹黑框
        kw["startupinfo"] = si
        kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
    return kw


def gui_launch_kwargs():
    """启动 GUI 程序（WinRAR 等）——必须让窗口正常显示，否则 IsWindowVisible 为假，
    后续枚举窗口会找不到它。"""
    kw = {"stdin": subprocess.DEVNULL}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 1            # SW_SHOWNORMAL：正常显示
        kw["startupinfo"] = si
    return kw


# ---------------------------------------------------------------- 核心：拼接

def concat_files(head_path, tail_path, out_path, progress=None, cancel=None):
    """把 tail 拼接到 head 后面，流式写入 out。返回输出文件总大小。"""
    total = os.path.getsize(head_path) + os.path.getsize(tail_path)
    done = 0
    with open(out_path, "wb") as fo:
        for src in (head_path, tail_path):
            with open(src, "rb") as fi:
                while True:
                    if cancel and cancel():
                        raise RuntimeError("用户取消")
                    buf = fi.read(CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    done += len(buf)
                    if progress:
                        progress(done, total)
    return total


# ---------------------------------------------------------------- 核心：探测

def scan_zip_eocd(path):
    """从文件尾部倒着搜索 ZIP 的 EOCD。
    返回 (eocd_abs_offset, comment_len) 或 None。
    校验 comment_len 与文件剩余长度一致，避免误命中压缩包内部的随机字节。"""
    size = os.path.getsize(path)
    if size < EOCD_MIN:
        return None
    back = min(size, 65557)  # 22 + 65535
    with open(path, "rb") as f:
        f.seek(size - back)
        buf = f.read(back)
    base = size - back
    idx = buf.rfind(EOCD_SIG)
    while idx != -1:
        if idx + EOCD_MIN <= len(buf):
            clen = struct.unpack_from("<H", buf, idx + 20)[0]
            if idx + EOCD_MIN + clen == len(buf):
                return base + idx, clen
        idx = buf.rfind(EOCD_SIG, 0, idx) if idx > 0 else -1
    return None


def _sig_at(path, off):
    try:
        with open(path, "rb") as f:
            f.seek(off)
            return f.read(4)
    except Exception:
        return b""


def _verify_zip_start(path, start):
    """压缩包起始处应当是一个 ZIP 记录签名"""
    return _sig_at(path, start) in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x06\x06")


def detect_zip(path, hits=None):
    """定位伪装文件里的 ZIP。返回 dict(start, eocd, entries, clen) 或 None"""
    r = scan_zip_eocd(path)
    if not r:
        return None
    eocd, clen = r
    with open(path, "rb") as f:
        f.seek(eocd)
        hdr = f.read(EOCD_MIN)
    if len(hdr) < EOCD_MIN:
        return None
    cd_size, cd_off = struct.unpack_from("<II", hdr, 12)

    entries = None
    zf_start_dir = None
    try:
        with zipfile.ZipFile(path) as zf:   # zipfile 自带 concat 偏移补偿
            entries = zf.namelist()
            zf_start_dir = getattr(zf, "start_dir", None)
    except Exception:
        pass

    # 标准情形（把完整 ZIP 追加到载体之后）：CD 的偏移量相对压缩包起点
    start = None
    if cd_size != 0xFFFFFFFF and cd_off != 0xFFFFFFFF:
        cand = eocd - cd_size - cd_off
        if cand >= 0 and _verify_zip_start(path, cand):
            start = cand

    if start is None:
        # 兜底一：某些工具写入的是绝对偏移，此时 CD 位置 = zf.start_dir，
        # 用第一个条目的名字在文件中反查它的局部文件头
        if hits is None:
            hits = scan_signatures(path, want_zip_only=True)
        first_name = None
        if entries:
            first_name = entries[0].encode("utf-8", "surrogateescape")
        for off, kind in hits:
            if kind != "zip":
                continue
            if first_name:
                try:
                    with open(path, "rb") as f:
                        f.seek(off + 26)
                        nl = struct.unpack("<H", f.read(2))[0]
                        f.seek(off + 30)
                        nm = f.read(nl)
                    if nm != first_name:
                        continue
                except Exception:
                    continue
            start = off
            break
        if start is None and hits:
            for off, kind in hits:
                if kind == "zip":
                    start = off
                    break

    if start is None:
        return None
    return {"start": start, "eocd": eocd, "clen": clen, "entries": entries,
            "start_dir": zf_start_dir}


def scan_signatures(path, progress=None, cancel=None, limit=200, want_zip_only=False,
                    start_at=0):
    """流式扫描文件里所有已知压缩包头部签名（用于 rar/7z 这类头部定位的格式）

    start_at（3.2）：从该偏移开始扫，只扫尾段（ZIP 已在尾部定位后不必从头读整个载体）。
    """
    table = [t for t in SIG_TABLE if (t[1] == "zip" or not want_zip_only)]
    if not table:
        return []
    maxlen = max(len(s) for s, _ in table)
    hits = []
    overlap = maxlen - 1
    prev = b""
    pos = max(0, int(start_at or 0))
    total = os.path.getsize(path)
    if pos >= total:
        return []
    with open(path, "rb") as f:
        f.seek(pos)
        while True:
            if cancel and cancel():
                break
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            buf = prev + chunk
            base = pos - len(prev)
            for sig, name in table:
                st = 0
                while True:
                    i = buf.find(sig, st)
                    if i < 0:
                        break
                    hits.append((base + i, name))
                    st = i + 1
                    if len(hits) > 5000:
                        break
            pos += len(chunk)
            prev = buf[-overlap:]
            if progress:
                progress(pos, total)
    hits = sorted(set(hits))
    if len(hits) > limit:
        hits = hits[:limit]
    return hits


def validate_7z(path, off):
    """粗略校验 7z 头（版本号主版本必须为 0）"""
    try:
        with open(path, "rb") as f:
            f.seek(off)
        data = f.read(32)
    except Exception:
        return False
    if len(data) < 32:
        return False
    return data[6] == 0 and data[7] in (2, 3, 4)


def validate_zip_at(path, off):
    """校验 off 处是不是 ZIP 局部文件头"""
    try:
        with open(path, "rb") as f:
            f.seek(off)
            return f.read(4) == b"PK\x03\x04"
    except Exception:
        return False


def candidate_valid(path, off, kind):
    if kind == "zip":
        return validate_zip_at(path, off)
    if kind == "7z":
        return validate_7z(path, off)
    if kind in ("rar4", "rar5"):
        return True
    return True


def detect_all(path, progress=None, cancel=None):
    """综合探测，返回候选列表 [dict(kind, start, size, note)]，按起点排序"""
    size = os.path.getsize(path)
    results = []

    # 3.2：先走 ZIP 的尾部 EOCD 快速路径（O(1)，不用读整个文件）。命中就只扫
    # [zip 起点, EOF] 找同段的其它格式签名；未命中才退回整文件扫描。
    # （3.1 及以前无条件把整个文件读一遍，还原几百 MB/几 GB 的视频要白读全程。）
    z = detect_zip(path)
    if z is not None:
        hits = scan_signatures(path, progress=progress, cancel=cancel, start_at=z["start"])
    else:
        hits = scan_signatures(path, progress=progress, cancel=cancel)
        z = detect_zip(path, hits=[h for h in hits if h[1] == "zip"])
    if z:
        results.append({
            "kind": "zip",
            "start": z["start"],
            "size": size - z["start"],
            "note": "中央目录(EOCD)权威定位%s，改后缀或直接用 7-Zip 打开即可解压" % (
                "" if z["entries"] is None else "，含 %d 个条目" % len(z["entries"])),
            "entries": z["entries"],
        })

    seen = set()
    zip_hits_kept = 0
    for off, kind in hits:
        if kind == "zip":
            if z is not None:
                continue  # 已由 EOCD 权威定位，忽略压缩包内部的局部文件头噪声
            zip_hits_kept += 1
            if zip_hits_kept > 3:
                continue
        if (off, kind) in seen:
            continue
        seen.add((off, kind))
        if len(results) > 12:
            break
        if not candidate_valid(path, off, kind):
            continue
        label = {"rar4": "rar", "rar5": "rar"}.get(kind, kind)
        note = "头部签名扫描定位"
        if label in ("rar", "7z"):
            note += "；该格式签名在文件头部，改后缀无法解压，请用 7-Zip 打开这个伪装文件"
        results.append({
            "kind": label,
            "start": off,
            "size": size - off,
            "note": note,
        })

    # 去重排序，优先 zip
    results.sort(key=lambda d: (d["kind"] != "zip", d["start"]))
    return results


# ---------------------------------------------------------------- 核心：压缩

def make_zip_py(sources, out_path, progress=None):
    """纯 Python 打包（无加密）。sources 可以是文件或文件夹"""
    files = []
    for s in sources:
        if os.path.isdir(s):
            parent = os.path.dirname(os.path.abspath(s))
            for root, dirs, fs in os.walk(s):
                for fn in fs:
                    full = os.path.join(root, fn)
                    arc = os.path.relpath(full, parent).replace(os.sep, "/")
                    files.append((full, arc))
        elif os.path.isfile(s):
            files.append((s, os.path.basename(s)))
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for i, (full, arc) in enumerate(files):
            zf.write(full, arc)
            if progress:
                progress(i + 1, len(files))
    return len(files)


def make_zip_7z(sources, out_path, password=None, aes=False, progress=None):
    """用 7-Zip 打包（可选密码）。返回 True 表示成功"""
    seven = find_7z()
    if not seven:
        return False
    cmd = [seven, "a", "-tzip", "-mx=5", "-y", "-bso0", "-bsp0", out_path] + list(sources)
    if password:
        cmd.insert(1, "-p" + password)
        cmd.insert(1, "-mem=" + ("AES256" if aes else "ZipCrypto"))
    try:
        p = subprocess.run(cmd, capture_output=True, **no_window_kwargs())
    except Exception:
        return False
    return p.returncode == 0 and os.path.isfile(out_path)


# ---------------------------------------------------------------- 核心：提取

def copy_range(path, start, out_path, progress=None, cancel=None):
    """把 path 从 start 复制到结尾，生成独立的压缩包文件"""
    total = os.path.getsize(path) - start
    done = 0
    with open(path, "rb") as fi, open(out_path, "wb") as fo:
        fi.seek(start)
        while True:
            if cancel and cancel():
                raise RuntimeError("用户取消")
            buf = fi.read(CHUNK)
            if not buf:
                break
            fo.write(buf)
            done += len(buf)
            if progress:
                progress(done, total)
    return total


def _safe_members(zf, base):
    """防目录穿越"""
    out = []
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ":" in name.split("/")[0]:
            continue
        target = os.path.normpath(os.path.join(base, name))
        if not target.startswith(os.path.normpath(base)):
            continue
        out.append(info)
    return out


def zip_is_aes(path):
    """判断 ZIP 是否用了 AES 加密（Python 标准库不支持读取）"""
    try:
        with zipfile.ZipFile(path) as zf:
            for zi in zf.infolist():
                if zi.compress_type == 99:   # WinZip AES
                    return True
                if zi.flag_bits & 0x1:       # 传统 ZipCrypto，标准库可读
                    continue
        return False
    except Exception:
        return False


def extract_zip(path, dest_dir, password=None, progress=None):
    """直接解压 ZIP（支持 ZipCrypto 密码）。返回 (成功, 消息)"""
    if zip_is_aes(path):
        return False, "该压缩包使用 AES-256 加密，Python 无法读取，已转交 7-Zip 处理"
    try:
        with zipfile.ZipFile(path) as zf:
            if password:
                zf.setpassword(password.encode("utf-8"))
            members = _safe_members(zf, dest_dir)
            total = len(members)
            for i, info in enumerate(members):
                zf.extract(info, dest_dir)
                if progress:
                    progress(i + 1, total)
            return True, "已解压 %d 个条目" % total
    except NotImplementedError as e:
        return False, "该压缩包使用了 AES 加密，Python 不支持直接解压：%s" % e
    except RuntimeError as e:
        return False, "解压失败（可能是密码错误）：%s" % e
    except Exception as e:
        return False, "解压失败：%s" % e


def extract_with_7z(path, dest_dir, password=None):
    seven = find_7z()
    if not seven:
        return False, "本机未找到 7-Zip，无法解压该格式"
    cmd = [seven, "x", "-y", "-bso0", "-bsp0", path, "-o" + dest_dir]
    if password:
        cmd.insert(1, "-p" + password)
    try:
        p = subprocess.run(cmd, capture_output=True, **no_window_kwargs())
    except Exception as e:
        return False, "调用 7-Zip 失败：%s" % e
    if p.returncode == 0:
        return True, "7-Zip 解压完成"
    msg = p.stderr.decode("utf-8", "ignore")[-500:]
    return False, "7-Zip 解压失败：%s" % msg


def extract_with_unrar(path, dest_dir, password=None):
    unrar = find_unrar()
    if not unrar:
        return False, "本机未找到 WinRAR/UnRAR"
    cmd = [unrar, "x", "-y", path, dest_dir + os.sep]
    if password:
        cmd.insert(1, "-p" + password)
    try:
        p = subprocess.run(cmd, capture_output=True, **no_window_kwargs())
    except Exception as e:
        return False, "调用 UnRAR 失败：%s" % e
    if p.returncode == 0:
        return True, "WinRAR 解压完成"
    return False, "WinRAR 解压失败：%s" % p.stderr.decode("gbk", "ignore")[-500:]


# ---------------------------------------------------------------- 批量试密码

PT_OK, PT_BAD, PT_ERR = "ok", "bad", "err"


def mask_password(p):
    """日志里给密码打码：留首尾，中间打 *"""
    p = p or ""
    if len(p) <= 2:
        return "*" * max(1, len(p))
    if len(p) <= 5:
        return p[0] + "*" * (len(p) - 2) + p[-1]
    return p[:2] + "*" * (len(p) - 4) + p[-2:]


def try_archive_password(archive, password, seven=None):
    """用 7-Zip 的 t（测试）命令试一个密码 —— 只校验，不解压、不落盘。

    返回 (状态, 说明)，状态是 PT_OK / PT_BAD / PT_ERR。
    7-Zip 的返回码：0 正常、2 出错。**注意"密码错"和"这压根不是压缩包"都是 2**，
    所以 2 的时候要再看输出：只有它真的抱怨了密码/加密，才算密码不对，
    否则一律当作"打不开"（文件损坏、不是压缩包、路径不对都别报成密码错）。
    """
    seven = seven or find_7z()
    if not seven:
        return PT_ERR, "找不到 7-Zip"
    if not os.path.isfile(archive):
        return PT_ERR, "文件不存在：%s" % archive
    cmd = [seven, "t", "-y", "-bso0", "-bsp0", "-p" + (password or ""), archive]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=240,
                           **no_window_kwargs())
    except subprocess.TimeoutExpired:
        return PT_ERR, "测试超时（包太大或 7-Zip 卡住了）"
    except Exception as e:
        return PT_ERR, "调用 7-Zip 失败：%s" % e
    out = (p.stderr or p.stdout or b"").decode("utf-8", "ignore")
    out = " ".join(out.split())
    if p.returncode == 0:
        return PT_OK, "密码正确"
    low = out.lower()
    if p.returncode == 2 and ("password" in low or "encrypted" in low):
        return PT_BAD, "密码不对"
    return PT_ERR, "7-Zip 打不开这个文件%s" % (("：" + out[:120]) if out else "")


def dedup_passwords(vault):
    """把密码库里的密码去重、去空，保持原有顺序"""
    out, seen = [], set()
    for it in vault or []:
        p = (it.get("pwd") or "") if isinstance(it, dict) else (it or "")
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _crack_workers(n):
    """试密码并发数（3.3）：候选少于 8 条就串行（日志/计数与老版本完全一致），
    多了才并行，最多 8 路（每条起一个 7z 进程，再多只会抢 CPU）。"""
    if n < 8:
        return 1
    try:
        cpu = os.cpu_count() or 2
    except Exception:
        cpu = 2
    return max(1, min(8, cpu, n))


def crack_archive_password(archive, passwords, seven=None, log=None, cancel=None,
                           workers=None):
    """逐个试密码，试出能打开 archive 的那一个 —— 纯逻辑，界面和 CLI 共用。

    先试空密码（没加密的包直接放过，不白试一轮）。
    返回 (状态, 密码, 试了几个)：
      ok     找到密码（密码可能就是空串 → 表示这个包没加密）
      miss   全试完了，一个都不对
      cancel 中途取消
      err    打不开（不是压缩包 / 文件不存在 / 7-Zip 缺失），第二项是说明
    log(消息, tag) 回调用来往界面写进度；cancel 是个单元素列表，[0] 为真就停。
    workers：试密码并发数；None = 自动（<8 条串行，>=8 条 4~8 路）。
    """
    seven = seven or find_7z()
    if not seven:
        return PT_ERR, "找不到 7-Zip", 0
    if not os.path.isfile(archive):
        return PT_ERR, "文件不存在：%s" % archive, 0

    total = len(passwords)
    st, msg = try_archive_password(archive, "", seven)
    if st == PT_OK:
        return PT_OK, "", 0
    if st == PT_ERR:
        return PT_ERR, msg, 0

    if workers is None:
        workers = _crack_workers(total)
    workers = max(1, min(int(workers or 1), max(1, total)))

    if workers <= 1:
        for i, p in enumerate(passwords, 1):
            if cancel and cancel[0]:
                return "cancel", "", i - 1
            st, msg = try_archive_password(archive, p, seven)
            if st == PT_OK:
                return PT_OK, p, i
            if st == PT_ERR:
                return PT_ERR, msg, i
            if log:
                log("[%d/%d] %s … 不对" % (i, total, mask_password(p)), "muted")
        return "miss", "", total

    # 并行：按窗口提交、按原顺序收结果 —— 返回的 tried 和串行完全一致（命中的位置）
    base = 0
    while base < total:
        if cancel and cancel[0]:
            return "cancel", "", base
        batch = list(enumerate(passwords[base:base + workers], base + 1))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [(i, p, ex.submit(try_archive_password, archive, p, seven))
                    for i, p in batch]
            results = []
            for i, p, fut in futs:
                try:
                    s, m = fut.result()
                except Exception as e:
                    s, m = PT_ERR, "调用 7-Zip 失败：%s" % e
                results.append((i, p, s, m))
        for i, p, s, m in results:
            if s == PT_OK:
                return PT_OK, p, i
            if s == PT_ERR:
                return PT_ERR, m, i
            if log:
                log("[%d/%d] %s … 不对" % (i, total, mask_password(p)), "muted")
        base += len(batch)
    return "miss", "", total


# ---------------------------------------------------------------- 3.3 一键解压
#
# 「还原」页一键解压，以及 CLI 的 `unpack` / `crack` 共用这三块：
#   1) archive_kind_of()     按文件名认压缩包类型（含分卷第一卷 .001 / .part1.rar）
#   2) _unpack_real_archive() 对真实磁盘上的一个压缩包：空密码 → 密码库逐个试 → 解压
#   3) smart_unpack()        对伪装文件：嗅探 → 切出数据段 → 上面那步 → 递归内层包/分卷
# 全程不落盘密码、不写 passwords.dat。


def archive_kind_of(name):
    """按文件名判断压缩包类型：'zip' / 'rar' / '7z' / 'vol' / ''。

    'vol' = 分卷的第一卷（xxx.7z.001 / xxx.zip.001 / xxx.part1.rar）；
    第 2 卷往后（.002、part2.rar…）返回 ''，不单独当入口。
    """
    low = os.path.basename(name or "").lower()
    if not low:
        return ""
    m = re.search(r"\.part(\d+)\.rar$", low)
    if m:
        return "vol" if int(m.group(1)) == 1 else ""
    m = re.search(r"\.(zip|rar|7z)\.(\d{3})$", low)
    if m:
        return "vol" if m.group(2) == "001" else ""
    for ext, kind in ((".zip", "zip"), (".rar", "rar"), (".7z", "7z")):
        if low.endswith(ext):
            return kind
    return ""


def _nested_stem(name):
    """内层压缩包解到哪个子目录：去掉 .zip/.rar/.7z/.001/.part1.rar 后缀"""
    base = os.path.basename(name or "")
    low = base.lower()
    m = re.search(r"\.part0*1\.rar$", low)
    if m:
        return base[:m.start()] or "inner"
    m = re.search(r"\.(zip|rar|7z)\.001$", low)
    if m:
        return base[:m.start()] or "inner"
    return os.path.splitext(base)[0] or "inner"


def _kind_of_volume_head(path):
    """分卷第一卷具体是哪类：rar 的分卷看后缀 .rar，其余按 .zip.001 / .7z.001 判断"""
    low = (path or "").lower()
    if low.endswith(".rar"):
        return "rar"
    if ".zip." in low:
        return "zip"
    if ".7z." in low:
        return "7z"
    if low.endswith(".zip.001"):
        return "zip"
    return "7z"


def _extract_archive_file(archive, dest, password=None):
    """解一个真实存在磁盘上的压缩包（zip/rar/7z/分卷第一卷）。返回 (ok, msg)"""
    ok, msg = extract_with_7z(archive, dest, password)
    if ok:
        return True, msg
    low = archive.lower()
    if low.endswith(".rar") or ".part" in os.path.basename(low):
        ok2, msg2 = extract_with_unrar(archive, dest, password)
        if ok2:
            return True, msg2
        msg = msg + "；" + msg2
    if low.endswith(".zip"):
        ok3, msg3 = extract_zip(archive, dest, password)
        if ok3:
            return True, msg3
    return False, msg


def _unpack_real_archive(arch, out_dir, pwds, seven=None, log=None, cancel=None):
    """解一个真实存在的压缩包文件：先空密码，不行拿密码库逐条试。

    返回 (ok, hit, tried, msg)。七个字：纯逻辑，线程安全，GUI/CLI 共用。
    """
    st, pwd, tried = crack_archive_password(arch, pwds, seven=seven, log=log, cancel=cancel)
    if st == "cancel":
        return False, "", tried, "已取消"
    if st == PT_ERR:
        return False, "", tried, "打不开：%s" % pwd
    if st == "miss":
        return False, "", tried, "密码库里的 %d 个密码都不对" % len(pwds)
    ok, msg = _extract_archive_file(arch, out_dir, pwd or None)
    if not ok:
        return False, pwd, tried, msg
    return True, pwd, tried, msg


def smart_unpack(path, dest_dir, passwords=None, progress=None, log=None,
                 cancel=None, max_depth=2):
    """一键解压（3.3）：嗅探 → 切数据段 → 自动试密码 → 解压 → 递归内层压缩包/分卷。

    path       伪装文件（也可以直接是普通压缩包 / 分卷第一卷）
    dest_dir   解到哪个目录
    passwords  候选密码列表（字符串或 {"pwd":...} 都行；会自动去重去空）
    max_depth  最多再往下钻几层内层压缩包（默认 2）
    返回 dict(ok, dest, hit, tried, layers, nested, msg, kind) —— 不抛异常。
    """
    def _log(m, tag=None):
        if log:
            log(m, tag)

    res = {"ok": False, "dest": dest_dir, "hit": "", "tried": 0,
           "layers": 0, "nested": [], "msg": "", "kind": ""}
    pwds = dedup_passwords(list(passwords or []))
    src = os.path.abspath(path) if path else ""
    if not src or not os.path.isfile(src):
        res["msg"] = "文件不存在：%s" % (path or "")
        return res
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except Exception as e:
        res["msg"] = "无法创建目标目录：%s" % e
        return res
    seven = find_7z()

    # 1) 嗅探：优先用嵌入的压缩包；没有就把文件本身当压缩包（普通 zip / 分卷第一卷）
    tmpdir = None
    try:
        try:
            cands = detect_all(src, progress=progress, cancel=cancel)
        except Exception:
            cands = []
        if cands:
            kind = cands[0]["kind"]
            start = int(cands[0]["start"])
            tmpdir = tempfile.mkdtemp(prefix="fd_unpack_")
            ext = {"zip": ".zip", "rar": ".rar", "7z": ".7z"}.get(kind, ".bin")
            arch = os.path.join(tmpdir, "payload" + ext)
            _log("找到内嵌压缩包（%s，偏移 %d），正在提取数据段…" % (kind, start), "muted")
            copy_range(src, start, arch, progress=progress, cancel=cancel)
        else:
            nk = archive_kind_of(src)
            if not nk:
                res["msg"] = "没有在这个文件里找到压缩包"
                return res
            kind = _kind_of_volume_head(src) if nk == "vol" else nk
            arch = src
        res["kind"] = kind

        ok, hit, tried, msg = _unpack_real_archive(
            arch, dest_dir, pwds, seven=seven, log=_log, cancel=cancel)
        res["tried"] = tried
        res["hit"] = hit
        if not ok:
            res["msg"] = msg
            _log("解压失败：%s" % msg, "err")
            return res
        res["ok"] = True
        res["layers"] = 1
        res["msg"] = msg
        _log(msg, "ok")
        if hit:
            _log("密码命中：%s（第 %d 个%s）" % (
                mask_password(hit), tried, ""), "ok")
        elif tried == 0:
            _log("这个包没加密，直接解开了", "muted")
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # 2) 递归内层：解出来的目录里如果还有压缩包（含分卷第一卷），继续解到同名子目录
    frontier = [(dest_dir, 0)]
    while frontier:
        cur, depth = frontier.pop(0)
        if depth >= max_depth:
            continue
        try:
            names = sorted(os.listdir(cur))
        except Exception:
            continue
        for nm in names:
            full = os.path.join(cur, nm)
            if not os.path.isfile(full):
                continue
            if not archive_kind_of(nm):
                continue
            stem = _nested_stem(nm)
            sub = os.path.join(cur, stem)
            if os.path.exists(sub):
                sub = os.path.join(cur, stem + "_" + str(depth + 1))
            try:
                os.makedirs(sub, exist_ok=True)
            except Exception:
                continue
            res["nested"].append(os.path.relpath(sub, dest_dir))
            _log("发现内层压缩包：%s，尝试解开…" % nm, "info")
            ok2, hit2, tried2, msg2 = _unpack_real_archive(
                full, sub, pwds, seven=seven, log=_log, cancel=cancel)
            if ok2:
                res["layers"] += 1
                if hit2 and not res["hit"]:
                    res["hit"] = hit2
                _log("内层解开：%s（%s）" % (nm, msg2), "ok")
                frontier.append((sub, depth + 1))
            else:
                _log("内层没解开：%s（%s）" % (nm, msg2), "warn")
                try:
                    if not os.listdir(sub):
                        os.rmdir(sub)
                        if res["nested"] and res["nested"][-1] == os.path.relpath(sub, dest_dir):
                            res["nested"].pop()
                except Exception:
                    pass
    return res


# ---------------------------------------------------------------- 3.3 版本检查

def version_tuple(v):
    """'v3.3' / '3.10.2' → (3, 3) / (3, 10, 2)：只取数字段，非数字截断"""
    out = []
    for part in str(v or "").strip().lstrip("vV").split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    while len(out) < 2:
        out.append(0)
    return tuple(out)


def version_newer(tag, cur):
    """tag 比 cur 新返回 True（只比数字段，3.10 > 3.9）"""
    return version_tuple(tag) > version_tuple(cur)


def pick_release_exe_asset(assets):
    """从 GitHub Release 的 assets 里挑出要下载的 exe：
    优先名字里带 vault 的（含密码库的附件），其次任意 .exe。没有返回 None。"""
    exes = []
    for a in assets or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if name.lower().endswith(".exe") and url:
            try:
                size = int(a.get("size") or 0)
            except Exception:
                size = 0
            exes.append({"name": name, "url": url, "size": size})
    if not exes:
        return None
    for a in exes:
        if "vault" in a["name"].lower():
            return a
    return exes[0]


def _fetch_latest_release_html(timeout=5.0):
    """GitHub API 不可用时（例如 403 rate limit）的兜底：
    请求 Releases 的 /releases/latest（不经过 API），跟随跳转拿到 tag，
    再按发布约定拼出附件直链 FileDisguiser-<tag>-win64-vault.exe。"""
    try:
        import urllib.request
        import urllib.parse
        req = urllib.request.Request(
            GITHUB_RELEASES_URL + "/latest",
            headers={"User-Agent": "FileDisguiser/%s" % APP_VERSION}, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final = r.geturl() or ""
        m = re.search(r"/releases/tag/([^/?#]+)", final)
        if not m:
            return None
        tag = urllib.parse.unquote(m.group(1)).strip()
        if not tag:
            return None
        name = "FileDisguiser-%s-win64-vault.exe" % tag
        return {
            "tag": tag,
            "html_url": "%s/tag/%s" % (GITHUB_RELEASES_URL, tag),
            "notes": "", "published": "",
            "asset": {"name": name,
                      "url": "%s/releases/download/%s/%s" % (GITHUB_REPO_URL, tag, name),
                      "size": 0},
        }
    except Exception:
        return None


def fetch_latest_release(timeout=5.0):
    """查 GitHub 最新 Release，返回 dict(tag/html_url/notes/published/asset)；
    离线 / 超时 / 任何异常返回 None（静默）。asset 是 pick_release_exe_asset 的结果。
    API 被限流（403）或返回空 tag 时退到 _fetch_latest_release_html() 兜底。"""
    try:
        import urllib.request
        req = urllib.request.Request(
            UPDATE_API, headers={"User-Agent": "FileDisguiser/%s" % APP_VERSION,
                                 "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        tag = (data.get("tag_name") or "").strip()
        if not tag:
            return _fetch_latest_release_html(timeout)
        return {
            "tag": tag,
            "html_url": data.get("html_url") or (GITHUB_RELEASES_URL + "/tag/" + tag),
            "notes": (data.get("body") or "").strip(),
            "published": data.get("published_at") or "",
            "asset": pick_release_exe_asset(data.get("assets") or []),
        }
    except Exception:
        return _fetch_latest_release_html(timeout)


def check_latest_release(timeout=4.0):
    """查 GitHub 最新 Release 的 tag。离线 / 超时 / 任何异常一律返回 ("", "")，静默。"""
    rel = fetch_latest_release(timeout)
    if not rel:
        return "", ""
    return rel["tag"], rel["html_url"]


def _looks_like_pe(data):
    """是不是 Windows 可执行文件（MZ 头 + 大于 1MB，挡住下到错误页面/半截文件）"""
    return (isinstance(data, (bytes, bytearray)) and len(data) > 1024 * 1024
            and data[:2] == b"MZ")


def download_release_asset(url, dest_path, progress=None, cancel=None, timeout=30.0,
                           expect_size=0):
    """从 GitHub Release 附件直链下载到 dest_path（先写 .part，完整了再改名）。

    progress(已下载, 总字节或 0)；cancel() 为真时中止；expect_size>0 时校验大小。
    返回文件字节数；失败抛 RuntimeError（带中文原因）。"""
    import urllib.request
    if not url:
        raise RuntimeError("没有下载链接")
    part = dest_path + ".part"
    done = 0
    total = int(expect_size or 0)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "FileDisguiser/%s" % APP_VERSION,
            "Accept": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            cl = r.headers.get("Content-Length")
            if cl and str(cl).isdigit():
                total = int(cl)
            with open(part, "wb") as fo:
                while True:
                    if cancel and cancel():
                        raise RuntimeError("已取消")
                    chunk = r.read(64 * 1024)
                    if not chunk:
                        break
                    fo.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        if done <= 0:
            raise RuntimeError("下载到的文件是空的")
        if expect_size and done != int(expect_size):
            raise RuntimeError("下载不完整（%d / %d 字节）" % (done, int(expect_size)))
        os.replace(part, dest_path)
        return done
    except Exception:
        try:
            if os.path.isfile(part):
                os.remove(part)
        except Exception:
            pass
        raise


def update_tmp_bytes(new_data, old_items):
    """拼出要替换回 exe 的新字节：新 exe 先剥掉自带的 FDSELF 尾缀；
    旧程序里有自存密码库（old_items 非 None）就把它接在新 exe 尾巴上，升级不丢密码。

    返回 (bytes, carried)。"""
    cut = _self_cut_len(new_data)
    body = bytes(new_data[:cut])
    if old_items is None:
        return body, False
    return body + _self_build_tail(old_items), True


def prepare_update_tmp(downloaded_path, tmp_path, old_items=None):
    """把下载好的新 exe 处理成待替换的 tmp。返回 (ok, msg, carried_count_or_None)。"""
    try:
        with open(downloaded_path, "rb") as f:
            data = f.read()
    except Exception as e:
        return False, "读不到下载的文件：%s" % e, None
    if data[:2] != b"MZ":
        return False, "下载到的不是有效的 Windows 程序（可能下到了错误页面）", None
    if len(data) <= 1024 * 1024:
        return False, "下载的文件太小（%s），不像是完整的程序" % human_size(len(data)), None
    body, carried = update_tmp_bytes(data, old_items)
    try:
        with open(tmp_path, "wb") as f:
            f.write(body)
    except Exception as e:
        return False, "写不进临时文件：%s" % e, None
    if carried:
        n = len(old_items or [])
        return True, "已保留软件内密码库 %d 条" % n, n
    return True, "新版本将使用其内置密码库", None


def open_url(url):
    """用系统默认浏览器打开链接"""
    try:
        import webbrowser
        webbrowser.open(url)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 高清打包流程

def pack(carrier, sources, out_path, password=None, aes=False,
         use_7z=True, progress=None, log=None, cancel=None):
    """完整伪装流程。progress 回调 (阶段文本, 当前, 总数)"""
    def _log(m):
        if log:
            log(m)

    if not os.path.isfile(carrier):
        raise RuntimeError("载体文件不存在：%s" % carrier)
    if not sources:
        raise RuntimeError("没有选择要隐藏的内容")
    # 统一转成绝对路径：这样 7-Zip 只会保存文件名/文件夹名，不会带上中间目录
    carrier = os.path.abspath(carrier)
    out_path = os.path.abspath(out_path)
    sources = [os.path.abspath(os.path.normpath(s)) for s in sources]
    for s in sources:
        if not os.path.exists(s):
            raise RuntimeError("找不到要隐藏的内容：%s" % s)

    tmp_zip = out_path + ".~packing.zip"
    if os.path.exists(tmp_zip):
        os.remove(tmp_zip)

    try:
        # 1. 打包
        _log("正在压缩 %d 项内容..." % len(sources))
        if progress:
            progress("压缩", 0, 1)
        ok = False
        if use_7z and find_7z():
            ok = make_zip_7z(sources, tmp_zip, password=password, aes=aes)
            if ok:
                _log("使用 7-Zip 打包完成%s" % ("（加密）" if password else ""))
        if not ok:
            if password:
                _log("未找到 7-Zip，改用内置打包（不支持密码）")
            n = make_zip_py(sources, tmp_zip)
            _log("内置打包完成，共 %d 个文件" % n)
        if cancel and cancel():
            raise RuntimeError("用户取消")

        zsize = os.path.getsize(tmp_zip)
        _log("压缩包大小：%s" % human_size(zsize))

        # 2. 拼接
        _log("正在拼接载体与压缩包...")
        total = os.path.getsize(carrier) + zsize

        def _p(done, tot):
            if progress:
                progress("拼接", done, tot)

        concat_files(carrier, tmp_zip, out_path, progress=_p, cancel=cancel)
        _log("输出文件：%s（%s）" % (out_path, human_size(os.path.getsize(out_path))))

        # 3. 自校验
        z = detect_zip(out_path)
        if z:
            csize = os.path.getsize(carrier)
            _log("自检通过：尾部压缩包定位在偏移 %d（载体长度 %d）" % (z["start"], csize))
            if z["start"] != csize:
                _log("提示：偏移与载体长度不一致，但仍可能正常解压（zip 自带偏移补偿）")
        else:
            _log("自检警告：没有在输出文件尾部找到 ZIP 结构，请检查。")

        ratio = zsize / float(total) if total else 0
        if ratio > 0.6:
            _log("风险提示：隐藏数据占整体的 %.0f%%，文件体积异常容易被怀疑。" % (ratio * 100))

        return out_path
    finally:
        try:
            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)
        except Exception:
            pass


# ================================================================ 批量重命名
#
# 两块能力，够用就好：
#   1) 统一改后缀：mp4 / rar / zip …（下拉能选，也能自己手打任意后缀）
#   2) 批量删掉文件名里指定的文字，可以配多条规则
#      （比如同时删掉 "删"、".001"、"[下载]"）
# 所有改动先出预览，确认后才落盘；落盘用两阶段改名，避免 A->B 与 B->C 互相撞车。

RENAME_EXTS = ["不改", "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm",
               "jpg", "png", "gif", "bmp", "webp",
               "rar", "zip", "7z", "tar", "gz", "iso",
               "txt", "pdf", "mp3", "m4a"]

RN_OK = "待改名"
RN_SAME = "无变化"
RN_CONFLICT = "重名冲突"
RN_EXISTS = "目标已存在"
RN_BAD = "名字非法"

RN_BAD_CHARS = set('<>:"/\\|?*')


def rename_split_ext(name):
    """拆出 (主名, 扩展名带点)。'a.tar.gz' -> ('a.tar','.gz')；'a' -> ('a','')"""
    i = name.rfind(".")
    if i <= 0:                      # 没有点，或点在开头（如 .gitignore）
        return name, ""
    return name[:i], name[i:]


def rename_clean_ext(ext):
    """把用户输入的后缀规范化：'*.MP4' / ' .mp4 ' / 'MP4' -> 'mp4' 风格（保留大小写）"""
    e = (ext or "").strip()
    if e == "不改":
        return ""
    while e.startswith("*"):
        e = e[1:].strip()
    e = e.lstrip(".").strip()
    if e == "不改":
        return ""
    return e


def rename_strip_text(text, words, match_case=False):
    """从 text 里删掉 words 里的每一个词（可多词、按顺序全部删除）"""
    out = text
    for w in words:
        if not w:
            continue
        if match_case:
            out = out.replace(w, "")
        else:
            low_w = w.lower()
            while True:
                low = out.lower()
                j = low.find(low_w)
                if j < 0:
                    break
                out = out[:j] + out[j + len(w):]
    return out


def rename_new_name(name, opts):
    """按规则算新文件名。

    opts:
      words      : list[str] 要删除的文字
      match_case : bool 区分大小写
      name_only  : bool 只处理主文件名，后缀原样保留
      ext        : str  要统一成的后缀（"" 表示不改）
    """
    words = [w for w in (opts.get("words") or []) if w]
    base, ext = rename_split_ext(name)

    if opts.get("name_only"):
        base = rename_strip_text(base, words, opts.get("match_case"))
        new = base + ext
    else:
        new = rename_strip_text(name, words, opts.get("match_case"))

    want = rename_clean_ext(opts.get("ext"))
    if want:
        nb, _ = rename_split_ext(new)
        new = (nb + "." + want) if nb else ("." + want)
    return new


def rename_validate(new):
    """返回空串表示合法，否则返回原因"""
    if not new or new in (".", ".."):
        return "名字为空或非法"
    if any(c in RN_BAD_CHARS for c in new):
        return "含 Windows 不允许的字符"
    if new != new.rstrip(" ."):
        return "结尾是空格或点"
    return ""


def rename_plan(paths, opts):
    """算出改名计划。返回 [dict(src, dir, old, new, dst, status, note)]

    opts 额外项 auto_index：重名时自动加 (1)(2)… 变成可用名字
    """
    plan = []
    used = {}
    src_keys = set()
    for p in paths:
        try:
            src_keys.add(os.path.normcase(os.path.abspath(p)))
        except Exception:
            pass

    def _free(d, base, ext, used_keys):
        for i in range(1, 1000):
            cand = "%s (%d)%s" % (base, i, ext)
            key = os.path.normcase(os.path.abspath(os.path.join(d, cand)))
            if key not in used_keys and key not in src_keys \
                    and not os.path.exists(os.path.join(d, cand)):
                return cand, key
        return None, None

    for p in paths:
        d = os.path.dirname(p)
        old = os.path.basename(p)
        new = rename_new_name(old, opts)
        status, note = RN_OK, ""
        bad = rename_validate(new)
        if bad:
            status, note = RN_BAD, bad
        elif new == old:
            status, note = RN_SAME, "规则没有产生改动"
        else:
            dst = os.path.join(d, new)
            key = os.path.normcase(os.path.abspath(dst))
            if key in used:
                status, note = RN_CONFLICT, "和「%s」撞名" % used[key]
            elif key in src_keys:
                status, note = RN_CONFLICT, "和列表里另一个文件撞名"
            elif os.path.exists(dst):
                status, note = RN_EXISTS, "这个名字已被占用"
            if status in (RN_CONFLICT, RN_EXISTS) and opts.get("auto_index"):
                base, ext = rename_split_ext(new)
                cand, ckey = _free(d, base, ext, set(used) | {key})
                if cand:
                    new, key, status = cand, ckey, RN_OK
                    note = "重名，自动加了序号"
            used[key] = new
        plan.append({"src": p, "dir": d, "old": old, "new": new,
                     "dst": os.path.join(d, new), "status": status, "note": note})
    return plan


def rename_execute(plan, log=None):
    """两阶段改名。返回 (成功 [(src,dst)], 失败 [(src,错误)])"""
    def _log(m):
        if log:
            log(m)

    todo = [r for r in plan if r["status"] == RN_OK]
    if not todo:
        return [], []

    # 阶段一：先全部改成临时名（这样 A->B、B->C 这类链式改名不会打架）
    staged = []
    try:
        for r in todo:
            tmp = os.path.join(r["dir"], ".~fd_rn_%s.tmp" % os.urandom(5).hex())
            os.rename(r["src"], tmp)
            staged.append((tmp, r))
    except Exception:
        for tmp, r in reversed(staged):
            try:
                os.rename(tmp, r["src"])
            except Exception:
                pass
        raise

    # 阶段二：临时名 -> 目标名
    ok, errs = [], []
    for tmp, r in staged:
        try:
            os.rename(tmp, r["dst"])
            ok.append((r["src"], r["dst"]))
        except Exception as e:
            try:
                os.rename(tmp, r["src"])
            except Exception:
                pass
            errs.append((r["src"], str(e)))
            _log("改名失败：%s -> %s（%s）" % (r["old"], r["new"], e))
    return ok, errs


def rename_undo(pairs, log=None):
    """撤销一批改名（倒序还原），返回 (成功数, 失败 [(路径, 错误)])"""
    done, errs = [], []
    for src, dst in reversed(pairs):
        if not os.path.exists(dst):
            continue
        if os.path.exists(src):
            errs.append((dst, "原名字已被占用"))
            continue
        try:
            os.rename(dst, src)
            done.append((dst, src))
        except Exception as e:
            errs.append((dst, str(e)))
            if log:
                log("还原失败：%s（%s）" % (dst, e))
    return len(done), errs


# ================================================================ 常用密码库
#
# 密码保存在与程序同目录的 passwords.dat：
#   - FDENC2（2.8 起）：DPAPI **机器级**（CryptProtectData + CRYPTPROTECT_LOCAL_MACHINE）。
#     同一台电脑上换 Windows 账户仍然能读，换电脑解不开。
#   - FDENC1（2.7 及以前）：DPAPI **用户级**。同机换个账户就读不了 —— 2.8 起不再写这种，
#     但读的时候仍然认，方便把老库接过来。
#   - FDPW1：系统不支持 DPAPI 时降级成明文，并在界面上明确提示。
#
# 两条铁律：
#   1. 解不开的库**绝不删除、绝不覆盖**，只能改名存档（见 vault_park_locked）——
#      用户手里那份密文可能是唯一一份，冲掉就永久没了。
#   2. 读取失败时程序照常起来，只是密码库视图空着 + 顶部挂一条红字说明怎么救。
VAULT_FILE = "passwords.dat"
SEED_FILE = "passwords.seed.dat"  # 3.0 起：打包时把当时那份库封进 exe，换电脑首次运行自动落地
ENC_MAGIC = b"FDENC1"            # 老格式：用户级 DPAPI
ENC2_MAGIC = b"FDENC2"           # 中间格式：机器级 DPAPI（同机任何账户可读）
PLAIN_MAGIC = b"FDPW1"           # 老降级格式：明文（系统不支持 DPAPI 时）
PLAIN2_MAGIC = b"FDPW2"          # 2.9 起默认：明文 JSON，不加密
DPAPI_MACHINE = 0x4              # CRYPTPROTECT_LOCAL_MACHINE
LOCK_TAG = ".locked-"            # 解不开的库改名成 passwords.dat.locked-20261210-2156

# 3.1 起：密码库**存进 exe 自己尾部**（Appended Data），旁边不再生成 passwords.dat。
# 尾部区块格式：SELF_MAGIC + uint32(payload 长度) + payload(明文 JSON)。
# 读库优先级：exe 尾缀区 > 内置快照(passwords.seed.dat) > 空。
SELF_MAGIC = b"FDSELF"           # 尾缀区标记（跟 FDPW1/FDPW2 区分开，绝不误判成库文件头）

# 2.9 起**默认不加密**（用户明确要求：加密过的库换电脑就打不开，麻烦远大于收益）。
# 想恢复加密：把 settings.json 里 "vault_encrypt" 改成 true（见 vault_encrypt_enabled）。
VAULT_ENCRYPT_DEFAULT = False


# ---------------------------------------- 内置密码库（3.0）
#
# 目的：**只拷一个 exe 到别的电脑，双击就能看到里面存着的密码**。
# 做法：打包时把当时项目目录里的 passwords.dat 复制一份叫 passwords.seed.dat，
#       用 --add-data 塞进 exe；程序在**本地没有库文件**时，直接把这份读进内存显示。
# 边界（3.0.1 改的）：**只读，不落地**。打开程序**不会**在 exe 旁边生成 passwords.dat；
#       只有用户真的动了库（新增/编辑/删除/合并/导入/试密码命中排序）才写文件。
#       删掉 passwords.dat 等于「回到内置那 43 条」，而不是被程序立刻又生成一份。
# 代价：内置那份是**打包那一刻**的快照，之后在旧电脑上改的密码不会自动跑到别的电脑，
#       要同步就重新跑 build_exe.py（它会重新封一份当前库）。
def _vault_seed_candidates():
    """内置库可能在哪：onefile 解包目录、程序目录（源码运行时两者同一个）"""
    out = []
    for base in (bundle_dir(), app_dir()):
        p = os.path.join(base, SEED_FILE)
        if p not in out:
            out.append(p)
    return out


def find_seed_vault():
    """返回 exe 自带那份密码库的路径；没有就返回 ""（只认存在且非空）"""
    for p in _vault_seed_candidates():
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 0:
                return p
        except Exception:
            continue
    return ""


def builtin_vault_items():
    """把 exe 内置那份密码库读成条目列表 —— **只读，一个字节都不落盘**。

    没有内置库 / 读不开 / 0 条，一律返回 []。
    """
    p = find_seed_vault()
    if not p:
        return []
    try:
        with open(p, "rb") as f:
            raw = f.read()
        data, err = _vault_decode(raw)
        if err or not data:
            return []
        obj = json.loads(data.decode("utf-8"))
        items = obj.get("items", []) if isinstance(obj, dict) else []
        return _normalize_items(items)
    except Exception:
        return []


def seed_vault_info():
    """(内置库路径, 条数)。没有 / 解不开一律返回 ("", 0)，界面上也就不会瞎吹。"""
    p = find_seed_vault()
    items = builtin_vault_items()
    return (p, len(items)) if (p and items) else ("", 0)


def vault_source():
    """"self" = 存在软件里（exe 尾缀区，或还没写回的 journal）；
    "file" = 本地 passwords.dat；"builtin" = exe 内置快照；"none" = 都没有"""
    try:
        if _journal_read() is not None or _read_self_vault() is not None:
            return "self"
        if os.path.isfile(vault_path()):
            return "file"
        return "builtin" if builtin_vault_items() else "none"
    except Exception:
        return "none"


def vault_path():
    """密码库文件位置：固定放在程序（exe）同一个文件夹里，跟着程序走，
    拷走 exe 时把它一起拷走就带上了密码。

    只有该目录不可写时（例如装在 C:\\Program Files 又没管理员权限）
    才退到 %APPDATA%\\FileDisguiser。

    注意（3.0.1）：本函数**只定位、绝不写文件**。老版本那种「第一次运行把上一级
    或 %APPDATA% 里的库自动搬过来」的逻辑已经删掉了 —— 它会让人一打开 exe 就发现
    exe 旁边冒出个 passwords.dat，跟「打开不生成文件」的承诺冲突。本地没有库时，
    一律退回 exe 内置那份（见 vault_source / builtin_vault_items）。
    """
    base = app_dir()
    try:
        probe = os.path.join(base, ".wtest.tmp")
        with open(probe, "wb") as f:
            f.write(b"x")
        try:
            os.remove(probe)
        except Exception:
            pass          # 删不掉但写得进去，也算可写
        return os.path.join(base, VAULT_FILE)
    except Exception:
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                         "FileDisguiser")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        return os.path.join(d, VAULT_FILE)


def _dpapi(data, protect=True, machine=False):
    """调用 Windows DPAPI 加解密，失败返回 None

    machine=True 用 CRYPTPROTECT_LOCAL_MACHINE：钥匙挂在**这台电脑**上而不是当前用户，
    同一个 Windows 里换账户照样能读（换台电脑解不开）。
    解密时两个 scope 都试：DPAPI 是按密文里记录的 key 类型找钥匙的，
    所以同一段密文用哪个 scope 传进去都一样，先试用户级再试机器级最省事。
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32

        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        fn.restype = wintypes.BOOL
        fn.argtypes = [ctypes.POINTER(BLOB), wintypes.LPCWSTR,
                       ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.c_void_p,
                       wintypes.DWORD, ctypes.POINTER(BLOB)]
        flags = DPAPI_MACHINE if machine else 0
        blob_in = BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                              ctypes.POINTER(ctypes.c_char)))
        bin_buf = blob_in.pbData      # 保住缓冲区引用，别被 GC
        blob_out = BLOB()
        if not fn(ctypes.byref(blob_in), None, None, None, None, flags,
                  ctypes.byref(blob_out)):
            return None
        try:
            out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
        del bin_buf
        return out
    except Exception:
        return None


def _vault_decode(raw):
    """把密码库文件内容解成 JSON 字节。

    返回 (payload, err)：err 非空表示「这份库是加密的，但本机没有那把钥匙」——
    这种情况必须原样保留文件，绝不能当成空库去覆盖。
    """
    if raw.startswith(ENC2_MAGIC):
        blob = raw[len(ENC2_MAGIC):]
        dec = _dpapi(blob, protect=False, machine=True) or _dpapi(blob, protect=False)
        if dec is None:
            return None, "locked"
        return dec, ""
    if raw.startswith(ENC_MAGIC):
        blob = raw[len(ENC_MAGIC):]
        dec = _dpapi(blob, protect=False) or _dpapi(blob, protect=False, machine=True)
        if dec is None:
            return None, "locked"
        return dec, ""
    if raw.startswith(PLAIN2_MAGIC):
        return raw[len(PLAIN2_MAGIC):], ""
    if raw.startswith(PLAIN_MAGIC):
        return raw[len(PLAIN_MAGIC):], ""
    return raw, ""


def vault_encrypt_enabled():
    """密码库要不要加密。**默认不加密**（2.9 起）。

    加密的代价（实测踩过）：DPAPI 钥匙挂在「那台电脑 + 那个账户」里，
    换电脑、换 Windows 账户、甚至重装系统，库就打不开了 —— 文件拷得走，钥匙拷不走。
    而里面存的是自己常用的解压密码，不是银行卡密码，加密带来的麻烦大于收益。

    要恢复加密：在同目录的 settings.json 里写 {"vault_encrypt": true}。
    """
    try:
        v = load_settings().get("vault_encrypt", VAULT_ENCRYPT_DEFAULT)
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)
    except Exception:
        return VAULT_ENCRYPT_DEFAULT


def vault_readable(path):
    """这份库本机能不能真的解出来（搬旧库前先验一下）"""
    try:
        raw = open(path, "rb").read()
    except Exception:
        return False
    payload, err = _vault_decode(raw)
    if err or not payload:
        return False
    try:
        json.loads(payload.decode("utf-8"))
    except Exception:
        return False
    return True


def vault_park_locked(path=None):
    """把解不开的密码库**改名存档**（绝不删除），返回新路径；失败返回 ""。

    名字带时间戳：passwords.dat.locked-20261210-2156。
    这样程序可以拿空库正常起来，用户也不会在一无所知时把唯一一份密文冲掉。
    """
    p = path or vault_path()
    if not os.path.isfile(p):
        return ""
    ts = time.strftime("%Y%m%d-%H%M%S")
    dst = p + LOCK_TAG + ts
    n = 2
    while os.path.exists(dst):
        dst = "%s%s%s-%d" % (p, LOCK_TAG, ts, n)
        n += 1
    try:
        os.rename(p, dst)
        return dst
    except Exception:
        return ""


def vault_load_safe():
    """读密码库，解不开也不崩：把那份密文改名存档。

    返回 (items, 错误说明, 存档路径)。错误说明为空表示读成功了。
    """
    try:
        return vault_load(), "", ""
    except Exception as e:
        msg = str(e)
    return [], msg, vault_park_locked()


def _normalize_items(items):
    """把库里的原始条目洗成统一结构（name/pwd/note/used/hits，数字一律 int）"""
    out = []
    for it in items or []:
        if isinstance(it, dict) and it.get("pwd"):
            try:
                used = int(it.get("used") or 0)
            except Exception:
                used = 0
            try:
                hits = int(it.get("hits") or 0)
            except Exception:
                hits = 0
            out.append({"name": str(it.get("name") or ""),
                        "pwd": str(it["pwd"]),
                        "note": str(it.get("note") or ""),
                        "used": used,
                        "hits": hits})
    return out


# ---------------------------------------------------------------- 自存储（3.1：密码写回 exe 尾部；3.2 加 journal 兜底）
#
# 用户要求：加/删密码都**不要在 exe 旁边生成 passwords.dat**，密码要「存进软件里」。
# 一个已经打包好的 onefile exe 运行时没法改写自己（Windows 锁着正在运行的 exe），
# 所以用「尾部追加区 + 退出时提交」这套：
#   - 读：从 exe 文件尾部找 SELF_MAGIC，读回上次存的库；
#   - 写（3.2）：vault_save 记内存（_pending_self_items）的同时立刻写一份 journal
#         （%LOCALAPPDATA%\FileDisguiser\pending_vault.json，**不在 exe 旁边**）；
#         退出时（main() 的 finally）读原 exe + 拼新尾缀写进 .self.tmp，再由 helper
#         （等父进程退干净、exe 解锁后）替换回 exe 并删掉 journal。
# 3.2 的 journal 兜底：崩溃 / 被任务管理器结束 / helper 没跑成，改动都不丢 ——
# 下次启动读 journal 恢复成待提交，退出时重新写回。exe 旁边自始至终只有它自己一个文件。
_pending_self_items = None     # 待提交进 exe 尾部的密码库（None = 没改过）
_journal_recovered = False     # 启动时是否从 journal 恢复了上次没写回的改动

SELF_HELPER = "selfcommit_helper.ps1"   # 独立自更新脚本（随主 exe 封进来，见 build_exe）


def _self_exe_path():
    """当前程序对应 exe 的绝对路径；源码运行（非 frozen）返回 ""（不可用，退回内置）"""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    return ""


def _self_tmp_path(exe):
    """提交用的临时文件路径（跟 exe 同目录，名字带 .self.tmp）"""
    return exe + ".self.tmp"


def _self_helper_path():
    """找自更新 helper：优先程序目录，其次 onefile 解包目录（_MEIPASS）"""
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(bundle_dir(), SELF_HELPER))
        cands.append(os.path.join(app_dir(), SELF_HELPER))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), SELF_HELPER))
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except Exception:
            continue
    return ""


def _powershell_exe():
    """找 Windows PowerShell（自更新助手是 .ps1 脚本，由它来跑；Win10/11 自带）"""
    cands = []
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    cands.append(os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"))
    cands.append(os.path.join(root, "Sysnative", "WindowsPowerShell", "v1.0", "powershell.exe"))
    try:
        w = shutil.which("powershell")
        if w:
            cands.append(w)
    except Exception:
        pass
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except Exception:
            continue
    return ""


# ---- 3.2 journal：崩溃 / 被杀 / helper 失败时的兜底（在 %LOCALAPPDATA%，不在 exe 旁边）
def _journal_path():
    """待提交密码库的 journal 路径；源码运行或没有 LOCALAPPDATA 时返回 ""（禁用）"""
    if not getattr(sys, "frozen", False):
        return ""
    base = os.environ.get("LOCALAPPDATA") or ""
    if not base:
        return ""
    return os.path.join(base, "FileDisguiser", "pending_vault.json")


def _journal_write(items):
    """把待提交的库写进 journal（原子替换）。成功返回 True。"""
    p = _journal_path()
    exe = _self_exe_path()
    if not p or not exe:
        return False
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "exe": exe, "items": items}, f, ensure_ascii=False)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def _journal_read():
    """读 journal，只认「写给当前 exe」的；没有 / 读坏 / 别的 exe 的返回 None"""
    p = _journal_path()
    exe = _self_exe_path()
    if not p or not exe or not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            obj = json.load(f)
        if not isinstance(obj, dict):
            return None
        jexe = str(obj.get("exe") or "")
        if not jexe or os.path.normcase(os.path.abspath(jexe)) != os.path.normcase(exe):
            return None
        raw = obj.get("items")
        if not isinstance(raw, list):
            return None
        return _normalize_items(raw)
    except Exception:
        return None


def _journal_clear():
    """删掉 journal（写完 exe 之后调用；helper 成功时也会删）"""
    p = _journal_path()
    if not p:
        return
    try:
        if os.path.isfile(p):
            os.remove(p)
    except Exception:
        pass


def _recover_pending_on_start():
    """启动时调（frozen）：清掉上次残留的 .self.tmp，并从 journal 恢复没写回的库。
    返回 True 表示恢复了改动（界面要提示）。"""
    global _pending_self_items, _journal_recovered
    exe = _self_exe_path()
    if not exe:
        return False
    try:
        tmp = _self_tmp_path(exe)
        if os.path.isfile(tmp):
            os.remove(tmp)          # 上次写了一半 / 被占没替换成功的临时文件
        # 3.5：更新下载中断 / 失败留下的半截文件
        for suf in (".update.dl", ".update.dl.part"):
            p = exe + suf
            if os.path.isfile(p):
                os.remove(p)
    except Exception:
        pass
    items = _journal_read()
    if items is None:
        return False
    cur = _read_self_vault()
    if cur is not None and cur == items:
        _journal_clear()            # 其实已经写进去了（helper 没来得及删 journal）
        return False
    _pending_self_items = items
    _journal_recovered = True
    return True


def _notify_commit_failed():
    """退出时没能把改动交给 helper —— Tk 已销毁，用原生消息框告知（并说明有 journal 兜底）"""
    msg = ("密码库的改动这次没能写回软件（可能是 exe 所在目录不可写，或缺少自更新助手）。\n"
           "改动已保存在本机恢复记录里，下次打开本软件会自动恢复并重试写回。")
    try:
        ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME + " v" + APP_VERSION, 0x10)
    except Exception:
        pass


# ---- 单实例（3.2）：两个窗口各改各的库，后退出那个 os.replace 会把前一个的改动整个覆盖掉
_single_instance_handle = None


def _acquire_single_instance():
    """同一份 exe（按 exe 路径区分）只允许开一个界面。返回 mutex 句柄；已有实例在跑返回 None。
    拿不到就放行（返回 1），不因为环境问题打不开程序。"""
    global _single_instance_handle
    if os.name != "nt":
        return 1
    try:
        import zlib
        key = os.path.normcase(_self_exe_path() or os.path.abspath(__file__))
        name = "Local\\FileDisguiser_%08x" % (zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF)
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        h = k32.CreateMutexW(None, False, name)
        if not h:
            return 1
        if k32.GetLastError() == 183:        # ERROR_ALREADY_EXISTS
            k32.CloseHandle(ctypes.c_void_p(h))
            return None
        _single_instance_handle = h
        return h
    except Exception:
        return 1


def _activate_existing_window():
    """已经有实例在跑：把它的窗口调回前台（单实例撞车时用）"""
    try:
        u = ctypes.windll.user32
        hwnd = u.FindWindowW(None, "%s v%s" % (APP_NAME, APP_VERSION)) or u.FindWindowW(None, APP_NAME)
        if hwnd:
            u.ShowWindow(hwnd, 9)            # SW_RESTORE
            u.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _self_mark_pending(items):
    """vault_save 时调用：把最新库记进内存 + 立刻写 journal（崩了/被杀也能恢复）。返回是否可用。"""
    global _pending_self_items
    if not _self_exe_path():
        return False
    _pending_self_items = list(items) if items is not None else []
    _journal_write(_pending_self_items)     # 3.2：先落恢复记录；写不进去也不挡主流程
    return True


def _read_self_vault():
    """从 exe 尾部读回密码库。返回 list[dict]；没有尾缀区/读坏返回 None。

    尾部区块布局（从后往前，方便反查）：
        payload(JSON) + SELF_MAGIC + u32(payload 长度)
    即文件最后 4 字节是长度，再往前 6 字节是 magic，再往前 len 字节是 payload。
    """
    exe = _self_exe_path()
    if not exe or not os.path.isfile(exe):
        return None
    try:
        import struct
        with open(exe, "rb") as f:
            f.seek(-(len(SELF_MAGIC) + 4), os.SEEK_END)
            head = f.read(len(SELF_MAGIC) + 4)
            if head[:len(SELF_MAGIC)] != SELF_MAGIC:
                return None
            (n,) = struct.unpack("<I", head[len(SELF_MAGIC):])
            if n < 0 or n > 64 * 1024 * 1024:
                return None
            f.seek(-(len(SELF_MAGIC) + 4 + n), os.SEEK_END)
            payload = f.read(n)
        obj = json.loads(payload.decode("utf-8"))
        items = obj.get("items", []) if isinstance(obj, dict) else []
        return _normalize_items(items)
    except Exception:
        return None


def _self_build_tail(items):
    """拼尾部区块字节：payload + SELF_MAGIC + u32(payload 长度)。长度在最后，便于反查。"""
    import struct
    payload = json.dumps({"version": 1, "items": items},
                         ensure_ascii=False).encode("utf-8")
    return payload + SELF_MAGIC + struct.pack("<I", len(payload))


def _self_cut_len(data):
    """返回「去掉旧 FDSELF 尾缀」后的字节长度。没有旧尾缀就返回原长。"""
    import struct
    if len(data) < len(SELF_MAGIC) + 4:
        return len(data)
    tail_head = data[-(len(SELF_MAGIC) + 4):]
    if tail_head[:len(SELF_MAGIC)] != SELF_MAGIC:
        return len(data)
    (n,) = struct.unpack("<I", tail_head[len(SELF_MAGIC):])
    if n < 0 or n > len(data):
        return len(data)
    cut = len(data) - (n + len(SELF_MAGIC) + 4)
    if cut < 0:
        return len(data)
    return cut


def _commit_self_if_pending(pid=None):
    """退出时调用：把内存里待提交的库写回 exe 尾缀（通过 helper 替换）。返回是否成功发起。

    pid 默认就是当前进程；只有端到端测试会显式传别的 PID（模拟「主程序进程」）。
    """
    global _pending_self_items
    items = _pending_self_items
    _pending_self_items = None
    if items is None:
        return False
    exe = _self_exe_path()
    if not exe or not os.path.isfile(exe):
        return False
    tmp = _self_tmp_path(exe)
    try:
        with open(exe, "rb") as fi, open(tmp, "wb") as fo:
            data = fi.read()
            fo.write(data[:_self_cut_len(data)])
            fo.write(_self_build_tail(items))
    except Exception:
        return False
    return _self_commit_pending(tmp, _journal_path(), pid=pid)


def _self_commit_pending(tmp, journal="", pid=None, restart=False):
    """拉起自更新助手（powershell 跑 selfcommit_helper.ps1）：等本进程退出后把 tmp
    替换回 exe、删掉 journal。返回是否成功发起。

    restart=True（3.5 软件更新用）：替换完成后助手再把新 exe 打开。
    为什么必须是独立进程：任何「正在运行的进程」的 image 文件都被 Windows 锁着，
    主 exe 自己改不了自己。参数：主进程 PID、tmp、exe、journal（可空）、restart(1/0)。
    3.2 起助手是随包的一个 ~1.6KB PowerShell 脚本（用系统自带的 powershell 执行），
    不再是单独的 7MB PyInstaller exe —— 那个是主 exe 体积的大头。
    """
    exe = _self_exe_path()
    if not exe or not tmp or not os.path.isfile(tmp):
        return False
    helper = _self_helper_path()
    if not helper:
        return False
    ps = _powershell_exe()
    if not ps:
        return False
    try:
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
        try:
            kw.update(no_window_kwargs())       # 隐藏窗口，不弹黑框
        except Exception:
            pass
        args = [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden", "-File", helper,
                str(int(pid) if pid else os.getpid()), tmp, exe, journal or "",
                "1" if restart else "0"]
        subprocess.Popen(args, **kw)
        return True
    except Exception:
        return False


def vault_load():
    """读取密码库。返回 list[dict(name, pwd, note, used, hits)]

    3.2 起读库优先级：journal（还没写回 exe 的最新改动）> exe 尾缀区 > 内置快照 >
    旧 passwords.dat > 空。全程只读，绝不生成 passwords.dat。
    """
    # 0) 3.2：上次改了库但没来得及写回 exe（崩溃/被杀/helper 失败），journal 比尾缀新
    j_items = _journal_read()
    if j_items is not None:
        return j_items
    # 1) 先看 exe 尾缀区（3.1 的持久化位置）
    self_items = _read_self_vault()
    if self_items is not None:
        return self_items
    # 2) 没有尾缀区：读内置快照
    builtin = builtin_vault_items()
    # 3) 兼容旧版：本机若还有一份 passwords.dat（旧版留下的），优先它 —— 但只读、不迁移
    p = vault_path()
    if os.path.isfile(p):
        try:
            raw = open(p, "rb").read()
            data, err = _vault_decode(raw)
            if not err:
                obj = json.loads(data.decode("utf-8"))
                items = obj.get("items", []) if isinstance(obj, dict) else []
                return _normalize_items(items)
        except Exception:
            pass
    return builtin


def vault_save(items):
    """保存密码库。返回 (成功, 提示文本)

    3.1 起：密码库**写回 exe 自己的尾部**（Appended Data），旁边不再生成 passwords.dat。
    运行中的 exe 不能原地改，所以只把最新库记进内存，程序退出时统一写回 exe
    （见 _commit_self_if_pending）。源码运行（非 frozen）时没有可写的 exe ——
    退回到老的 passwords.dat 明文写法，保证开发/测试时密码仍能落盘。
    """
    if _self_mark_pending(items):
        return True, ("密码库已存进软件本身（退出时写回 exe；已先记到本机恢复记录，"
                      "中途关掉/崩溃也不会丢）")
    # 源码运行 / 测试：退回明文 passwords.dat（这是开发环境，不影响打包后的行为）
    payload = json.dumps({"version": 1, "items": items},
                         ensure_ascii=False, indent=1).encode("utf-8")
    p = vault_path()
    if os.path.isfile(p) and not vault_readable(p):
        return False, ("%s 存在但本机解不开（别的电脑 / 别的 Windows 账户加密的），"
                       "为了不把它冲掉，这次没有保存" % os.path.basename(p))
    tmp = p + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(PLAIN2_MAGIC + payload)
        if os.path.exists(p):
            os.remove(p)
        os.rename(tmp, p)
    except Exception as e:
        return False, "保存失败：%s" % e
    return True, "密码库已保存（明文，不加密 —— 换电脑换个文件夹拷过去就能直接用）"


def vault_export(items, path):
    """导出成明文 JSON（给人看/迁移用），并提示风险"""
    obj = {"version": 1, "note": "明文导出文件，用完请删除", "items": items}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def vault_import(path):
    with open(path, "r", encoding="utf-8") as f:
        obj = json.load(f)
    items = obj.get("items", obj if isinstance(obj, list) else [])
    out = []
    for it in items:
        if isinstance(it, dict) and it.get("pwd"):
            out.append({"name": str(it.get("name") or ""), "pwd": str(it["pwd"]),
                        "note": str(it.get("note") or ""),
                        "used": int(it.get("used") or 0),
                        "hits": int(it.get("hits") or 0)})
    return out


# ---------------------------------------- 合并重复密码（v2.7）
#
# 密码库允许同一个密码存好几条（比如从 WinRAR 导入一次、手打一次、编辑时又改出
# 一条），用久了会有重复。试密码时每多一条就多试一次，列表也乱。
# 下面这组函数把「密码完全相同」的条目并成一条：
#   - 位置：保留最先出现的那条，顺序不乱；
#   - 名称：保留第一条；它没名字就借用后面第一个有名字的；
#   - 其它名字：写进备注「又名：A、B」，信息不丢；
#   - 备注：去重后用「 / 」连起来；
#   - 复制次数 used / 命中次数 hits：相加（次数是历史，不能丢）。
def _count_of(v):
    try:
        return int(v or 0)
    except Exception:
        return 0


def vault_dup_groups(items):
    """按密码分组，返回 [[pwd, 条数], …]，只含 >= 2 条的组（保持首次出现的顺序）"""
    order = []
    seen = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        pwd = str(it.get("pwd") or "")
        if not pwd:
            continue
        if pwd not in seen:
            seen[pwd] = 0
            order.append(pwd)
        seen[pwd] += 1
    return [[p, seen[p]] for p in order if seen[p] > 1]


def vault_merge_duplicates(items):
    """把密码完全相同的条目合并成一条（纯函数，不落盘、不改传进来的 list）。

    返回 (新列表, 被并掉的清单)。清单里每项是 (保留条目的名称, 被并条目的名称, 密码)，
    没有重复时返回 (原列表的浅拷贝, [])。
    """
    merged = []
    drops = []
    seen = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        pwd = str(it.get("pwd") or "")
        if not pwd:                    # 空密码条目：既不合并也不丢，原样留着
            merged.append(dict(it))
            continue
        keep = seen.get(pwd)
        if keep is None:
            keep = {"name": str(it.get("name") or ""), "pwd": pwd,
                    "note": str(it.get("note") or ""),
                    "used": _count_of(it.get("used")),
                    "hits": _count_of(it.get("hits")),
                    "_names": [], "_notes": []}
            if keep["name"]:
                keep["_names"].append(keep["name"])
            if keep["note"]:
                keep["_notes"].append(keep["note"])
            seen[pwd] = keep
            merged.append(keep)
            continue
        nm = str(it.get("name") or "")
        if nm and nm not in keep["_names"]:
            keep["_names"].append(nm)
        nt = str(it.get("note") or "")
        if nt and nt not in keep["_notes"]:
            keep["_notes"].append(nt)
        keep["used"] += _count_of(it.get("used"))
        keep["hits"] += _count_of(it.get("hits"))
        drops.append((keep["name"], nm, pwd))

    if not drops:
        return list(items or []), []

    for keep in merged:
        names = keep.pop("_names", [])
        notes = keep.pop("_notes", [])
        if not keep["name"] and names:
            keep["name"] = names[0]
        alias = [n for n in names if n and n != keep["name"]]
        parts = list(notes)
        if alias:
            parts.append("又名：" + "、".join(alias))
        keep["note"] = " / ".join(parts)
    # drops 里的「保留条目名称」要在名字补齐之后再取一次，前面存的是旧值
    fixed = []
    for name, drop_name, pwd in drops:
        keep = seen[pwd]
        fixed.append((keep["name"], drop_name, pwd))
    return merged, fixed


# ---------------------------------------- 密码排序（试对一次就往前挪）
#
# 试密码是按密码库的顺序一个一个试的，所以**排在前面的先被试到**。
# 一个密码被真实压缩包验证过（说明它是"活得最久"的那个），就该往前提，
# 下次少试几个。三档策略，存在 settings.json 的 vault_promote 里：
#   off  只记命中次数，不动顺序
#   one  上移一位（默认）
#   top  直接置顶
PROMOTE_MODES = ("off", "one", "top")
PROMOTE_NAMES = {"off": "不动顺序（只记命中次数）", "one": "上移一位", "top": "直接置顶"}


def promote_in_vault(items, pwd, mode="one"):
    """试对了一个密码：在库里把它往前挪，并给它的命中次数 +1。

    mode: "one" 上移一位 / "top" 直接置顶 / "off" 只记次数不挪。
    返回 (实际动作, 原名次, 新名次)，名次从 1 开始数；库里没这条返回 ("", 0, 0)。
    只动传进来的 list，不碰文件 —— 调用方自己决定什么时候落盘。
    """
    idx = -1
    for i, it in enumerate(items or []):
        if isinstance(it, dict) and it.get("pwd") == pwd:
            idx = i
            break
    if idx < 0:
        return "", 0, 0

    it = items[idx]
    try:
        it["hits"] = int(it.get("hits") or 0) + 1
    except Exception:
        it["hits"] = 1

    mode = mode if mode in PROMOTE_MODES else "one"
    new = idx
    if mode == "one" and idx > 0:
        new = idx - 1
    elif mode == "top" and idx > 0:
        new = 0
    if new != idx:
        items.pop(idx)
        items.insert(new, it)
    return (mode if new != idx else ""), idx + 1, new + 1


# ---------------------------------------------------------------- 剪贴板

def set_clipboard_text(text):
    """用 Win32 API 直接写剪贴板：数据真正落到系统剪贴板，
    即使本程序被关掉，密码依然可以粘贴"""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            u.OpenClipboard.argtypes = [wintypes.HWND]
            u.SetClipboardData.restype = wintypes.HANDLE
            u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            k.GlobalAlloc.restype = wintypes.HGLOBAL
            k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            k.GlobalLock.argtypes = [wintypes.HGLOBAL]
            k.GlobalLock.restype = ctypes.c_void_p
            k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            data = text.encode("utf-16-le") + b"\x00\x00"
            if not u.OpenClipboard(None):
                return False
            try:
                u.EmptyClipboard()
                h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return False
                ptr = k.GlobalLock(h)
                ctypes.memmove(ptr, data, len(data))
                k.GlobalUnlock(h)
                if not u.SetClipboardData(CF_UNICODETEXT, h):
                    k.GlobalFree(h)
                    return False
            finally:
                u.CloseClipboard()
            return True
        except Exception:
            pass
    return False


def clear_clipboard():
    """清空剪贴板（自动定时清理密码用）"""
    if os.name == "nt":
        try:
            import ctypes
            u = ctypes.windll.user32
            if u.OpenClipboard(None):
                try:
                    u.EmptyClipboard()
                finally:
                    u.CloseClipboard()
                return True
        except Exception:
            pass
    return False


def get_clipboard_text(tries=6, delay=0.05):
    """读剪贴板文本。剪贴板常被别的进程短暂占用，读取容易失败，所以重试几次。"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    CF_UNICODETEXT = 13
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    u.OpenClipboard.argtypes = [wintypes.HWND]
    u.OpenClipboard.restype = wintypes.BOOL
    u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    u.IsClipboardFormatAvailable.restype = wintypes.BOOL
    u.GetClipboardData.argtypes = [wintypes.UINT]
    u.GetClipboardData.restype = wintypes.HANDLE     # 64 位下必须，否则句柄被截断
    k.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

    for attempt in range(max(1, tries)):
        try:
            if u.OpenClipboard(None):
                try:
                    if u.IsClipboardFormatAvailable(CF_UNICODETEXT):
                        h = u.GetClipboardData(CF_UNICODETEXT)
                        if h:
                            ptr = k.GlobalLock(h)
                            if ptr:
                                try:
                                    return ctypes.wstring_at(ptr)
                                finally:
                                    k.GlobalUnlock(h)
                finally:
                    u.CloseClipboard()
        except Exception:
            pass
        if attempt < tries - 1:
            time.sleep(delay)
    return None


# ---------------------------------------------------------------- 投递到压缩软件

# 只往这些程序的密码框里送密码，避免误填到别的窗口
ARCHIVER_PROCS = {"winrar.exe", "7zfm.exe", "7zg.exe", "7za.exe", "7z.exe",
                  "bandizip.exe", "winzip32.exe", "peazip.exe", "haozip.exe",
                  "360zip.exe", "360sezip.exe", "unrar.exe"}
PWD_TITLE_KEYS = ("密码", "password", "パスワード", "пароль", "passwort",
                  "contraseña", "mot de passe", "senha", "passord")

ES_PASSWORD = 0x0020
BS_DEFPUSHBUTTON = 0x00000001
BM_CLICK = 0x00F5
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D


def _win_proc_name(hwnd):
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return ""
            return os.path.basename(buf.value).lower()
        finally:
            k.CloseHandle(h)
    except Exception:
        return ""


def _win_text(hwnd):
    try:
        import ctypes
        u = ctypes.windll.user32
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 2)
        u.GetWindowTextW(hwnd, buf, n + 2)
        return buf.value
    except Exception:
        return ""


def _win_class(hwnd):
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def _child_windows(parent):
    """列出所有后代窗口 (hwnd, class, style, text)"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, lparam):
        style = u.GetWindowLongPtrW(hwnd, -16) if hasattr(u, "GetWindowLongPtrW") \
            else u.GetWindowLongW(hwnd, -16)
        out.append((hwnd, _win_class(hwnd), int(style), _win_text(hwnd),
                    bool(u.IsWindowVisible(hwnd))))
        return True

    u.EnumChildWindows(parent, _cb, 0)
    return out


def _top_windows():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, lparam):
        if u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0:
            out.append(hwnd)
        return True

    u.EnumWindows(_cb, 0)
    return out


ES_PASSWORD = 0x0020
BM_CLICK = 0x00F5
BM_GETCHECK = 0x00F0

_sm_proto = None
_pm_proto = None


def _send_msg():
    """带正确原型的 SendMessageW。

    不声明 argtypes 时 ctypes 会把 lParam 当 c_int 处理，x64 上传进去的
    指针会被截断成 32 位（有时"碰巧能用"是因为缓冲区恰好落在低 4GB）。
    """
    global _sm_proto
    if _sm_proto is None:
        import ctypes
        from ctypes import wintypes
        f = ctypes.windll.user32.SendMessageW
        f.argtypes = [wintypes.HWND, ctypes.c_uint,
                      wintypes.WPARAM, ctypes.c_void_p]
        f.restype = ctypes.c_ssize_t
        _sm_proto = f
    return _sm_proto


def _post_msg():
    """PostMessageW 的同款原型（点按钮必须用它，SendMessage 遇模态窗会死锁）"""
    global _pm_proto
    if _pm_proto is None:
        import ctypes
        from ctypes import wintypes
        f = ctypes.windll.user32.PostMessageW
        f.argtypes = [wintypes.HWND, ctypes.c_uint,
                      wintypes.WPARAM, ctypes.c_void_p]
        f.restype = wintypes.BOOL
        _pm_proto = f
    return _pm_proto


def _edit_text(hwnd):
    """读输入框内容。注意：跨进程时 GetWindowText 对密码框永远返回空，
    必须走 WM_GETTEXT 才行 —— **但** WinRAR 那种带 ES_PASSWORD 的输入框
    连 WM_GETTEXT 都不给（返回 0、缓冲区空），这是它自己的保护。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = _send_msg()(hwnd, WM_GETTEXT, 1024,
                        ctypes.cast(buf, ctypes.c_void_p))
        if not n:
            return ""
        return buf.value
    except Exception:
        return ""


def _edit_style(hwnd):
    try:
        import ctypes
        u = ctypes.windll.user32
        fn = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        fn.restype = ctypes.c_ssize_t
        return int(fn(hwnd, -16))       # GWL_STYLE
    except Exception:
        return 0


def _edit_is_password(hwnd):
    return bool(_edit_style(hwnd) & ES_PASSWORD)


def _reveal_button(edit_hwnd):
    """找密码框里那个「显示密码(&S)」开关。返回 (对话框句柄, 按钮句柄)。

    WinRAR 的密码 Edit 是套在 ComboBox 里的，所以要从输入框往上爬两层
    才能摸到真正的对话框。
    """
    try:
        import ctypes
        u = ctypes.windll.user32
    except Exception:
        return 0, 0
    p = edit_hwnd
    for _ in range(3):
        p = u.GetParent(p)
        if not p:
            break
        for k in _child_windows(p):
            if k[1] != "Button" or not k[4]:
                continue
            t = (k[3] or "").lower()
            if "显示密码" in t or "show password" in t or "显示(&s)" in t:
                return p, k[0]
        if _win_class(p) == "#32770":
            break
    return 0, 0


def _dialog_edits(dlg):
    """对话框里所有看得见的 Edit"""
    out = []
    for k in _child_windows(dlg):
        if k[1] == "Edit" and k[4]:
            out.append(k[0])
        elif k[1] == "ComboBox" and k[4]:
            for kk in _child_windows(k[0]):
                if kk[1] == "Edit" and kk[4]:
                    out.append(kk[0])
    return out


def _reveal_read_back(edit_hwnd, text):
    """点一下「显示密码」把内容变成明文回读，读完再点回去。

    只用于**确认写入成功**，不改变用户最终看到的界面状态。
    """
    import ctypes
    u = ctypes.windll.user32
    dlg, btn = _reveal_button(edit_hwnd)
    if not btn:
        return False
    try:
        if _send_msg()(btn, BM_GETCHECK, 0, None):
            return False        # 本来就是明文的，那前面就该读到了
        _post_msg()(btn, BM_CLICK, 0, None)
        time.sleep(0.15)
        got = [_edit_text(h) for h in _dialog_edits(dlg)] if dlg else [_edit_text(edit_hwnd)]
    finally:
        try:
            _post_msg()(btn, BM_CLICK, 0, None)     # 点回去，恢复原样
            time.sleep(0.05)
        except Exception:
            pass
    return text in got


def _set_edit_text(hwnd, text, verify=True, reveal=False):
    """把 text 写进输入框。成功返回 True。

    判定不能只看 WM_GETTEXT：ES_PASSWORD 输入框跨进程读回来**永远是空**
    （WinRAR 自己的保护），但 WM_SETTEXT 其实已经把字写进去了。
    所以顺序是：
      1) WM_SETTEXT 返回 0 → 直接算失败
      2) 回读能对上 → 成功
      3) 控件是 ES_PASSWORD → 读不回来是常态，信返回值；
         想真验一次就传 reveal=True，会点开「显示密码」看一眼明文（屏幕闪一下）
      4) 普通输入框读不回来 → 真失败了
    """
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(text)
        ok = _send_msg()(hwnd, WM_SETTEXT, 0,
                         ctypes.cast(buf, ctypes.c_void_p))
        if not ok:
            return False
        time.sleep(0.06)
        if not verify:
            return True
        if _edit_text(hwnd) == text:
            return True
        if _edit_is_password(hwnd):
            if reveal:
                return _reveal_read_back(hwnd, text)
            return True         # 密码框读不回来是常态，信 WM_SETTEXT
        return False
    except Exception:
        return False


def find_password_dialog():
    """找压缩软件的密码输入框。
    返回 dict(hwnd, edit, btn, desc, edits, buttons)；找不到时 hwnd 为 None"""
    cands = []
    for hwnd in _top_windows():
        proc = _win_proc_name(hwnd)
        if proc not in ARCHIVER_PROCS:
            continue
        title = _win_text(hwnd)
        cls = _win_class(hwnd)
        kids = _child_windows(hwnd)
        # WinRAR 之类会藏一个不可见的密码框，必须优先挑"看得见"的输入框
        vis_edits = [k for k in kids if k[1] == "Edit" and k[4]]
        pwd_edits = [k for k in vis_edits if k[2] & ES_PASSWORD]
        title_hit = any(k in title.lower() for k in PWD_TITLE_KEYS)
        if not (title_hit or pwd_edits):
            continue
        edits = pwd_edits or vis_edits
        if not edits:
            continue
        buttons = [k for k in kids if k[1] == "Button" and k[4]]
        default_btn = None
        for b in buttons:
            if b[2] & 0xF == BS_DEFPUSHBUTTON:
                default_btn = b
                break
        # 找不到样式上的默认按钮，就按文字认"确定 / OK"
        if default_btn is None:
            for b in buttons:
                t = b[3].replace("&", "").strip().lower()
                if t in ("确定", "ok", "打开", "解压", "extract", "unlock"):
                    default_btn = b
                    break
        score = (2 if pwd_edits else 0) + (1 if title_hit else 0)
        cands.append((score, hwnd, edits, default_btn, buttons, proc, title, cls))

    if not cands:
        return {"hwnd": None, "edit": None, "btn": None, "desc": "",
                "edits": [], "buttons": []}
    cands.sort(key=lambda c: -c[0])
    _, hwnd, edits, btn, buttons, proc, title, cls = cands[0]
    return {"hwnd": hwnd, "edit": edits[0][0], "btn": btn[0] if btn else None,
            "edits": [e[0] for e in edits], "buttons": buttons,
            "desc": "%s 的窗口「%s」（%s）" % (proc, title, cls)}


def _key_tap(vk):
    import ctypes
    u = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    u.keybd_event(vk, 0, 0, 0)
    u.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def deliver_password_to_archiver(pwd):
    """把密码填进压缩软件的密码框并按下确定。返回 (成功, 说明)"""
    import ctypes
    u = ctypes.windll.user32

    d = find_password_dialog()
    hwnd, edit, btn, desc = d["hwnd"], d["edit"], d["btn"], d["desc"]
    if not hwnd:
        return False, "没有找到压缩软件的密码输入窗口。请先在 WinRAR / 7-Zip 里打开加密文件，" \
                      "让密码框弹出来再点这个按钮（现在密码已经复制好了，也可以直接 Ctrl+V）"

    # 先把密码放进剪贴板：万一写窗口失败，用户至少还能手动粘贴
    set_clipboard_text(pwd)
    try:
        u.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.15)

    # 逐个尝试可见的输入框，直到有一个写进去
    used = None
    targets = [edit] + [e for e in d["edits"] if e != edit]
    for h in targets:
        if h and _set_edit_text(h, pwd):
            used = h
            break
    if used is None:
        # 退路：聚焦后模拟 Ctrl+V
        try:
            u.SetFocus(edit)
        except Exception:
            pass
        for vk, up in ((0x11, False), (0x41, False), (0x41, True), (0x11, True),
                       (0x11, False), (0x56, False), (0x56, True), (0x11, True)):
            u.keybd_event(vk, 0, 0x0002 if up else 0, 0)
        time.sleep(0.15)
        if _edit_text(edit) == pwd:
            used = edit

    if used is None:
        return False, "找到了 %s，但密码没能写进去。密码已复制到剪贴板，请手动 Ctrl+V" % desc

    # 提交：优先模拟点击"确定"，不行再按回车（走消息循环，等同用户敲 Enter）
    if btn:
        try:
            # 用 PostMessageW：点击「确定」后 WinRAR 可能弹「密码错误」等模态框，
            # 同步 SendMessageW 会卡在模态消息循环上导致死锁。
            u.PostMessageW(btn, BM_CLICK, 0, 0)
            time.sleep(0.3)
            if not u.IsWindow(hwnd):
                return True, "密码已填入 %s 并点了确定" % desc
        except Exception:
            pass
    try:
        u.SetFocus(used)
    except Exception:
        pass
    _key_tap(0x0D)          # VK_RETURN
    return True, "密码已填入 %s 并按下确定" % desc


def copy_and_deliver(pwd):
    """复制到剪贴板 + 尝试投递到压缩软件密码框。返回 (是否投递成功, 说明)"""
    copied = set_clipboard_text(pwd)
    ok, msg = deliver_password_to_archiver(pwd)
    if not copied and not ok:
        return False, "复制失败，也没找到密码窗口"
    return ok, msg


# ---------------------------------------------------------------- WinRAR 联动
#
# WinRAR 自带「自动检测密码」只认它自己的密码簿 + 一些常见词，遇到库里没有的就空转；
# 而且它不会去问 7-Zip 要结论。这里的思路是把本程序的能力接到 WinRAR 前面：
#   1) 认出 WinRAR 现在开着哪个包（窗口标题 → ArcHistory 注册表反查完整路径）
#   2) 用 7z t 把密码库里的密码挨个试一遍（几毫秒一个，比 WinRAR 的猜测快得多）
#   3) 试出来就填回 WinRAR 已经弹出的密码框，WinRAR 自己接着解压
#
# 全程只读 WinRAR：不写注册表、不改设置，唯一动的是那个密码输入框。

# WinRAR 认得的压缩包后缀（用来从标题里切出文件名）
ARC_SUFFIXES = (".rar", ".zip", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso",
                ".cab", ".arj", ".lzh", ".z", ".tgz", ".001")

WINRAR_TITLE_TAIL = (" - winrar", " - winrar (", " - winrar [")

ARCTYPE_WINRAR_CLASS = "WinRarWindow"


def _strip_winrar_title(title):
    """'D:\\a\\b.rar - WinRAR' -> 'D:\\a\\b.rar'；认不出压缩包就返回空串"""
    t = (title or "").strip()
    if not t:
        return ""
    low = t.lower()
    # 砍掉「 - WinRAR」「 - WinRAR (加密)」「 - WinRAR [只读]」这类尾巴
    idx = low.find(" - winrar")
    if idx > 0:
        t = t[:idx].strip()
    t = t.strip().strip('"').strip()
    if t.lower().endswith(ARC_SUFFIXES):
        return t
    return ""


def winrar_arc_history(limit=300):
    """WinRAR 的最近打开列表（HKCU\\Software\\WinRAR\\ArcHistory），新 → 旧。

    值名是 "0","1","2"…，数字越小越新；内容是压缩包完整路径。
    读不到就返回空列表（WinRAR 没装 / 从没打开过文件）。
    """
    try:
        import winreg
    except Exception:
        return []
    rows = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\WinRAR\ArcHistory", 0,
                               winreg.KEY_READ | view)
        except OSError:
            continue
        try:
            n = winreg.QueryInfoKey(k)[1]
            for i in range(n):
                try:
                    name, val, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                if not isinstance(val, str) or not val.strip():
                    continue
                try:
                    order = int(name)
                except (TypeError, ValueError):
                    order = 10 ** 6 + i
                rows.append((order, val.strip()))
        finally:
            try:
                winreg.CloseKey(k)
            except Exception:
                pass
        if rows:
            break
    rows.sort(key=lambda r: r[0])
    out, seen = [], set()
    for _, p in rows:
        key = p.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
        if len(out) >= limit:
            break
    return out


def _pick_archive_from_history(want):
    """在 WinRAR 最近列表里按文件名找现存的那个包。
    want 可以是完整路径或纯文件名；返回 (最可能的路径, 其它备选)。
    **给了 want 却没找到时宁可返回空**，也不要拿列表第一条顶替 —— 那会把
    密码试到别的包上，比"认不出来"更糟。"""
    hist = [p for p in winrar_arc_history() if os.path.isfile(p)]
    if not hist:
        return "", []
    want = (want or "").strip().strip('"')
    if not want:
        return hist[0], hist[1:6]
    if os.path.isfile(want):
        rest = [p for p in hist if os.path.normcase(p) != os.path.normcase(want)]
        return want, rest[:5]
    base = os.path.basename(want).lower()
    stem = os.path.splitext(base)[0]
    same = [p for p in hist if os.path.basename(p).lower() == base]
    if not same:
        same = [p for p in hist if os.path.splitext(os.path.basename(p))[0].lower() == stem]
    if same:
        return same[0], same[1:6]
    return "", []


_SEARCH_MEMO = {}


def _search_file_by_name(name, extra_dirs=None, depth=5, budget=3.0):
    """按文件名在几个常放压缩包的目录里找（限深度、限时间，找不到就返回空）。

    只为了让 -hp（连文件名一起加密）的包也能自动定位：这种包 WinRAR 打不开，
    也就不会记进「最近打开」，除了按名字找没别的办法。

    **深度 5 起**：用户常把包塞在 `Videos\\5\\[组名] 游戏名\\游戏名\\游戏名.7z` 这种位置，
    深度 3 根本够不着（v2.3 就是这里漏的）。实测本机最深那条 0.26 秒就命中。
    **只缓存找到的结果**：没找到还缓存的话，用户把文件挪到位后这辈子都搜不到了。
    """
    name = os.path.basename((name or "").strip().strip('"'))
    if not name:
        return ""
    memo_key = (name.lower(), tuple(extra_dirs or ()))
    if _SEARCH_MEMO.get(memo_key):
        return _SEARCH_MEMO[memo_key]
    home = os.path.expanduser("~")
    roots = [d for d in (extra_dirs or []) if d and os.path.isdir(d)]
    for sub in ("Desktop", "Downloads", "Documents", "Videos", "Music", "Pictures"):
        d = os.path.join(home, sub)
        if os.path.isdir(d):
            roots.append(d)
    target = name.lower()
    end = time.time() + budget
    found = ""
    for root in roots:
        base_depth = root.rstrip("\\/").count(os.sep)
        try:
            for cur, dirs, files in os.walk(root):
                if time.time() > end:
                    return ""
                if cur.count(os.sep) - base_depth >= depth:
                    dirs[:] = []
                for fn in files:
                    if fn.lower() == target:
                        found = os.path.join(cur, fn)
                        break
                if found:
                    break
        except OSError:
            continue
        if found:
            break
    if found:
        _SEARCH_MEMO[memo_key] = found
    return found


def _pwd_dialog_hint_text(hwnd):
    """把密码框里所有 Static 文字拼起来 —— WinRAR 会在里面写
    「为加密的文件 xxx.rar 输入密码」，这是文件名最可靠的来源之一"""
    parts = []
    for k in _child_windows(hwnd):
        if k[1] == "Static" and k[3]:
            parts.append(k[3])
    return " ".join(parts).strip()


def _archive_name_in_text(text):
    """从一段话里捞出形如 xxx.rar 的文件名"""
    import re
    if not text:
        return ""
    m = re.findall(r'[^\s"“”\'<>|*?]+\.(?:rar|zip|7z|tar|gz|bz2|xz|iso|cab|arj|lzh)',
                   text, re.I)
    return m[0] if m else ""


def archive_matches_hint(path, hint):
    """这个包路径跟密码框提示里的文件名对不对得上？

    hint 里没有文件名时一律算对（没证据就别否决）。有名字时必须同名 ——
    输入框里可能是上一轮自动填进去的残留路径，拿它去 7-Zip 里试等于试错对象，
    比"认不出来"更糟：会白跑一轮，还让人以为密码库里的密码全不对。
    """
    if not path:
        return False
    want = _archive_name_in_text(hint or "")
    if not want:
        return True
    a = os.path.basename(path).lower()
    b = want.lower()
    if a == b:
        return True
    # 只剩主名相同也算（xxx.7z / xxx.7z.001 这类）
    return os.path.splitext(a)[0] == os.path.splitext(b)[0]


def _winrar_pwd_dialog():
    """找 winrar.exe 弹出的密码输入框。
    返回 dict(hwnd, edit, btn, desc, hint)；没有就 hwnd=None。
    跟 find_password_dialog() 的区别：只认 winrar.exe，而且把窗口里的提示文字也带出来。"""
    u = ctypes.windll.user32
    best = None
    for hwnd in _top_windows():
        if _win_proc_name(hwnd) != "winrar.exe":
            continue
        kids = _child_windows(hwnd)
        pwd_edits = [k for k in kids if k[1] == "Edit" and k[4] and (k[2] & ES_PASSWORD)]
        vis_edits = [k for k in kids if k[1] == "Edit" and k[4]]
        edits = pwd_edits or vis_edits
        if not edits:
            continue
        title = _win_text(hwnd)
        hint = _pwd_dialog_hint_text(hwnd)
        title_hit = any(k in title.lower() for k in PWD_TITLE_KEYS)
        if not (pwd_edits or title_hit):
            continue
        buttons = [k for k in kids if k[1] == "Button" and k[4]]
        default_btn = None
        for b in buttons:
            if b[2] & 0xF == BS_DEFPUSHBUTTON:
                default_btn = b
                break
        if default_btn is None:
            for b in buttons:
                t = b[3].replace("&", "").strip().lower()
                if t in ("确定", "ok", "打开", "解压", "extract", "unlock", "重试", "retry"):
                    default_btn = b
                    break
        score = (2 if pwd_edits else 0) + (1 if title_hit else 0) + (1 if hint else 0)
        if best is None or score > best[0]:
            best = (score,
                    {"hwnd": hwnd, "edit": edits[0][0],
                     "btn": default_btn[0] if default_btn else None,
                     "edits": [e[0] for e in edits],
                     "desc": "WinRAR 的窗口「%s」" % (title or "输入密码"),
                     "hint": hint})
    return best[1] if best else {"hwnd": None, "edit": None, "btn": None,
                                 "edits": [], "desc": "", "hint": ""}


def find_winrar_state(deep=True):
    """看一眼 WinRAR 现在的状态，并尽力猜出它正开着哪个压缩包。

    deep=False 时跳过「按文件名搜硬盘」那一步（那步最多 3 秒）。
    后台盯梢每 900 ms 调一次，必须传 False，否则界面会被拖住。

    返回 dict：
      running       WinRAR 有没有在跑
      main_title    主窗口标题
      pwd_hwnd      密码输入框（没有就是 None）
      pwd_hint      密码框里的提示文字
      want_name     WinRAR 想打开的文件名（可能只有名字没有路径）
      archive       最可能的压缩包完整路径（猜不到就是空串）
      source        archive 是从哪儿推断出来的：标题 / 密码框提示 / 最近打开
      candidates    其它备选路径
    """
    st = {"running": False, "main_title": "", "main_hwnd": None,
          "pwd_hwnd": None, "pwd_hint": "", "pwd_desc": "", "want_name": "",
          "archive": "", "source": "", "candidates": []}
    main = None
    for h in _top_windows():
        if _win_proc_name(h) != "winrar.exe":
            continue
        st["running"] = True
        cls = _win_class(h)
        if cls == ARCTYPE_WINRAR_CLASS and main is None:
            main = h
            st["main_hwnd"] = h
            st["main_title"] = _win_text(h)

    d = _winrar_pwd_dialog()
    if d.get("hwnd"):
        st["pwd_hwnd"] = d["hwnd"]
        st["pwd_hint"] = d.get("hint") or ""      # 兜底：别的探测器可能只给 hwnd
        st["pwd_desc"] = d.get("desc") or ""

    name, src = "", ""
    n = _strip_winrar_title(st["main_title"])
    if n:
        name, src = n, "标题"
    if not name and st["pwd_hint"]:
        n = _archive_name_in_text(st["pwd_hint"])
        if n:
            name, src = n, "密码框提示"
    st["want_name"] = name

    arch, rest = "", []
    if name:
        arch, rest = _pick_archive_from_history(name)
    elif st["pwd_hwnd"]:
        # 没拿到文件名，但 WinRAR 确实在要密码 —— 才拿「最近打开的第一条」顶上。
        # 没有密码框的时候不要乱猜，否则会把一个八竿子打不着的老包填进界面。
        arch, rest = _pick_archive_from_history("")
        src = "最近打开（猜的）"
    if not arch and name and deep:
        # 最近列表里没有（比如 -hp 的包根本没打开成功）→ 按名字在常见目录里找一遍
        extra = [st["main_title"]] if os.path.isdir(st["main_title"] or "") else []
        arch = _search_file_by_name(name, extra_dirs=extra)
        if arch:
            src = "按名字搜到"
            hist = [p for p in winrar_arc_history() if os.path.isfile(p)]
            rest = [p for p in hist if os.path.normcase(p) != os.path.normcase(arch)][:5]
    if arch:
        st["archive"] = arch
        st["candidates"] = rest
        st["source"] = src or "最近打开"
    return st


def deliver_password_to_winrar(pwd):
    """把密码填进 WinRAR 当前的密码框并按下确定。返回 (成功, 说明)

    **顺序很重要：先投递，投不进去才把密码放剪贴板。**
    实测 WinRAR 会盯着剪贴板 —— 密码一进剪贴板，它就自己填上并提交了，
    我们随后再去写输入框就会扑空（框已经没了，误报「没有密码框」）。
    """
    import ctypes
    u = ctypes.windll.user32
    d = _wait_pwd_dialog(0.8)          # 框可能在重建，给一点时间
    if not d.get("hwnd"):
        set_clipboard_text(pwd)        # 兜底：用户还能手动 Ctrl+V
        return False, "WinRAR 现在没有弹出密码框（密码已复制到剪贴板，可以直接 Ctrl+V）"

    try:
        u.SetForegroundWindow(d["hwnd"])
    except Exception:
        pass
    # 3.4：不再无条件 sleep(0.12)。后面的写入走 WM_SETTEXT / PostMessage(BM_CLICK)，
    # 都不依赖焦点；盲试每条密码省下这 0.12 秒。
    used = None
    targets = [h for h in [d.get("edit")] + list(d.get("edits") or []) if h]
    for h in targets:
        if _set_edit_text(h, pwd):
            used = h
            break
    if used is None:
        # 重新枚举一次再试：WinRAR 的密码框刚激活时可能还拿不到 Edit 句柄
        time.sleep(0.05)
        d2 = _wait_pwd_dialog(0.35)
        for h in [h for h in [d2.get("edit")] + list(d2.get("edits") or []) if h]:
            if _set_edit_text(h, pwd):
                used = h
                d = d2
                break
    if used is None:
        # 框在这期间没了？WinRAR 会盯着剪贴板，密码一进去它通常自己就用了。
        # 先把密码放剪贴板，再确认它到底有没有走下去。
        set_clipboard_text(pwd)
        for _ in range(10):                 # 最多等 1 秒
            if _winrar_opened_something():
                return True, "密码已经进了 WinRAR（它自己打开包了）"
            time.sleep(0.1)
        return False, "密码没能写进 WinRAR 的输入框（密码已在剪贴板，请手动 Ctrl+V）"

    if d.get("btn"):
        try:
            # PostMessageW：点确定后 WinRAR 会弹「正在解压 / 密码错误」模态框，
            # 同步 SendMessageW 会卡在对方的模态消息循环里
            u.PostMessageW(d["btn"], BM_CLICK, 0, 0)
            # 3.4：原来是死等 0.25 秒。改成每 10ms 看框关没关，通常 30~60ms 就返回；
            # 300ms 还没关再退回「聚焦 + 回车」的旧路径。
            _end = time.time() + 0.30
            while time.time() < _end:
                if not u.IsWindow(d["hwnd"]):
                    return True, "密码已填进 WinRAR 并点了确定"
                time.sleep(0.01)
        except Exception:
            pass
    try:
        u.SetFocus(used)
    except Exception:
        pass
    _key_tap(0x0D)
    return True, "密码已填进 WinRAR 并按下回车"


# 密码错误提示框里会出现的字样（**故意不收 CRC / 校验和**：
# 那是"密码对但数据坏了"，算密码错误的话会把正确答案丢掉）
WINRAR_ERR_KEYS = ("密码错误", "密码不正确", "密码有误", "密码无效", "无效的密码",
                   "wrong password", "incorrect password", "bad password",
                   "password was incorrect", "invalid password")
WINRAR_OK_BTN = ("确定", "ok", "是", "yes", "关闭", "close")


def _winrar_msgbox():
    """找 WinRAR 弹的普通提示框（密码错误之类）。

    跟密码框怎么区分：密码框里有**看得见的 Edit**，#32770 的提示框只有 Static + Button。
    返回 dict(hwnd, text, buttons) 或 None。
    """
    for h in _top_windows():
        if _win_proc_name(h) != "winrar.exe" or _win_class(h) != "#32770":
            continue
        kids = _child_windows(h)
        if any(k[1] == "Edit" and k[4] for k in kids):
            continue                      # 有输入框 → 这是密码框，不是提示框
        texts = [k[3] for k in kids if k[1] == "Static" and k[3]]
        buttons = [k for k in kids if k[1] == "Button" and k[4]]
        if not buttons:
            continue
        body = " ".join([_win_text(h)] + texts).strip().lower()
        return {"hwnd": h, "text": body, "buttons": buttons}
    return None


def _close_msgbox(d):
    """点掉提示框的「确定」（PostMessageW：模态框用 SendMessageW 会死锁）"""
    u = ctypes.windll.user32
    btn = None
    for b in d.get("buttons") or []:
        t = b[3].replace("&", "").strip().lower()
        if t in WINRAR_OK_BTN:
            btn = b
            break
    if btn is None and d.get("buttons"):
        btn = d["buttons"][0]
    if btn:
        try:
            u.PostMessageW(btn[0], BM_CLICK, 0, 0)
            time.sleep(0.05)      # 3.4：0.12 → 0.05，后续轮询会等新密码框/裁决
        except Exception:
            pass


def _is_password_error(box):
    if not box:
        return False
    return any(k in box["text"] for k in WINRAR_ERR_KEYS)


def _wait_password_verdict(old_hwnd, timeout=4.0, cancel=None):
    """等 WinRAR 对刚才那个密码的反应。返回 "ok" / "bad" / "unknown"。

    WinRAR 的行为：密码错 → 关掉密码框 → 弹「密码错误」→ 你点掉它 → 又弹一个新密码框。
    密码对 → 关掉密码框，然后去开包 / 解压。

    3.4 提速：轮询间隔 0.1→0.03 秒；框关了以后不再无脑 sleep(0.45)，而是每 30ms
    看错误框/新密码框有没有冒头 —— 错了立刻点掉判 bad，对了才等满 0.45 秒的安静期。
    """
    end = time.time() + timeout
    gone = False
    while time.time() < end:
        if cancel and cancel[0]:
            return "bad"
        d = _winrar_pwd_dialog()
        if d["hwnd"] and d["hwnd"] != old_hwnd:
            return "bad"                    # 又弹出一个新密码框 = 上一个不对
        box = _winrar_msgbox()
        if box:
            bad = _is_password_error(box)
            _close_msgbox(box)
            if bad:
                return "bad"
            return "unknown"                # 别的提示框（CRC 之类）关掉就算过
        if not d["hwnd"]:
            gone = True
            break
        time.sleep(0.03)
    if not gone:
        return "unknown"
    quiet_end = time.time() + 0.45          # 给"密码错误"框留出冒头的时间
    while time.time() < quiet_end:
        if cancel and cancel[0]:
            return "bad"
        d = _winrar_pwd_dialog()
        if d["hwnd"] and d["hwnd"] != old_hwnd:
            return "bad"
        box = _winrar_msgbox()
        if box:
            bad = _is_password_error(box)
            _close_msgbox(box)
            # 不是「密码错误」的提示框（比如 .7z 的「诊断信息」）不能当成密码对了，
            # 返回 unknown 让 blind_try 下一步按「框关了又不再弹」止损，绝不谎报 ok。
            return "bad" if bad else "unknown"
        time.sleep(0.03)
    return "ok"


def _winrar_opened_something():
    """WinRAR 主窗口标题里出现了压缩包名 → 它确实把包打开了。

    用来兜住「密码框突然没了、也不再弹新的」这种情况：不查一下的话，
    只能靠猜 —— 猜错会把错误密码当成功写进密码库。
    """
    for h in _top_windows():
        if _win_proc_name(h) != "winrar.exe":
            continue
        if _win_class(h) != ARCTYPE_WINRAR_CLASS:
            continue
        if _strip_winrar_title(_win_text(h)):
            return True
    return False


def _wait_pwd_dialog(timeout=1.5):
    """等密码框（关掉错误框之后 WinRAR 会重新弹一个，之间有几百毫秒空档）"""
    end = time.time() + timeout
    while time.time() < end:
        d = _winrar_pwd_dialog()
        if d["hwnd"]:
            return d
        time.sleep(0.03)
    return {"hwnd": None}


def winrar_blind_try(passwords, log=None, cancel=None, per_try=4.0):
    """**不认包，直接把密码一条条塞给 WinRAR，让它自己判断对错。**

    为什么要有这条路径：认包（标题 / 最近打开 / 按名字搜盘）都有可能失败 ——
    包放在深目录、是 -hp 加密的、WinRAR 还没成功打开过所以没进记录……
    但**密码框就在屏幕上**，WinRAR 自己会校验。所以退一步：不问包在哪，直接喂密码。

    代价：比 7z 校验慢（3.4 提速后每条约 0.2~0.4 秒，仍要等 WinRAR 的反应），
    而且会真的让 WinRAR 尝试打开文件。包特别大也没关系 —— 它只解文件头。

    返回 (状态, 密码, 试了几个)：ok / miss / cancel / err
    """
    if not _winrar_pwd_dialog()["hwnd"]:
        return PT_ERR, "WinRAR 现在没有密码框，没法盲试", 0
    total = len(passwords)
    for i, pwd in enumerate(passwords, 1):
        if cancel and cancel[0]:
            return "cancel", "", i - 1
        d = _winrar_pwd_dialog()
        if not d["hwnd"]:
            # 上一个密码把框关掉了；等一会儿看是不是会重新弹（弹了说明上一个是错的）
            d = _wait_pwd_dialog(1.5)
            if not d["hwnd"]:
                prev = passwords[i - 2] if i >= 2 else ""
                if _winrar_opened_something():
                    return PT_OK, prev, i - 1
                # 框关了、也不再弹、WinRAR 也没打开任何东西 —— 这条路走不下去了。
                # .7z 之类就是这样：错一次直接关框（弹「诊断信息」），不给你第二次机会。
                # 这时候必须如实报错，绝不能返回 miss —— 那会让界面说「39 个都试过了」，
                # 而实际上只投了 1 条，用户会以为密码库里的密码全不对。
                return PT_ERR, (
                    "WinRAR 收下第 %d 条密码后就把密码框关了、也不再弹新的。\n"
                    "这个格式（.7z 之类）错一次就不给第二次机会，盲试没法接着试。\n"
                    "改成点【浏览】把包选出来，让它走 7-Zip 校验（那样一条也只要几毫秒）。"
                    % max(i - 1, 1)), i - 1
        ok, msg = deliver_password_to_winrar(pwd)
        if not ok:
            return PT_ERR, msg, i
        if _wait_password_verdict(d["hwnd"], per_try, cancel) == "ok":
            return PT_OK, pwd, i
        if log:
            log("[%d/%d] %s … 不对" % (i, total, mask_password(pwd)), "muted")
    return "miss", "", total


# ---------------------------------------- 从 WinRAR「整理密码」导入
#
# WinRAR 把整理密码存在注册表 HKCU\Software\WinRAR\Passwords\Data，是加密的，
# 没有公开格式。所以这里反过来用 WinRAR 自己当"解码器"：自动打开「整理密码」
# 窗口，逐行选中并点「编辑」，从「密码信息」对话框里把密码读出来。
# 全程只读不写，每条记录最后都按「取消」关闭，不会改动 WinRAR 的任何设置。

LVM_GETITEMCOUNT = 0x1004
LVM_GETNEXTITEM = 0x100C
LVM_SETITEMSTATE = 0x102B
LVIF_STATE = 0x0008
LVIF_TEXT = 0x0001
LVIS_FOCUSED = 0x0001
LVIS_SELECTED = 0x0002
WM_COMMAND_ = 0x0111
ORG_CMD_EDIT = 104        # 整理密码窗口里的「编辑」按钮控件 ID
ORG_CMD_CANCEL = 2        # 「取消」
INFO_ID_PWD = 102         # 密码信息对话框：密码文本
INFO_ID_LABEL = 104       #               密码标签
INFO_ID_MASK = 106        #               选择压缩文件
WINRAR_EXE = r"C:\Program Files\WinRAR\WinRAR.exe"
WINRAR_EXE_X86 = r"C:\Program Files (x86)\WinRAR\WinRAR.exe"


class LVITEM(ctypes.Structure):
    """x64 的 LVITEM（跨进程写进目标内存用）"""
    _fields_ = [
        ("mask", ctypes.c_uint), ("iItem", ctypes.c_int),
        ("iSubItem", ctypes.c_uint), ("state", ctypes.c_uint),
        ("stateMask", ctypes.c_uint), ("pszText", ctypes.c_void_p),
        ("cchTextMax", ctypes.c_int), ("iImage", ctypes.c_int),
        ("lParam", ctypes.c_void_p), ("iIndent", ctypes.c_int),
        ("iGroupId", ctypes.c_int), ("cColumns", ctypes.c_uint),
        ("puColumns", ctypes.c_void_p), ("piColFmt", ctypes.c_void_p),
        ("iGroup", ctypes.c_int),
    ]


def _winrar_tops():
    """winrar.exe 的所有可见顶层窗口 [(hwnd, class, title)]"""
    out = []
    for h in _top_windows():
        if _win_proc_name(h) == "winrar.exe":
            out.append((h, _win_class(h), _win_text(h)))
    return out


def winrar_find_organizer():
    """找已打开的「整理密码」窗口"""
    for h, cls, title in _winrar_tops():
        if ("整理密码" in title or "Organize passwords" in title) and cls == "#32770":
            return h
    return None


def _menu_find_item(hwnd, keywords):
    """在窗口主菜单里按文字找菜单项，返回命令 ID 或 None"""
    import ctypes
    from ctypes import wintypes
    raw = ctypes.WinDLL("user32")
    menu = raw.GetMenu(hwnd)
    if not menu:
        return None

    def walk(m):
        n = raw.GetMenuItemCount(m)
        for i in range(n):
            sub = raw.GetSubMenu(m, i)
            ln = raw.GetMenuStringW(sub or m, i, None, 0, 0x400)
            txt = ""
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 2)
                raw.GetMenuStringW(sub or m, i, buf, ln + 2, 0x400)
                txt = buf.value
            if sub:
                r = walk(sub)
                if r is not None:
                    return r
            else:
                if any(k in txt for k in keywords):
                    tid = raw.GetMenuItemID(m, i)
                    if tid not in (-1, 0xFFFFFFFF):
                        return tid
        return None

    return walk(menu)


def winrar_open_organizer():
    """打开 WinRAR 的整理密码窗口（必要时先启动 WinRAR）。
    返回 (整理密码窗口, 我们是否打开了它, 我们是否打开了输入密码窗口)。
    每一步都有硬超时，绝不无限空转。"""
    org = winrar_find_organizer()
    if org:
        return org, False, False

    u = ctypes.windll.user32

    # 找或启动主窗口（带菜单的 WinRarWindow 才是主窗口）
    def _find_main():
        for h, cls, title in _winrar_tops():
            if cls == "WinRarWindow" and u.GetMenu(h):
                return h
        for h, cls, title in _winrar_tops():
            if cls == "WinRarWindow":
                return h
        return None

    main = _find_main()
    if main is None:
        exe = WINRAR_EXE if os.path.isfile(WINRAR_EXE) else WINRAR_EXE_X86
        if not os.path.isfile(exe):
            raise RuntimeError("本机没有找到 WinRAR（%s）" % exe)
        subprocess.Popen([exe], **gui_launch_kwargs())
        end = time.time() + 20.0
        while time.time() < end:
            main = _find_main()
            if main:
                break
            time.sleep(0.4)
        if not main:
            raise RuntimeError("WinRAR 已启动但 20 秒内没等到主窗口。"
                               "可能是被安全软件拦截，或弹出了首次运行向导，请手动打开 WinRAR 主界面后重试")

    tid = _menu_find_item(main, ("设置默认密码", "Set default password", "设置密码")) or 205
    u.PostMessageW(main, WM_COMMAND_, tid, 0)

    # 等「输入密码」对话框
    pwd_dlg = None
    end = time.time() + 12.0
    while time.time() < end:
        for h, cls, title in _winrar_tops():
            if cls == "#32770" and ("输入密码" in title or "Enter password" in title):
                pwd_dlg = h
                break
        if pwd_dlg:
            break
        time.sleep(0.3)
    if not pwd_dlg:
        # 可能是菜单命令 ID 对不上（本地化差异）。给出可操作提示，而不是静默失败。
        raise RuntimeError("没等到 WinRAR 的「输入密码」对话框（可能是语言版本差异）。"
                           "请手动打开：WinRAR 菜单「文件」→「设置默认密码」，再点一次导入")

    # 点「整理密码」按钮
    btn = None
    end = time.time() + 8.0
    while time.time() < end:
        for h, c, style, text, vis in _child_windows(pwd_dlg):
            if vis and c == "Button" and ("整理密码" in text or "Organize" in text):
                btn = h
                break
        if btn:
            break
        time.sleep(0.3)
    if not btn:
        u.PostMessageW(pwd_dlg, WM_COMMAND_, ORG_CMD_CANCEL, 0)
        raise RuntimeError("在「输入密码」对话框里没找到「整理密码」按钮。"
                           "请手动点「整理密码」打开该窗口，再点一次导入")
    # 用 PostMessageW（异步）而不是 SendMessageW：点击「整理密码」会弹出模态窗口，
    # 若用同步 SendMessageW，会卡在等待 WinRAR 的模态消息循环而永久阻塞。
    u.PostMessageW(btn, BM_CLICK, 0, 0)

    # 等整理密码窗口
    end = time.time() + 12.0
    while time.time() < end:
        org = winrar_find_organizer()
        if org:
            return org, True, True
        time.sleep(0.3)
    raise RuntimeError("点了「整理密码」但窗口没弹出来。"
                       "若 WinRAR 设置了主密码会先弹主密码框，请先输入主密码，再点一次导入")


def _lv_get_text(hwnd, item, sub=0):
    """跨进程读 ListView 单元格文本（WinRAR 列表第一列显示的就是密码/标签）"""
    from ctypes import wintypes
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                 wintypes.DWORD, wintypes.DWORD]
    k.VirtualAllocEx.restype = ctypes.c_void_p
    k.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                wintypes.DWORD]
    k.VirtualFreeEx.restype = wintypes.BOOL
    k.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.WriteProcessMemory.restype = wintypes.BOOL
    k.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.ReadProcessMemory.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL

    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = k.OpenProcess(0x0008 | 0x0010 | 0x0020, False, pid.value)
    if not hproc:
        return ""
    remote = None
    try:
        it = LVITEM(mask=LVIF_TEXT, iItem=item, iSubItem=sub, cchTextMax=256)
        size = ctypes.sizeof(LVITEM) + 1024
        remote = k.VirtualAllocEx(hproc, None, size, 0x3000, 0x04)
        if not remote:
            return ""
        it.pszText = remote + ctypes.sizeof(LVITEM)
        buf = ctypes.create_string_buffer(bytes(it), size)
        w = ctypes.c_size_t(0)
        if not k.WriteProcessMemory(hproc, remote, buf, size, ctypes.byref(w)):
            return ""
        raw = ctypes.WinDLL("user32")
        raw.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
        raw.SendMessageW(hwnd, 0x1073, item, remote)     # LVM_GETITEMTEXTW
        out = ctypes.create_string_buffer(1024)
        r = ctypes.c_size_t(0)
        if not k.ReadProcessMemory(hproc, remote + ctypes.sizeof(LVITEM), out, 1024,
                                   ctypes.byref(r)):
            return ""
        return ctypes.wstring_at(ctypes.addressof(out))
    finally:
        if remote:
            k.VirtualFreeEx(hproc, remote, 0, 0x8000)
        k.CloseHandle(hproc)


def _lv_count(hwnd):
    return ctypes.windll.user32.SendMessageW(hwnd, LVM_GETITEMCOUNT, 0, 0)


def _lv_focused(hwnd):
    return ctypes.windll.user32.SendMessageW(hwnd, LVM_GETNEXTITEM, LVIS_FOCUSED, 0)


def _lv_select_row(hwnd, index):
    """跨进程选中 ListView 的第 index 行（标准做法：远程内存里放 LVITEM）"""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                 wintypes.DWORD, wintypes.DWORD]
    k.VirtualAllocEx.restype = ctypes.c_void_p
    k.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                wintypes.DWORD]
    k.VirtualFreeEx.restype = wintypes.BOOL
    k.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.WriteProcessMemory.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL

    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    hproc = k.OpenProcess(0x0008 | 0x0010 | 0x0020, False, pid.value)  # VM_OP|VM_READ|VM_WRITE
    if not hproc:
        return False
    remote = None
    try:
        item = LVITEM(mask=LVIF_STATE, iItem=index, state=LVIS_FOCUSED | LVIS_SELECTED,
                      stateMask=LVIS_FOCUSED | LVIS_SELECTED)
        size = ctypes.sizeof(LVITEM) + 64
        remote = k.VirtualAllocEx(hproc, None, size, 0x3000, 0x04)
        if not remote:
            return False
        buf = ctypes.create_string_buffer(bytes(item), size)
        written = ctypes.c_size_t(0)
        if not k.WriteProcessMemory(hproc, remote, buf, size, ctypes.byref(written)):
            return False
        raw = ctypes.WinDLL("user32")
        raw.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM]
        raw.SendMessageW.restype = ctypes.c_long
        return bool(raw.SendMessageW(hwnd, LVM_SETITEMSTATE, index, remote))
    finally:
        if remote:
            k.VirtualFreeEx(hproc, remote, 0, 0x8000)
        k.CloseHandle(hproc)


def _wait_password_info(known, timeout=8.0):
    """等「密码信息 / Password information」对话框弹出来（只认新窗口）"""
    end = time.time() + timeout
    while time.time() < end:
        for h, cls, title in _winrar_tops():
            if h in known:
                continue
            if cls == "#32770" and ("密码信息" in title or "Password information" in title):
                return h
        time.sleep(0.25)
    return None


def winrar_read_organizer(log=None):
    """从 WinRAR 整理密码窗口读出所有条目。返回 list[dict(name, pwd, note)]"""
    def _log(m):
        if log:
            log(m)

    if os.name != "nt":
        raise RuntimeError("仅支持 Windows")

    u = ctypes.windll.user32
    org = winrar_find_organizer()
    we_opened_org = False
    we_opened_pwd = False
    if not org:
        _log("没有发现已打开的「整理密码」窗口，尝试自动打开 ...")
        org, we_opened_org, we_opened_pwd = winrar_open_organizer()
        if not org:
            raise RuntimeError("打不开 WinRAR 的整理密码窗口。请手动打开它"
                               "（WinRAR 里按 Ctrl+P -> 点「整理密码」），再点一次导入")
        _log("已自动打开整理密码窗口")

    try:
        lst = None
        for h, c, style, text, vis in _child_windows(org):
            if vis and "SysListView32" in c:
                lst = h
        if not lst:
            raise RuntimeError("整理密码窗口里没找到密码列表")
        cnt = _lv_count(lst)
        if cnt <= 0:
            return []
        _log("列表里有 %d 条密码记录，开始逐条读取 ..." % cnt)

        known = set(h for h, _, _ in _winrar_tops())
        out = []
        for i in range(cnt):
            if not _lv_select_row(lst, i):
                _log("第 %d 行选中失败，跳过" % (i + 1))
                continue
            _t0 = time.time()
            u.PostMessageW(org, WM_COMMAND_, ORG_CMD_EDIT, 0)
            info = _wait_password_info(known, 8.0)
            if not info:
                _log("第 %d 行没有弹出密码信息对话框，跳过" % (i + 1))
                continue
            pwd = label = mask = ""
            edits = {}
            for h, c, style, text, vis in _child_windows(info):
                if not vis or c != "Edit":
                    continue
                cid = u.GetDlgCtrlID(h)
                buf = ctypes.create_unicode_buffer(1024)
                u.SendMessageW(h, 0x000D, 1024, buf)     # WM_GETTEXT
                edits[cid] = buf.value
            if INFO_ID_PWD in edits:
                pwd, label, mask = (edits.get(INFO_ID_PWD, ""),
                                    edits.get(INFO_ID_LABEL, ""),
                                    edits.get(INFO_ID_MASK, ""))
            else:
                # 控件 ID 对不上时按位置兜底：从上到下 = 密码/标签/掩码
                import ctypes.wintypes as wt
                rows = []
                for h, c, style, text, vis in _child_windows(info):
                    if not vis or c != "Edit":
                        continue
                    r = wt.RECT()
                    u.GetWindowRect(h, ctypes.byref(r))
                    rows.append((r.top, r.left, h))
                rows.sort()
                vals = [get_edit_text(h) for _, _, h in rows]
                pwd = vals[0] if vals else ""
                label = vals[1] if len(vals) > 1 else ""
                mask = vals[2] if len(vals) > 2 else ""
            u.PostMessageW(info, WM_COMMAND_, ORG_CMD_CANCEL, 0)
            if pwd:
                # 完整性核对：列表第一列显示的就是密码（没设标签时）或标签
                ltxt = _lv_get_text(lst, i, 0)
                if ltxt and ltxt not in (pwd, label.strip()):
                    _log("  %d/%d  警告：与列表显示不一致，请人工核对这条" % (i + 1, cnt))
                out.append({"name": label.strip(), "pwd": pwd,
                            "note": mask.strip(), "used": 0, "hits": 0})
                _log("  %d/%d  名称=%r 密码长度=%d" % (
                    i + 1, cnt, label.strip() or "(无标签)", len(pwd)))
            else:
                _log("  %d/%d  这一条密码是空的，跳过" % (i + 1, cnt))
            time.sleep(0.15)

        _log("读取完成，共 %d 条" % len(out))
        return out
    finally:
        if we_opened_org and u.IsWindow(org):
            u.PostMessageW(org, WM_COMMAND_, ORG_CMD_CANCEL, 0)


def get_edit_text(hwnd):
    try:
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.user32.SendMessageW(hwnd, 0x000D, 1024, buf)
        return buf.value
    except Exception:
        return ""


# ================================================================ 图形界面
if True:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    # ---------------------------------------------------------- 配色
    # 两套调色板，键必须一一对应。切主题时靠「颜色值反查角色」给已有控件重新上色，
    # 所以**所有颜色值必须全局唯一**（不能出现两个角色用同一个色值），
    # _test/theme_test.py 里有一致性检查。
    DARK = {
        "BG": "#0e1116",           # 窗口底色
        "NAV": "#11151b",          # 侧栏 / 顶栏 / 状态栏
        "CARD": "#161b22",         # 卡片
        "CARD2": "#1c222b",        # 输入框 / 次级按钮
        "CARD3": "#232b36",        # 悬停
        "BORDER": "#1f2731",       # 卡片描边
        "BORDER2": "#2e3846",      # 输入框 / 按钮描边
        "BORDER3": "#3a4557",      # 按钮悬停描边
        "FG": "#e8edf5",           # 主文字
        "FG2": "#b8c2d2",          # 次文字
        "MUTED": "#7e8a9c",        # 说明文字
        "MUTED2": "#5f6b7d",       # 更弱的文字（状态栏右侧、日志时间戳）
        "FG_DIS": "#5d6879",       # 禁用文字
        "OK": "#3ddc97",
        "WARN": "#f0b45c",
        "ERR": "#ff6b6b",
        "ACCENT": "#4c8dff",
        "ACCENT2": "#2f6fe0",
        "ACCENT_HOVER": "#5c99ff",
        "ACCENT_SOFT": "#18233a",  # 侧栏选中底色
        "ACCENT_DIS": "#26374f",   # 主按钮禁用底色
        "BTN_DIS": "#171c24",      # 次级按钮禁用底色
        "ACCENT_FG_DIS": "#7d8ea8",  # 主按钮禁用时的文字
        "ON_ACCENT": "#ffffff",    # 主按钮上的文字
        "INPUT_BG": "#0b0f14",     # 日志 / 列表 / 文本框底色
        "TROUGH": "#10151b",       # 进度条槽
        "SEL_BG": "#25344c",       # 列表 / 表格选中行
        "SCROLL": "#2b3542",       # 滚动条滑块
        "SCROLL_HOVER": "#3d4a5c",
        "SCROLL_ACTIVE": "#4a5a70",
        "MENU_SEL": "#3a4353",     # 右键菜单选中项
    }
    LIGHT = {
        "BG": "#e9edf4",
        "NAV": "#f7f9fd",
        "CARD": "#fdfdfd",
        "CARD2": "#e4eaf4",
        "CARD3": "#d3dcea",
        "BORDER": "#d8dfea",
        "BORDER2": "#b0bccb",
        "BORDER3": "#94a2b4",
        "FG": "#1a2030",
        "FG2": "#39435a",
        "MUTED": "#74808f",
        "MUTED2": "#8a95a6",
        "FG_DIS": "#aab4c2",
        "OK": "#0f8a52",
        "WARN": "#96600f",
        "ERR": "#cf2f2f",
        "ACCENT": "#2b66d9",
        "ACCENT2": "#1f52b5",
        "ACCENT_HOVER": "#4a86ee",
        "ACCENT_SOFT": "#e3edff",
        "ACCENT_DIS": "#b9cdf0",
        "BTN_DIS": "#dfe6f0",      # 次级按钮禁用底色
        "ACCENT_FG_DIS": "#f0f5fc",  # 主按钮禁用时的文字
        "ON_ACCENT": "#ffffff",
        "INPUT_BG": "#f2f6fb",
        "TROUGH": "#dde4ee",
        "SEL_BG": "#cfe0ff",
        "SCROLL": "#cdd5e0",
        "SCROLL_HOVER": "#b6c0ce",
        "SCROLL_ACTIVE": "#a3aebf",
        "MENU_SEL": "#dbe6f7",
    }
    PALETTES = {"dark": DARK, "light": LIGHT}

    THEME_MODE = "auto"        # dark / light / auto（auto = 跟随系统）
    THEME_NAMES = {"dark": "深色", "light": "浅色", "auto": "跟随系统"}

    PAD = 0
    FONT = "Microsoft YaHei UI"


def set_palette(name):
    """把某一套配色注入模块全局（BG / CARD / FG ...），界面代码直接用这些名字"""
    pal = PALETTES.get(name) or DARK
    g = globals()
    for k, v in pal.items():
        g[k] = v
    return pal


def current_palette_name():
    """当前实际生效的是哪套（把 auto 解析成 dark / light）"""
    return resolve_theme(THEME_MODE)


def resolve_theme(mode):
    """把主题模式解析成实际要用的调色板名字"""
    if mode == "light":
        return "light"
    if mode == "dark":
        return "dark"
    return system_theme()


def system_theme():
    """读 Windows 的「应用模式」设置：浅色 / 深色"""
    if os.name != "nt":
        return "dark"
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            for vname in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                try:
                    v, _ = winreg.QueryValueEx(k, vname)
                    return "light" if int(v) else "dark"
                except OSError:
                    continue
    except Exception:
        pass
    return "dark"


# 颜色值 -> 角色名（切主题时反查用）
COLOR_ROLE = {}
for _pn, _pal in PALETTES.items():
    for _k, _v in _pal.items():
        COLOR_ROLE[_v.lower()] = _k
del _pn, _pal, _k, _v


def palette_conflicts():
    """返回颜色值重复的项。同一个角色在两套里用同一个色值是允许的（比如 ON_ACCENT），
    不同角色撞色则会导致切主题时控件被改成别人的颜色"""
    seen, dup = {}, []
    for pn in ("dark", "light"):
        for k, v in PALETTES[pn].items():
            low = v.lower()
            if low in seen:
                if seen[low][1] != k:
                    dup.append((low, "%s.%s" % seen[low], "%s.%s" % (pn, k)))
            else:
                seen[low] = (pn, k)
    return dup


def missing_keys():
    """两套调色板的键是否完全一致"""
    d, l = set(DARK), set(LIGHT)
    return sorted(d ^ l)


# ---------------------------------------------------------------- 设置文件

SETTINGS_FILE = "settings.json"


def settings_path():
    base = app_dir()
    try:
        probe = os.path.join(base, ".stest.tmp")
        with open(probe, "wb") as f:
            f.write(b"x")
        try:
            os.remove(probe)
        except Exception:
            pass
        return os.path.join(base, SETTINGS_FILE)
    except Exception:
        return os.path.join(os.environ.get("APPDATA", base), "FileDisguiser",
                            SETTINGS_FILE)


def load_settings():
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    try:
        p = settings_path()
        d = os.path.dirname(p)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


# 首次导入时先按默认（跟随系统）刷一遍，后面的界面代码才会拿到正确色值
THEME_MODE = (load_settings().get("theme") or "auto")
if THEME_MODE not in ("dark", "light", "auto"):
    THEME_MODE = "auto"
set_palette(resolve_theme(THEME_MODE))


def dpi_scale():
    """开启 DPI 感知并返回系统缩放系数（125% -> 1.25），避免高分屏字体发虚"""
    if os.name != "nt":
        return 1.0
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # 系统 DPI 感知
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        dpi = 0
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
        except Exception:
            try:
                hdc = ctypes.windll.user32.GetDC(0)
                dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSX
                ctypes.windll.user32.ReleaseDC(0, hdc)
            except Exception:
                dpi = 0
        if dpi and 72 <= dpi <= 480:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


UI_SCALE = dpi_scale()


def S(v):
    """把设计稿像素换算成当前屏幕的像素"""
    return int(round(v * UI_SCALE))


# 日志框空着的时候显示这一行浅色占位文字，第一次写日志时自动清掉
LOG_HINT = "这里会显示处理过程和结果"


def _apply_theme(root):
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except Exception:
        pass

    st.configure(".", background=BG, foreground=FG, fieldbackground=CARD2,
                 bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
                 focuscolor=ACCENT, font=(FONT, 10))

    # ---- 容器
    st.configure("TFrame", background=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("Nav.TFrame", background=NAV)
    st.configure("Inset.TFrame", background=TROUGH)

    # ---- 文字
    st.configure("TLabel", background=BG, foreground=FG)
    st.configure("Card.TLabel", background=CARD, foreground=FG2)
    st.configure("Muted.TLabel", background=BG, foreground=MUTED)
    st.configure("MutedCard.TLabel", background=CARD, foreground=MUTED,
                 font=(FONT, 9))
    st.configure("Title.TLabel", background=BG, foreground=FG,
                 font=(FONT, 15, "bold"))
    st.configure("Head.TLabel", background=CARD, foreground=FG,
                 font=(FONT, 11, "bold"))
    # 警示条（密码库解不开、需要人工处理的那种，平时不占位）
    st.configure("WarnBox.TFrame", background=CARD2, bordercolor=WARN,
                 borderwidth=1, relief="solid")
    st.configure("WarnBox.TLabel", background=CARD2, foreground=WARN,
                 font=(FONT, 9, "bold"))

    # ---- 输入（底色用 INPUT_BG，比卡片暗一档，一眼能看出是能填的地方）
    st.configure("TEntry", fieldbackground=INPUT_BG, foreground=FG, insertcolor=FG,
                 bordercolor=BORDER2, lightcolor=INPUT_BG, darkcolor=INPUT_BG,
                 borderwidth=1, padding=S(7))
    st.map("TEntry", bordercolor=[("focus", ACCENT)],
           lightcolor=[("focus", INPUT_BG)], darkcolor=[("focus", INPUT_BG)])
    st.configure("TCombobox", fieldbackground=INPUT_BG, background=CARD2,
                 foreground=FG, arrowcolor=FG2, bordercolor=BORDER2,
                 lightcolor=INPUT_BG, darkcolor=INPUT_BG, borderwidth=1,
                 padding=S(6))
    st.map("TCombobox", fieldbackground=[("readonly", INPUT_BG)],
           foreground=[("readonly", FG)],
           bordercolor=[("focus", ACCENT), ("hover", BORDER2)],
           arrowcolor=[("active", FG)])
    st.configure("TSpinbox", fieldbackground=INPUT_BG, foreground=FG,
                 bordercolor=BORDER2, arrowcolor=FG2, padding=S(6))

    # ---- 勾选
    st.configure("TCheckbutton", background=CARD, foreground=FG2,
                 focuscolor=CARD, font=(FONT, 9),
                 indicatorbackground=CARD2, indicatorforeground=FG_DIS,
                 upperbordercolor=BORDER2, lowerbordercolor=BORDER2)
    st.map("TCheckbutton",
           background=[("active", CARD)],
           foreground=[("active", FG)],
           indicatorbackground=[("selected", ACCENT), ("pressed", ACCENT2),
                                ("active", CARD3)],
           indicatorforeground=[("selected", ON_ACCENT)])

    # ---- 按钮（三档：主操作 / 次级 / 轻量）
    st.configure("TButton", background=CARD2, foreground=FG2, bordercolor=BORDER2,
                 lightcolor=CARD2, darkcolor=CARD2, relief="flat",
                 padding=(S(14), S(7)), font=(FONT, 10))
    st.map("TButton",
           background=[("pressed", CARD3), ("active", CARD3), ("disabled", BTN_DIS)],
           foreground=[("disabled", FG_DIS), ("active", FG)],
           bordercolor=[("active", BORDER3)],
           lightcolor=[("active", CARD3)], darkcolor=[("active", CARD3)])
    st.configure("Accent.TButton", background=ACCENT, foreground=ON_ACCENT,
                 bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT,
                 relief="flat", padding=(S(18), S(9)), font=(FONT, 10, "bold"))
    st.map("Accent.TButton",
           background=[("pressed", ACCENT2), ("active", ACCENT_HOVER),
                       ("disabled", ACCENT_DIS)],
           foreground=[("disabled", ACCENT_FG_DIS)],
           bordercolor=[("active", ACCENT_HOVER)],
           lightcolor=[("active", ACCENT_HOVER)], darkcolor=[("active", ACCENT_HOVER)])
    st.configure("Ghost.TButton", background=CARD2, foreground=FG2,
                 bordercolor=BORDER2, lightcolor=BORDER2, darkcolor=BORDER2,
                 relief="flat", padding=(S(12), S(6)), font=(FONT, 9))
    st.map("Ghost.TButton",
           background=[("active", CARD3), ("pressed", CARD3)],
           foreground=[("active", FG)],
           bordercolor=[("active", BORDER2)],
           lightcolor=[("active", BORDER2)], darkcolor=[("active", BORDER2)])
    st.configure("Tiny.TButton", background=CARD2, foreground=MUTED,
                 bordercolor=BORDER2, lightcolor=BORDER2, darkcolor=BORDER2,
                 relief="flat", padding=(S(8), S(3)), font=(FONT, 8))
    st.map("Tiny.TButton", background=[("active", CARD3)],
           foreground=[("active", FG2)],
           lightcolor=[("active", BORDER2)], darkcolor=[("active", BORDER2)])

    # ---- 进度条（Idle 那档在空闲时和背景同色，省得留一条空槽在版面上）
    st.configure("TProgressbar", background=ACCENT, troughcolor=TROUGH,
                 bordercolor=TROUGH, lightcolor=ACCENT, darkcolor=ACCENT,
                 thickness=S(6))
    st.configure("Horizontal.Idle.TProgressbar", background=BG, troughcolor=BG,
                 bordercolor=BG, lightcolor=BG, darkcolor=BG, thickness=S(6))
    try:
        # ttk 的进度条样式名会自动带上 orient 前缀，所以布局得照 Horizontal 档抄一份
        st.layout("Horizontal.Idle.TProgressbar",
                  st.layout("Horizontal.TProgressbar"))
    except Exception:
        pass

    # ---- 表格
    st.configure("Treeview", background=CARD, fieldbackground=CARD,
                 foreground=FG2, bordercolor=CARD, borderwidth=0,
                 rowheight=S(30), font=(FONT, 9))
    st.configure("Treeview.Heading", background=CARD, foreground=MUTED,
                 relief="flat", borderwidth=0, padding=(S(8), S(7)),
                 font=(FONT, 9))
    st.map("Treeview.Heading", background=[("active", CARD)])
    st.map("Treeview", background=[("selected", SEL_BG)],
           foreground=[("selected", FG)])

    # ---- 其他
    st.configure("TLabelframe", background=CARD, foreground=MUTED, bordercolor=BORDER)
    st.configure("TLabelframe.Label", background=CARD, foreground=MUTED)
    st.configure("TSeparator", background=BORDER)
    st.configure("Vertical.TScrollbar", background=SCROLL, troughcolor=BG,
                 bordercolor=BG, arrowcolor=MUTED, gripcount=0, relief="flat",
                 darkcolor=SCROLL, lightcolor=SCROLL, width=S(9),
                 arrowsize=S(11))
    st.map("Vertical.TScrollbar",
           background=[("active", SCROLL_HOVER), ("pressed", SCROLL_ACTIVE)],
           darkcolor=[("active", SCROLL_HOVER)], lightcolor=[("active", SCROLL_HOVER)],
           arrowcolor=[("active", FG2)])
    st.configure("Horizontal.TScrollbar", background=SCROLL, troughcolor=BG,
                 bordercolor=BG, arrowcolor=MUTED, gripcount=0, relief="flat",
                 darkcolor=SCROLL, lightcolor=SCROLL, arrowsize=S(11))

    return st


# ---------------------------------------------------------------- 换主题
_TK_COLOR_OPTS = ("background", "foreground", "activebackground", "activeforeground",
                  "selectbackground", "selectforeground", "highlightbackground",
                  "highlightcolor", "insertbackground", "troughcolor",
                  "disabledforeground", "readonlybackground", "bg", "fg")


def _role_of(value):
    if not isinstance(value, str):
        return None
    return COLOR_ROLE.get(value.strip().lower())


def recolor_widget(w):
    """把控件上写死的旧调色板颜色，换成当前调色板里同一个角色的颜色"""
    try:
        cls = w.winfo_class()
    except Exception:
        return
    if cls in ("Frame", "Label", "Button", "Listbox", "Text", "Canvas", "Toplevel",
               "Menu", "Checkbutton", "Radiobutton", "Entry", "Message", "Tk",
               "Labelframe", "Scale"):
        fix = {}
        for opt in _TK_COLOR_OPTS:
            try:
                cur = w.cget(opt)
            except Exception:
                continue
            role = _role_of(cur)
            if not role:
                continue
            new = globals().get(role)
            if new and new.lower() != str(cur).lower():
                fix[opt] = new
        if fix:
            try:
                w.configure(**fix)
            except Exception:
                pass

    # 文本框 / 表格里单独设过的标签颜色（日志的 ok/warn/err、预览的 ok/same/bad）
    if hasattr(w, "tag_names"):
        try:
            tags = w.tag_names()
        except Exception:
            tags = ()
        for tag in tags:
            try:
                cfg = w.tag_configure(tag)
            except Exception:
                continue
            if not isinstance(cfg, dict):
                continue
            fix = {}
            for opt in ("foreground", "background"):
                role = _role_of(cfg.get(opt))
                if role and globals().get(role):
                    fix[opt] = globals()[role]
            if fix:
                try:
                    w.tag_configure(tag, **fix)
                except Exception:
                    pass


def recolor_tree(root):
    try:
        kids = root.winfo_children()
    except Exception:
        return
    for w in kids:
        recolor_widget(w)
        recolor_tree(w)


class ThemeSwitch(tk.Frame):
    """顶栏的主题切换：[深色 | 浅色 | 跟随系统]"""

    def __init__(self, master, on_change=None):
        super().__init__(master, bg=CARD2, highlightthickness=1,
                         highlightbackground=BORDER2, bd=0)
        self.on_change = on_change
        self.mode = THEME_MODE if THEME_MODE in THEME_NAMES else "auto"
        self._items = []
        for key in ("dark", "light", "auto"):
            lbl = tk.Label(self, text=THEME_NAMES[key], bg=CARD2, fg=MUTED,
                           font=(FONT, 9), padx=S(9), pady=S(2), cursor="hand2")
            lbl.pack(side="left", padx=S(1), pady=S(1))
            lbl.bind("<Button-1>", lambda e, k=key: self._pick(k))
            lbl.bind("<Enter>", lambda e, k=key: self._hover(k, True))
            lbl.bind("<Leave>", lambda e, k=key: self._hover(k, False))
            self._items.append((key, lbl))
        self._paint()

    def set_mode(self, mode):
        self.mode = mode if mode in THEME_NAMES else "auto"
        self._paint()

    def _pick(self, key):
        if key == self.mode:
            return
        self.set_mode(key)
        if self.on_change:
            self.on_change(key)

    def _hover(self, key, on):
        if key == self.mode:
            return
        for k, lbl in self._items:
            if k == key:
                lbl.configure(bg=(CARD3 if on else CARD2),
                              fg=(FG2 if on else MUTED))

    def _paint(self):
        for k, lbl in self._items:
            if k == self.mode:
                lbl.configure(bg=ACCENT, fg=ON_ACCENT, font=(FONT, 9, "bold"))
            else:
                lbl.configure(bg=CARD2, fg=MUTED, font=(FONT, 9))


# OLE 拖放用到的 Win32 结构（x64 对齐：FORMATETC 的 ptd 在偏移 8，STGMEDIUM 的
# 联合指针也在偏移 8），照 Windows SDK 头文件摆，不能随手写紧凑排列。
class _OleFormatEtc(ctypes.Structure):
    _fields_ = [("cfFormat", ctypes.c_uint16),
                ("ptd", ctypes.c_void_p),
                ("dwAspect", ctypes.c_uint32),
                ("lindex", ctypes.c_int32),
                ("tymed", ctypes.c_uint32)]


class _OleStgMedium(ctypes.Structure):
    _fields_ = [("tymed", ctypes.c_uint32),
                ("hGlobal", ctypes.c_void_p),
                ("pUnkForRelease", ctypes.c_void_p)]


class _OleComObject(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.c_void_p)]


class FileDropTarget:
    """Windows 拖放：整窗接受拖入，再按落点决定交给哪个区域，并给悬停卡片高亮。

    两条通道同时挂：
      · WM_DROPFILES（DragAcceptFiles + 子类化）—— 老式拖放源 / 测试 / 兜底；
      · OLE IDropTarget（RegisterDragDrop）—— 资源管理器真正走的那条，靠它在
        DragEnter / DragOver / DragLeave 时给卡片描边高亮（WM_DROPFILES 只有松手
        那一刻才来消息，做不出"拖到哪儿亮哪儿"）。

    注意：**不能在窗口过程 / COM 回调里直接调 Tk**（Tk 可能正在分派消息），
    所以回调只记坐标/把文件塞进队列，由 Tk 的定时器取出来处理。
    """

    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4
    # GUID 按内存字节序写（Data1/2/3 小端）
    IID_IUNKNOWN = bytes.fromhex("0000000000000000c000000000000046")
    IID_IDROPTARGET = bytes.fromhex("2201000000000000c000000000000046")

    def __init__(self, root, on_drop, on_hover=None, zone_at=None):
        self.root = root
        self.on_drop = on_drop          # on_drop(x_root, y_root, [paths])
        self.on_hover = on_hover or (lambda zone: None)
        self.zone_at = zone_at or (lambda x, y: None)
        self._hwnd = None
        self._queue = []
        self._proc = None
        self.ok = False
        self.ole_ok = False
        # OLE 悬停（DragEnter/DragOver 只写这两个变量，Tk 侧 _poll 再算落点）
        self._hover_pending = None
        self._hover_left = False
        # 防止 COM 回调 / vtable / 句柄被 GC 回收
        self._ole_refs = 1
        self._ole_com = None
        self._ole_vtbl = None
        self._ole_vtbl_arr = None
        self._ole_cbs = None

    # ------------------------------------------------------------ 安装 / 卸载
    def install(self):
        if os.name != "nt":
            return False
        try:
            self.root.update_idletasks()
            hwnd = int(self.root.wm_frame(), 16)
        except Exception:
            return False
        try:
            u = ctypes.windll.user32
            # DragAcceptFiles / DragQueryFile / DragQueryPoint / DragFinish 都在 shell32
            ctypes.windll.shell32.DragAcceptFiles(ctypes.c_void_p(hwnd), True)

            WNDPROC = ctypes.WINFUNCTYPE(
                ctypes.c_longlong,                 # LRESULT
                ctypes.c_void_p,                   # HWND
                ctypes.c_uint,                     # UINT msg
                ctypes.c_ulonglong,                # WPARAM
                ctypes.c_longlong)                 # LPARAM
            self._proc = WNDPROC(self._wndproc)

            u.SetWindowLongPtrW.restype = ctypes.c_void_p
            u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                            ctypes.c_void_p]
            self._old = u.SetWindowLongPtrW(
                ctypes.c_void_p(hwnd), self.GWLP_WNDPROC,
                ctypes.cast(self._proc, ctypes.c_void_p))
            if not self._old:
                return False
            self._hwnd = hwnd
            self.ok = True
            # 3.4：再登记 OLE 拖放目标（悬停高亮靠它）。失败也不影响 WM_DROPFILES 兜底。
            try:
                self.ole_ok = bool(self._install_ole(hwnd))
            except Exception:
                self.ole_ok = False
            self.root.after(60, self._poll)
            return True
        except Exception:
            return False

    def _install_ole(self, hwnd):
        """注册 OLE IDropTarget。返回 True/False。"""
        ole32 = ctypes.windll.ole32
        ole32.OleInitialize.argtypes = [ctypes.c_void_p]
        ole32.OleInitialize.restype = ctypes.c_long
        try:
            ole32.OleInitialize(None)       # Tk 主线程进 STA；已初始化过会返回 S_FALSE
        except Exception:
            pass

        HRESULT = ctypes.c_long
        ULONG = ctypes.c_ulong
        QI = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.POINTER(ctypes.c_void_p))
        RF = ctypes.WINFUNCTYPE(ULONG, ctypes.c_void_p)
        # POINTL 是 8 字节小结构，x64 ABI 按值放在一个 64 位寄存器里（低 32 位 x、
        # 高 32 位 y）。这里用 c_uint64 接，避免 ctypes 结构体按值回调的兼容问题。
        ENTER = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_uint32, ctypes.c_uint64,
                                   ctypes.POINTER(ctypes.c_uint32))
        OVER = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_uint32,
                                  ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint32))
        LEAVE = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p)
        DROP = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_uint32, ctypes.c_uint64,
                                  ctypes.POINTER(ctypes.c_uint32))
        self._ole_types = (QI, RF, ENTER, OVER, LEAVE, DROP)

        def _qi(this, riid, ppv):
            try:
                if not ppv:
                    return -2147024809      # E_INVALIDARG
                ppv[0] = None
                if not riid:
                    return -2147024809
                guid = ctypes.string_at(riid, 16)
                if guid in (self.IID_IUNKNOWN, self.IID_IDROPTARGET):
                    ppv[0] = this
                    self._ole_refs += 1
                    return 0
                return -2147467262          # E_NOINTERFACE
            except Exception:
                return -2147467259          # E_FAIL

        def _addref(this):
            self._ole_refs += 1
            return self._ole_refs

        def _release(this):
            if self._ole_refs > 0:
                self._ole_refs -= 1
            return self._ole_refs              # 我们自己留一份引用，不释放内存

        def _enter(this, dataobj, keystate, pt, effect):
            try:
                self._set_ole_effect(effect)
                self._hover_left = False
                self._hover_pending = self._split_point(pt)
            except Exception:
                pass
            return 0

        def _over(this, keystate, pt, effect):
            try:
                self._set_ole_effect(effect)
                self._hover_pending = self._split_point(pt)
            except Exception:
                pass
            return 0

        def _leave(this):
            try:
                self._hover_pending = None
                self._hover_left = True
            except Exception:
                pass
            return 0

        def _drop(this, dataobj, keystate, pt, effect):
            try:
                self._set_ole_effect(effect)
                x, y = self._split_point(pt)
                paths = self._ole_paths(dataobj)
                self._hover_pending = None
                self._hover_left = True
                if paths:
                    # 跟 WM_DROPFILES 一样只塞队列，由 Tk 侧 _poll 分派
                    self._queue.append((x, y, paths))
            except Exception:
                pass
            return 0

        self._ole_cbs = (QI(_qi), RF(_addref), RF(_release),
                         ENTER(_enter), OVER(_over), LEAVE(_leave), DROP(_drop))
        self._ole_vtbl_arr = (ctypes.c_void_p * 7)(
            *[ctypes.cast(fn, ctypes.c_void_p).value for fn in self._ole_cbs])
        self._ole_vtbl = ctypes.addressof(self._ole_vtbl_arr)
        self._ole_com = _OleComObject(lpVtbl=self._ole_vtbl)

        ole32.RegisterDragDrop.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        ole32.RegisterDragDrop.restype = ctypes.c_long
        hr = ole32.RegisterDragDrop(ctypes.c_void_p(hwnd),
                                    ctypes.c_void_p(ctypes.addressof(self._ole_com)))
        self._ole_hr = int(hr)
        return hr == 0

    @staticmethod
    def _split_point(pt):
        """把 x64 寄存器里按值传的 POINTL 拆成有符号 (x, y)"""
        v = int(pt) & 0xFFFFFFFFFFFFFFFF
        return _s32(v & 0xFFFFFFFF), _s32((v >> 32) & 0xFFFFFFFF)

    @staticmethod
    def _set_ole_effect(effect_ptr):
        """按源允许的效果挑一个（优先 COPY），写回 *pdwEffect"""
        try:
            allowed = int(effect_ptr[0])
            for eff in (1, 2, 4):          # COPY / MOVE / LINK
                if allowed & eff:
                    effect_ptr[0] = eff
                    return
            effect_ptr[0] = 0
        except Exception:
            pass

    def _ole_paths(self, dataobj):
        """从 OLE IDataObject 取 CF_HDROP 里的文件列表（纯 ctypes，不碰 Tk）"""
        if not dataobj:
            return []
        try:
            vt = ctypes.cast(dataobj, ctypes.POINTER(ctypes.c_void_p))[0]
            arr = ctypes.cast(vt, ctypes.POINTER(ctypes.c_void_p))
            GetDataProto = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p,
                ctypes.POINTER(_OleFormatEtc), ctypes.POINTER(_OleStgMedium))
            get_data = GetDataProto(arr[3])      # IDataObject::GetData 在 vtable[3]
            fmt = _OleFormatEtc(cfFormat=15,      # CF_HDROP
                                ptd=None, dwAspect=1,  # DVASPECT_CONTENT
                                lindex=-1, tymed=1)    # TYMED_HGLOBAL
            stg = _OleStgMedium()
            hr = get_data(dataobj, ctypes.byref(fmt), ctypes.byref(stg))
            if hr != 0:
                return []
            try:
                k32 = ctypes.windll.kernel32
                k32.GlobalLock.argtypes = [ctypes.c_void_p]
                k32.GlobalLock.restype = ctypes.c_void_p
                k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
                addr = k32.GlobalLock(ctypes.c_void_p(stg.hGlobal))
                if not addr:
                    return []
                try:
                    # DROPFILES: DWORD pFiles; POINT pt; BOOL fNC; BOOL fWide; = 20 字节
                    p_files, _px, _py, _fnc, f_wide = struct.unpack(
                        "<Iiiii", ctypes.string_at(addr, 20))
                    paths = []
                    cur = addr + p_files
                    if f_wide:
                        while len(paths) < 100000:
                            s = ctypes.wstring_at(cur)
                            if not s:
                                break
                            paths.append(s.replace("/", os.sep))
                            cur += (len(s) + 1) * 2
                    else:
                        while len(paths) < 100000:
                            b = ctypes.string_at(cur)
                            if not b:
                                break
                            paths.append(b.decode("mbcs", "replace").replace("/", os.sep))
                            cur += len(b) + 1
                    return paths
                finally:
                    k32.GlobalUnlock(ctypes.c_void_p(stg.hGlobal))
            finally:
                try:
                    ole32 = ctypes.windll.ole32
                    ole32.ReleaseStgMedium.argtypes = [ctypes.POINTER(_OleStgMedium)]
                    ole32.ReleaseStgMedium.restype = None
                    ole32.ReleaseStgMedium(ctypes.byref(stg))
                except Exception:
                    pass
        except Exception:
            return []

    # ---- 窗口过程
    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == self.WM_DROPFILES:
            try:
                self._collect(wparam)
            except Exception:
                pass
            return 0
        try:
            u = ctypes.windll.user32
            u.CallWindowProcW.restype = ctypes.c_longlong
            u.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_uint, ctypes.c_ulonglong,
                                          ctypes.c_longlong]
            return u.CallWindowProcW(ctypes.c_void_p(self._old),
                                     ctypes.c_void_p(hwnd), msg, wparam, lparam)
        except Exception:
            return 0

    def _collect(self, hdrop):
        from ctypes import wintypes
        u = ctypes.windll.user32
        shell = ctypes.windll.shell32
        pt = wintypes.POINT()
        shell.DragQueryPoint(ctypes.c_void_p(hdrop), ctypes.byref(pt))

        shell.DragQueryFileW.restype = ctypes.c_uint
        shell.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                         ctypes.c_wchar_p, ctypes.c_uint]
        n = shell.DragQueryFileW(ctypes.c_void_p(hdrop), 0xFFFFFFFF, None, 0)
        paths = []
        for i in range(n):
            ln = shell.DragQueryFileW(ctypes.c_void_p(hdrop), i, None, 0)
            buf = ctypes.create_unicode_buffer(ln + 2)
            shell.DragQueryFileW(ctypes.c_void_p(hdrop), i, buf, ln + 2)
            if buf.value:
                paths.append(buf.value.replace("/", os.sep))
        shell.DragFinish(ctypes.c_void_p(hdrop))
        if not paths:
            return
        u.ClientToScreen(ctypes.c_void_p(self._hwnd), ctypes.byref(pt))
        self._queue.append((int(pt.x), int(pt.y), paths))

    def _poll(self):
        # 悬停：先处理离开/移动（DragOver 很密，只取最后一次坐标算落点）
        try:
            if self._hover_left:
                self._hover_left = False
                self._hover_pending = None
                self.on_hover(None)
            if self._hover_pending is not None:
                x, y = self._hover_pending
                self._hover_pending = None
                self.on_hover(self.zone_at(x, y))
        except Exception:
            traceback.print_exc()
        while self._queue:
            x, y, paths = self._queue.pop(0)
            try:
                self.on_hover(None)
                self.on_drop(x, y, paths)
            except Exception:
                traceback.print_exc()
        try:
            self.root.after(60, self._poll)
        except Exception:
            pass


def _s32(v):
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


class SideNav(tk.Frame):
    """左侧竖向导航。保留 add()/select()/index() 接口，跟原来的 Notebook 用法兼容。"""

    def __init__(self, master, width=178):
        super().__init__(master, bg=NAV, width=S(width))
        self.pack_propagate(False)
        self.pages = []
        self._items = []
        self._cur = None

    def add(self, page, text="", icon=""):
        self.pages.append(page)
        row = tk.Frame(self, bg=NAV, height=S(44))
        row.pack(fill="x", padx=S(10), pady=S(1))
        row.pack_propagate(False)
        bar = tk.Frame(row, bg=NAV, width=S(3))
        bar.pack(side="left", fill="y")
        lbl = tk.Label(row, text=text, bg=NAV, fg=FG2, anchor="w",
                       font=(FONT, 10), padx=S(15), cursor="hand2")
        lbl.pack(side="left", fill="both", expand=True)
        item = {"row": row, "bar": bar, "lbl": lbl, "page": page}
        self._items.append(item)
        for w in (row, lbl):
            w.bind("<Button-1>", lambda e, pg=page: self.select(pg))
            w.bind("<Enter>", lambda e, it=item: self._hover(it, True))
            w.bind("<Leave>", lambda e, it=item: self._hover(it, False))
        if self._cur is None:
            self.select(page)
        return page

    def _hover(self, item, on):
        if item["page"] is self._cur:
            return
        bg = CARD if on else NAV
        item["row"].configure(bg=bg)
        item["lbl"].configure(bg=bg, fg=(FG if on else FG2))
        item["bar"].configure(bg=bg)

    def select(self, target):
        if isinstance(target, int):
            if not (0 <= target < len(self.pages)):
                return
            target = self.pages[target]
        if target not in self.pages:
            return
        self._cur = target
        for it in self._items:
            on = it["page"] is target
            bg = ACCENT_SOFT if on else NAV
            it["row"].configure(bg=bg)
            it["bar"].configure(bg=(ACCENT if on else bg))
            it["lbl"].configure(bg=bg, fg=(FG if on else FG2),
                                font=(FONT, 10, "bold" if on else "normal"))
        try:
            target.tkraise()
        except Exception:
            pass

    def index(self, page):
        try:
            return self.pages.index(page)
        except ValueError:
            return -1


class ScrollPage(tk.Frame):
    """可滚动的页面容器：内容比窗口高时自动出现竖向滚动条，鼠标滚轮也能滚"""

    def __init__(self, master):
        super().__init__(master, bg=BG)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync)
        self.canvas.bind("<Configure>", self._sync)
        self._shown = False

    def _on_scroll(self, first, last):
        need = not (float(first) <= 0.0 and float(last) >= 1.0)
        if need and not self._shown:
            self.vsb.pack(side="right", fill="y")
            self._shown = True
        elif not need and self._shown:
            self.vsb.pack_forget()
            self._shown = False
        self.vsb.set(first, last)

    def _sync(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        w = self.canvas.winfo_width()
        if w > 1:
            self.canvas.itemconfigure(self._win, width=w)

    def wheel(self, event):
        if self._shown:
            delta = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(delta * 3, "units")


def guard_modal_grab(win):
    """给模态窗口挂上「一不可见就放掉抓取」的保险（见开发文档 5.11）。

    不挂的后果：按 Win+D（显示桌面）时 Tk 会把 grab 窗口藏起来，抓取却还挂在
    那个看不见的窗口上 —— 应用内模态把主窗口的消息全吃了，点任务栏再也弹不回来。

    `<Map>` / `<Unmap>` 会被子控件的事件带着触发（子控件的 bindtags 里有 toplevel），
    所以必须认 e.widget 是不是窗口自己。
    """
    def _unmap(e):
        if e.widget is not win:
            return
        try:
            win.grab_release()
        except Exception:
            pass

    def _map(e):
        if e.widget is not win:
            return

        def _regrab():
            try:
                if (win.winfo_exists() and win.wm_state() == "normal"
                        and win.grab_current() is None):
                    win.grab_set()
            except Exception:
                pass

        try:
            win.after(60, _regrab)
        except Exception:
            pass

    try:
        win.bind("<Unmap>", _unmap, add="+")
        win.bind("<Map>", _map, add="+")
    except Exception:
        pass


class _PwdDialog(tk.Toplevel):
    """新增 / 编辑一条常用密码"""

    def __init__(self, master, title, name="", pwd="", note=""):
        super().__init__(master)
        self.result = None
        self.title(title)
        self.configure(bg=BG)
        self.transient(master)
        self.resizable(False, False)

        f = ttk.Frame(self)
        f.pack(fill="both", expand=True, padx=S(18), pady=S(16))
        self.v_name = tk.StringVar(value=name)
        self.v_pwd = tk.StringVar(value=pwd)
        self.v_note = tk.StringVar(value=note)

        ttk.Label(f, text="名称").grid(row=0, column=0, sticky="w", pady=S(7))
        ttk.Entry(f, textvariable=self.v_name, width=34).grid(
            row=0, column=1, columnspan=2, sticky="ew", padx=(S(12), 0), pady=S(7))

        ttk.Label(f, text="密码").grid(row=1, column=0, sticky="w", pady=S(7))
        self.ent = ttk.Entry(f, textvariable=self.v_pwd, width=34, show="*")
        self.ent.grid(row=1, column=1, sticky="ew", padx=(S(12), 0), pady=S(7))
        self.var_show = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="显示", variable=self.var_show,
                        command=lambda: self.ent.configure(
                            show="" if self.var_show.get() else "*")).grid(
            row=1, column=2, sticky="w", padx=(S(8), 0))

        ttk.Label(f, text="备注").grid(row=2, column=0, sticky="w", pady=S(7))
        ttk.Entry(f, textvariable=self.v_note, width=34).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=(S(12), 0), pady=S(7))

        br = ttk.Frame(f)
        br.grid(row=3, column=0, columnspan=3, sticky="e", pady=(S(14), 0))
        ttk.Button(br, text="取消", style="Ghost.TButton",
                   command=self.destroy).pack(side="right")
        ttk.Button(br, text="确定", style="Accent.TButton",
                   command=self._ok).pack(side="right", padx=(0, S(8)))

        ttk.Label(f, text="名称只是给自己看的备注，密码才是实际会复制出去的东西。",
                  style="Muted.TLabel").grid(row=4, column=0, columnspan=3,
                                             sticky="w", pady=(S(8), 0))

        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        self._center(master)
        if not pwd:
            self.ent.focus_set()
        try:
            self.grab_set()
        except Exception:
            pass
        guard_modal_grab(self)
        self.wait_window()

    def _center(self, master):
        try:
            self.update_idletasks()
            w, h = self.winfo_width(), self.winfo_height()
            x = master.winfo_rootx() + (master.winfo_width() - w) // 2
            y = master.winfo_rooty() + (master.winfo_height() - h) // 2
            self.geometry("+%d+%d" % (max(0, x), max(0, y)))
        except Exception:
            pass

    def _ok(self):
        pwd = self.v_pwd.get()
        if not pwd:
            messagebox.showinfo(APP_NAME, "密码不能为空")
            return
        self.result = {"name": self.v_name.get().strip(),
                       "pwd": pwd,
                       "note": self.v_note.get().strip(),
                       "used": 0,
                       "hits": 0}
        self.destroy()


class _VaultPicker(tk.Toplevel):
    """从密码库里挑一条：双击或点【使用】"""

    def __init__(self, master, vault):
        super().__init__(master)
        self.vault = vault
        self.value = None
        self.title("从密码库选择")
        self.configure(bg=BG)
        self.transient(master)
        self.geometry("%dx%d" % (S(640), S(430)))

        f = ttk.Frame(self)
        f.pack(fill="both", expand=True, padx=S(16), pady=S(14))
        cols = ("no", "name", "pwd", "note")
        self.tree = ttk.Treeview(f, columns=cols, show="headings")
        for k, txt, w in [("no", "#", 40), ("name", "名称", 140),
                          ("pwd", "密码", 170), ("note", "备注", 230)]:
            self.tree.heading(k, text=txt)
            self.tree.column(k, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        for i, it in enumerate(vault, 1):
            self.tree.insert("", "end", values=(i, it["name"],
                                                "•" * min(12, max(4, len(it["pwd"]))),
                                                it["note"]))
        if self.tree.get_children():
            self.tree.selection_set(self.tree.get_children()[0])
        self.tree.bind("<Double-1>", lambda e: self._use())

        br = ttk.Frame(f)
        br.pack(fill="x", pady=(S(12), 0))
        ttk.Button(br, text="取消", style="Ghost.TButton",
                   command=self.destroy).pack(side="right")
        ttk.Button(br, text="使用", style="Accent.TButton",
                   command=self._use).pack(side="right", padx=(0, S(8)))

        self.bind("<Return>", lambda e: self._use())
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        try:
            x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
            y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 2
            self.geometry("+%d+%d" % (max(0, x), max(0, y)))
        except Exception:
            pass
        try:
            self.grab_set()
        except Exception:
            pass
        guard_modal_grab(self)
        self.wait_window()

    def _use(self):
        sel = self.tree.selection()
        if sel:
            try:
                idx = self.tree.index(sel[0])
            except Exception:
                idx = -1
            if 0 <= idx < len(self.vault):
                item = self.vault[idx]
                item["used"] = int(item.get("used", 0)) + 1
                self.value = item["pwd"]
        self.destroy()

    def pick(self):
        return self.value


class _WinRARHelper(tk.Toplevel):
    """WinRAR 助手：认出 WinRAR 正开着哪个包 → 拿密码库逐个试 → 把对的密码填回去。

    WinRAR 自带的自动检测密码只认它自己的密码簿，猜不中就干等用户手输；
    这里用 7-Zip 的 t 命令去验（一个包几毫秒），试出来直接填进 WinRAR 的密码框，
    WinRAR 自己接着解压，等于给它换了个更靠谱的"大脑"。
    """

    def __init__(self, master, vault):
        super().__init__(master)
        self.app = master
        self.vault = vault
        self.busy = False
        self.cancel = [False]
        self.q = queue.Queue()
        self.watching = False
        self._last_pwd_hwnd = None
        self._watch_job = None
        self.last_pwd = ""

        self.title("WinRAR 助手")
        self.configure(bg=BG)
        self.transient(master)
        self.geometry("%dx%d" % (S(780), S(540)))
        self.minsize(S(660), S(470))

        f = tk.Frame(self, bg=BG)
        f.pack(fill="both", expand=True, padx=S(16), pady=S(14))

        # ---- 状态块
        st = tk.Frame(f, bg=CARD, highlightthickness=1,
                      highlightbackground=BORDER, bd=0)
        st.pack(fill="x")
        si = tk.Frame(st, bg=CARD)
        si.pack(fill="x", padx=S(16), pady=S(12))
        r1 = tk.Frame(si, bg=CARD)
        r1.pack(fill="x")
        self.lbl_dot = tk.Label(r1, text="●", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.lbl_dot.pack(side="left")
        self.lbl_run = tk.Label(r1, text="正在检测 WinRAR…", bg=CARD, fg=FG2,
                                font=(FONT, 10, "bold"))
        self.lbl_run.pack(side="left", padx=(S(6), S(16)))
        self.lbl_pwdbox = tk.Label(r1, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.lbl_pwdbox.pack(side="left")
        self.lbl_src = tk.Label(r1, text="", bg=CARD, fg=MUTED2, font=(FONT, 9))
        self.lbl_src.pack(side="right")

        # ---- 压缩包
        r2 = tk.Frame(si, bg=CARD)
        r2.pack(fill="x", pady=(S(10), 0))
        tk.Label(r2, text="压缩包", bg=CARD, fg=FG2, font=(FONT, 9)).pack(side="left")
        self.var_arc = tk.StringVar()
        # 这个框里的路径是「用户自己填的」还是「程序自动猜的」，盯梢时要分开对待：
        # 自动猜的值可能是上一轮留下的老包，拿它去 7-Zip 里试等于试错对象。
        self._arc_manual = False
        ent = ttk.Entry(r2, textvariable=self.var_arc)
        ent.pack(side="left", fill="x", expand=True, padx=(S(10), S(6)))
        ent.bind("<KeyRelease>", lambda e: setattr(self, "_arc_manual", True))
        ttk.Button(r2, text="浏览", style="Ghost.TButton",
                   command=self._pick).pack(side="right")
        self.btn_rescan = ttk.Button(r2, text="重新检测", style="Ghost.TButton",
                                     command=self.refresh)
        self.btn_rescan.pack(side="right", padx=(0, S(6)))

        # ---- 开关
        r3 = tk.Frame(si, bg=CARD)
        r3.pack(fill="x", pady=(S(10), 0))
        self.var_feed = tk.BooleanVar(value=True)
        ttk.Checkbutton(r3, text="试出来后自动填回 WinRAR 密码框",
                        variable=self.var_feed).pack(side="left")
        self.var_watch = tk.BooleanVar(value=False)
        ttk.Checkbutton(r3, text="后台盯着（WinRAR 一弹密码框就自动试）",
                        variable=self.var_watch,
                        command=self._toggle_watch).pack(side="left", padx=(S(18), 0))

        # ---- 动作
        r4 = tk.Frame(si, bg=CARD)
        r4.pack(fill="x", pady=(S(12), 0))
        self.btn_run = ttk.Button(r4, text="自动试密码", style="Accent.TButton",
                                  command=self.run_crack)
        self.btn_run.pack(side="left")
        self.btn_extract = ttk.Button(r4, text="用试出的密码自己解压…",
                                      style="Ghost.TButton",
                                      command=lambda: self.run_crack(extract=True))
        self.btn_extract.pack(side="left", padx=(S(8), 0))
        self.btn_stop = ttk.Button(r4, text="停止", style="Ghost.TButton",
                                   command=self.stop)
        self.btn_stop.pack(side="left", padx=(S(8), 0))
        self.btn_stop.configure(state="disabled")     # 空闲时没什么可停的
        self.lbl_state = tk.Label(r4, text="", bg=CARD, fg=MUTED, font=(FONT, 9))
        self.lbl_state.pack(side="right")

        # ---- 日志
        wrap = tk.Frame(f, bg=INPUT_BG, highlightthickness=1,
                        highlightbackground=BORDER, bd=0)
        wrap.pack(fill="both", expand=True, pady=(S(12), 0))
        self.txt = tk.Text(wrap, height=8, bg=INPUT_BG, fg=FG2, insertbackground=FG,
                           relief="flat", wrap="word", font=("Consolas", 9),
                           padx=S(12), pady=S(9), bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(S(2), S(2)), pady=S(2))
        self.txt.pack(side="left", fill="both", expand=True,
                      padx=(S(2), 0), pady=S(2))
        for tag, col in (("ok", OK), ("warn", WARN), ("err", ERR),
                         ("muted", MUTED2), ("hint", MUTED2)):
            self.txt.tag_configure(tag, foreground=col)
        self.txt.configure(state="disabled")

        # ---- 底栏
        br = tk.Frame(f, bg=BG)
        br.pack(fill="x", pady=(S(10), 0))
        tk.Label(br, text="只读 WinRAR，不改它的任何设置；密码只在内存里过一遍。",
                 bg=BG, fg=MUTED2, font=(FONT, 8)).pack(side="left")
        ttk.Button(br, text="关闭", style="Ghost.TButton",
                   command=self.close).pack(side="right")

        self.bind("<Escape>", lambda e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()
        self._say("这是给 WinRAR 补的自动检测密码。先把加密的压缩包用 WinRAR 打开、"
                  "让密码框弹出来，再点【自动试密码】；也可以勾上后台盯着，"
                  "以后 WinRAR 一弹密码框就自动填。", "muted")
        if not self.vault:
            self._say("密码库现在是空的 —— 先去「常用密码」页存几个，"
                      "或者点那里的【从 WinRAR 导入】把 WinRAR 里的密码整批搬过来。", "warn")
        if not self._resolve_archive():
            self._say("没认出来是哪个包 —— 没关系，点【自动试密码】我直接把密码喂给 "
                      "WinRAR，让它自己判断对错（每条约 0.2~0.4 秒）；"
                      "想快一点就点【浏览】把包选出来，那就走 7-Zip 校验。", "warn")
        try:
            self.grab_set()
        except Exception:
            pass
        # 模态抓取的救生索（见 _fix_modal_state）：Win+D 会把窗口藏起来，
        # 抓取留在看不见的窗口上会把整个程序锁死。
        self.bind("<Unmap>", self._on_unmap, add="+")
        self.bind("<Map>", self._on_map, add="+")
        self._tick = 0
        self._poll()

    # ---------------------------------------------------------------- 模态抓取
    def _regrab(self):
        """重新拿回模态抓取（已经有人抓着就不抢，别把 messagebox 弄坏）"""
        try:
            if not self.winfo_exists():
                return
            if self.wm_state() != "normal":
                return
            cur = self.grab_current()
        except Exception:
            return
        if cur is None:
            try:
                self.grab_set()
            except Exception:
                pass

    def _on_unmap(self, e=None):
        """被最小化 / 被 Win+D 藏起来 → 立刻放掉抓取。

        这是本程序最容易把自己锁死的坑：Tk 的 grab 是「应用内模态」，
        抓取窗口一旦不可见，主窗口就收不到任何鼠标事件 —— 表现就是
        点了任务栏也弹不回来，永远停在最小化。
        """
        if e is not None and e.widget is not self:
            return
        try:
            self.grab_release()
        except Exception:
            pass

    def _on_map(self, e=None):
        if e is not None and e.widget is not self:
            return
        try:
            self.after(60, self._regrab)
        except Exception:
            pass

    def _fix_modal_state(self):
        """每 800 ms 检查一次抓取有没有悬空。

        只做两件事，都不许抢用户的操作：
          · 自己被藏成 withdrawn、**而主窗口刚好从最小化回来** → 跟着弹出来；
            注意必须判「刚好回来」这个跳变 —— 主窗口本来就正常的话，
            withdrawn 是别的缘故，硬弹出来会跟用户的动作打架。
          · 自己正常显示但抓取没了（被别的窗口释放过）→ 拿回来。
        自己是最小化（iconic）时什么都不做 —— 那是用户主动最小化的。
        """
        try:
            st = self.wm_state()
            app_st = self.app.wm_state()
        except Exception:
            return
        was_iconic = getattr(self, "_app_was_iconic", False)
        self._app_was_iconic = (app_st == "iconic")
        if st == "withdrawn":
            if was_iconic and app_st == "normal":
                try:
                    self.deiconify()
                    self.lift()
                    self._regrab()
                except Exception:
                    pass
            return
        if st == "normal":
            self._regrab()

    # ---------------------------------------------------------------- 界面小工具
    def _say(self, msg, tag=None):
        ts = time.strftime("%H:%M:%S ")
        self.txt.configure(state="normal")
        self.txt.insert("end", ts, "muted")
        self.txt.insert("end", msg + "\n", tag or ())
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _set_busy(self, on):
        self.busy = on
        try:
            self.btn_run.configure(state="disabled" if on else "normal")
            self.btn_extract.configure(state="disabled" if on else "normal")
            self.btn_rescan.configure(state="disabled" if on else "normal")
            self.btn_stop.configure(state="normal" if on else "disabled")
        except Exception:
            pass

    def _set_state(self, text, level=None):
        col = {"ok": OK, "warn": WARN, "err": ERR}.get(level, MUTED)
        self.lbl_state.configure(text=text, fg=col)

    # ---------------------------------------------------------------- 检测
    def refresh(self):
        """重新看一眼 WinRAR 的状态，把认出来的包填进输入框"""
        st = find_winrar_state()
        self.state = st
        if st["running"]:
            self.lbl_dot.configure(fg=OK)
            title = (st["main_title"] or "").strip()
            self.lbl_run.configure(text="WinRAR 已启动" + ("（%s）" % title
                                                          if title else ""))
        else:
            self.lbl_dot.configure(fg=MUTED)
            self.lbl_run.configure(text="WinRAR 没在运行")
        if st["pwd_hwnd"]:
            self.lbl_pwdbox.configure(text="·  密码框已弹出，可以自动填", fg=OK)
        else:
            self.lbl_pwdbox.configure(text="·  还没看到密码框", fg=MUTED)
        if st["archive"]:
            self.lbl_src.configure(text="来源：" + st["source"], fg=MUTED2)
            self.var_arc.set(st["archive"].replace("/", os.sep))
            self._arc_manual = False        # 这行是程序猜的，不算用户填的
        elif st["want_name"]:
            self.lbl_src.configure(
                text="WinRAR 要开：%s（路径没认出来 —— 直接试也行，或点【浏览】选）"
                     % st["want_name"],
                fg=WARN)
        else:
            self.lbl_src.configure(text="", fg=MUTED2)
        return st

    def _resolve_archive(self):
        """返回当前输入框里的包路径（顺手把 WinRAR 认出来的补进去）。

        注意：盯梢刷状态时用的是 deep=False（不搜硬盘），所以这里如果拿不到，
        要**自己再深搜一次** —— 用户主动点按钮，多等一两秒可以接受。
        """
        p = (self.var_arc.get() or "").strip().strip('"')
        if p and os.path.isfile(p):
            return p
        st = getattr(self, "state", None) or {}
        if st.get("archive"):
            self.var_arc.set(st["archive"])
            self._arc_manual = False
            return st["archive"]
        st = find_winrar_state(deep=True)      # 认包最后一搏：按名字搜盘
        self.state = st
        if st.get("archive"):
            self.var_arc.set(st["archive"].replace("/", os.sep))
            self._arc_manual = False
            return st["archive"]
        return ""

    def _pick(self):
        f = filedialog.askopenfilename(
            title="选要试密码的压缩包",
            filetypes=[("压缩包", "*.rar *.zip *.7z *.tar *.gz *.bz2 *.xz *.iso"),
                       ("所有文件", "*.*")])
        if f:
            self.var_arc.set(f.replace("/", os.sep))
            self._arc_manual = True

    # ---------------------------------------------------------------- 试密码
    def run_crack(self, extract=False, force_feed=False, blind=False):
        if self.busy:
            return
        path = self._resolve_archive()

        # 认出来的路径必须和 WinRAR 要开的那个包对得上，否则宁可不认。
        # （输入框里可能是上一轮自动填进去的残留路径，拿它去 7-Zip 里试 = 试错对象）
        dlg = _winrar_pwd_dialog()          # 顺手拿最新的提示文字，比缓存准
        hint = dlg.get("hint") or ((getattr(self, "state", None) or {}).get("pwd_hint") or "")
        if path and hint and not archive_matches_hint(path, hint):
            self._say("输入框里的包（%s）和 WinRAR 要开的（%s）对不上，先不用它"
                      % (os.path.basename(path),
                         _archive_name_in_text(hint) or "?"), "warn")
            path = ""

        # 盲试的唯一意义是「不知道包在哪」。只要认得出来，就别用这条慢路。
        if not extract:
            blind = not bool(path)
        if extract and not path:
            messagebox.showwarning(
                APP_NAME, "【自己解压】得先知道是哪个包 —— 点【浏览】选一下，"
                          "或者先让 WinRAR 把包打开。")
            return

        pwds = dedup_passwords(self.vault)
        if not pwds:
            messagebox.showinfo(APP_NAME, "密码库是空的，先去「常用密码」页存几个")
            return

        if blind:
            if not dlg["hwnd"]:
                messagebox.showwarning(
                    APP_NAME,
                    "认不出是哪个压缩包，WinRAR 现在也没有密码对话框，没法试。\n\n"
                    "两个办法：\n"
                    "· 先双击那个加密包，让 WinRAR 把密码框弹出来，再点【自动试密码】；\n"
                    "· 或者点【浏览】直接把包选出来。")
                return
        else:
            seven = find_7z()
            if not seven:
                messagebox.showwarning(APP_NAME, "找不到 7-Zip，没法验证密码")
                return

        dest = None
        if extract:
            d = filedialog.askdirectory(title="解压到哪个文件夹")
            if not d:
                return
            dest = d

        self.cancel[0] = False
        self._set_busy(True)
        self._set_state("正在试…")
        if blind:
            self._say("=== 认不出包，改成直接喂给 WinRAR 试（%d 个密码，"
                      "每条约 0.2~0.4 秒，比 7-Zip 慢但不用知道包在哪）===" % len(pwds))
        else:
            self._say("=== 拿 %d 个密码试 %s ===" % (len(pwds), os.path.basename(path)))
        # 盯梢触发的那一轮必须回填 WinRAR，否则试出来也没人接手
        feed = bool(self.var_feed.get()) or force_feed

        def log(m, tag=None):
            self.q.put(("log", m, tag))

        def work():
            try:
                if blind:
                    kind, pwd, tried = winrar_blind_try(
                        pwds, log=log, cancel=self.cancel)
                else:
                    kind, pwd, tried = crack_archive_password(
                        path, pwds, seven, log=log, cancel=self.cancel)
            except Exception as e:
                kind, pwd, tried = PT_ERR, str(e), 0
            self.q.put(("result", kind, pwd, tried, len(pwds), path, feed, dest,
                        blind))

        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        if self.busy:
            self.cancel[0] = True
            self._say("收到，正在停…", "warn")

    def _handle_result(self, kind, pwd, tried, total, path, feed, dest, blind=False):
        self._set_busy(False)
        if kind == "cancel":
            self._set_state("已停止", "warn")
            self._say("已停止（试了 %d 个）" % tried, "muted")
            return
        if kind == PT_ERR:
            self._set_state("试不了", "err")
            self._say("试不了：%s" % pwd, "err")
            if not blind:
                self._say("（伪装过的 mp4 之类不是真正的压缩包 —— 先在「还原」页把包提取出来再试）",
                          "muted")
            return
        if kind == "miss":
            # 用**实际试过的条数**，不是密码库总数：盲试可能半路就停了，
            # 写「39 个都试过了」会把用户误导成「密码库里没有对的密码」
            n = tried or total
            self._set_state("%d 个都不对" % n, "warn")
            self._say("%d 个密码都试过了，一个都不对" % n, "warn")
            if n < total:
                self._say("（密码库里一共 %d 个，这一轮只试到第 %d 个）" % (total, n), "muted")
            self._say("去 WinRAR 里手输一次看看真正的密码长什么样，"
                      "或者点【从 WinRAR 导入】把它的密码簿搬过来", "muted")
            return
        # ok
        self.last_pwd = pwd
        if pwd == "":
            self._set_state("这个包没加密", "warn")
            self._say("这个包根本没密码，WinRAR 直接打开就行", "warn")
            return
        self._set_state("第 %d 个命中" % tried, "ok")
        self._say("第 %d 个就对上了：%s" % (tried, pwd), "ok")
        # 这里**故意先不复制剪贴板**：WinRAR 盯着剪贴板，密码一进去它就自己提交，
        # 紧接着我们去写输入框就会扑空（误报「没有密码框」）。等投递完再复制。

        # 被真实压缩包验证过的密码往前挪一位 —— 下次试得更快
        try:
            act, old, new = self.app.vault_promote(pwd)
            if act:
                self._say("已在密码库里把它从第 %d 位提到第 %d 位" % (old, new), "ok")
            elif new:
                self._say("命中次数 +1（现在第 %d 位）" % new, "muted")
        except Exception:
            pass

        # 盲试模式：密码是 WinRAR 自己验过的，而且已经在它手里了，不用再投一次
        if blind:
            set_clipboard_text(pwd)
            self._set_state("WinRAR 已接受这个密码", "ok")
            self._say("密码已经填进 WinRAR 了，它自己会接着往下走", "ok")
            self._say("密码同时复制到了剪贴板", "muted")
            return
        # 用户点的是【自己解压】就以解压为准，不再往 WinRAR 里塞（两个动作会打架）
        if dest:
            self._do_extract(path, pwd, dest)
            set_clipboard_text(pwd)
            return
        if feed:
            ok, msg = deliver_password_to_winrar(pwd)
            self._say(msg, "ok" if ok else "warn")
            if ok:
                self._set_state("已填进 WinRAR", "ok")
            set_clipboard_text(pwd)      # 投递完了再复制，免得 WinRAR 抢先吃掉
            self._say("密码已复制到剪贴板", "muted")
            return
        set_clipboard_text(pwd)
        self._say("密码已复制到剪贴板", "muted")

    def _do_extract(self, path, pwd, dest):
        self._say("开始解压到 %s …" % dest)
        self._set_busy(True)

        def work():
            ext = os.path.splitext(path)[1].lower()
            if ext == ".rar":
                ok, msg = extract_with_unrar(path, dest, pwd)
            else:
                ok, msg = extract_with_7z(path, dest, pwd)
            self.q.put(("extracted", ok, msg, dest))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- 后台盯梢
    def _toggle_watch(self):
        self.watching = bool(self.var_watch.get())
        if self.watching:
            self._say("开始盯着 WinRAR：它一弹密码框，我就拿密码库去试。"
                      "（关掉这个窗口就停）", "ok")
            self._last_pwd_hwnd = None
            self._watch_tick()
        else:
            self._say("已停止盯梢", "muted")
            if self._watch_job:
                try:
                    self.after_cancel(self._watch_job)
                except Exception:
                    pass
                self._watch_job = None

    def _watch_tick(self):
        if not self.watching:
            return
        try:
            # deep=False：盯梢每 900 ms 跑一次，不能在里面做「按名字搜硬盘」这种耗时活
            st = find_winrar_state(deep=False)
            hwnd = st.get("pwd_hwnd")
            if not hwnd:
                self._last_pwd_hwnd = None
            elif hwnd != self._last_pwd_hwnd:
                self._last_pwd_hwnd = hwnd
                self._on_pwd_dialog(st)
        except Exception:
            pass
        try:
            self._watch_job = self.after(900, self._watch_tick)
        except Exception:
            self._watch_job = None

    def _on_pwd_dialog(self, st):
        """WinRAR 刚弹出密码框：认包 → 试密码 → 填回去。认不出包就直接盲试。"""
        if self.busy:
            return          # 正在试别的，等这一轮完
        # 盯梢给的是 find_winrar_state(deep=False) 的结果，里面的 archive 只来自
        # 「最近打开」记录。这里补一次深搜（按密码框提示里的文件名搜盘，实测 0.1 秒），
        # 能认出来就别用盲试 —— 盲试在 .7z 这种「错一次就不给第二次机会」的格式上
        # 只能试一条，而 7-Zip 校验是毫秒级。
        path = st.get("archive") or ""
        if not path:
            st2 = find_winrar_state(deep=True)
            if st2.get("archive"):
                self.state = st2
                path = st2["archive"]
        if path:
            self.var_arc.set(path.replace("/", os.sep))
            self._arc_manual = False
            self._say("WinRAR 弹密码框了 → 开始试 %s" % os.path.basename(path), "muted")
        else:
            self._say("WinRAR 弹密码框了，但认不出是哪个包 → 直接喂给它试（盲试）", "warn")
        self.run_crack(force_feed=True)      # 认得出来走 7-Zip，认不出自动转盲试

    # ---------------------------------------------------------------- 消息泵
    def _poll(self):
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                if msg[0] == "log":
                    self._say(msg[1], msg[2])
                elif msg[0] == "result":
                    self._handle_result(*msg[1:])
                elif msg[0] == "extracted":
                    _, ok, txt, dest = msg
                    self._set_busy(False)
                    self._say(txt, "ok" if ok else "err")
                    if ok:
                        self._set_state("已解压", "ok")
                        try:
                            os.startfile(dest)
                        except Exception:
                            pass
            except Exception:
                traceback.print_exc()
        self._tick = getattr(self, "_tick", 0) + 1
        if self._tick % 10 == 0:            # 每 ~800 ms 检查一次抓取
            self._fix_modal_state()
        try:
            self.after(80, self._poll)
        except Exception:
            pass

    def close(self):
        self.watching = False
        self.cancel[0] = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            if getattr(self.app, "_winrar_helper", None) is self:
                self.app._winrar_helper = None
        except Exception:
            pass
        self.destroy()


class DisguiserApp(tk.Tk):
    # 状态栏左边那个小圆点的语义色：level -> 调色板角色名
    _STATUS_ROLES = {"info": "MUTED", "ok": "OK", "warn": "WARN",
                     "err": "ERR", "busy": "ACCENT"}

    def __init__(self):
        global THEME_MODE
        super().__init__()
        # 先把上次选的主题读出来并刷好配色，后面的控件才会用对色
        try:
            mode = load_settings().get("theme")
            if mode in ("dark", "light", "auto"):
                THEME_MODE = mode
        except Exception:
            pass
        set_palette(resolve_theme(THEME_MODE))
        self._theme_name = current_palette_name()

        self.title("%s v%s" % (APP_NAME, APP_VERSION))
        try:
            self.tk.call("tk", "scaling", 1.3333333 * UI_SCALE)
        except Exception:
            pass
        self.geometry("%dx%d" % (S(1080), S(820)))
        self.minsize(S(960), S(680))
        self.configure(bg=BG)
        _apply_theme(self)

        self.q = queue.Queue()
        self.busy = False
        self.cancel_flag = [False]
        self.payload = []
        self.sources_candidates = []

        # 常用密码库（读取失败时不崩、也不覆盖：解不开的那份改名存档，界面挂警示条）
        self.vault = []
        self.vault_err = ""
        self.vault_parked = ""
        self.vault, self.vault_err, self.vault_parked = vault_load_safe()
        self._clip_timer = None
        self._clip_value = None
        self.drop_zones = {}        # 拖放落点区域：carrier / payload / unpack / rename
        self._drop_hover = None     # 当前拖放悬停高亮的区域（3.4 OLE 拖放）
        self._drop_hover_saved = None   # (高亮控件, 原 highlightbackground)

        self._build_shell()
        self._build_pack_tab()
        self._build_unpack_tab()
        self._build_rename_tab()
        self._build_vault_tab()
        self._build_github_tab()
        self._build_help_tab()
        if self.vault_err:
            self._write(self.txt_vault,
                        "密码库读取失败：%s（%s）" % (self.vault_err, vault_path()), "err")
            if self.vault_parked:
                self._write(self.txt_vault,
                            "原文件没删，已改名存档为：%s"
                            % os.path.basename(self.vault_parked), "muted")
            self._write(self.txt_vault,
                        "要拿回里面的密码：到原来那台电脑（原来那个 Windows 账户）"
                        "打开本程序 → 【导出 JSON】→ 把 json 拷过来 → 这里点【从 JSON 导入】。",
                        "muted")
        self._refresh_tools_badge()
        if _journal_recovered:
            # 3.2：上次的改动没来得及写回 exe（崩溃/被杀/helper 失败），从 journal 恢复了
            self._status("上次没写回软件的密码库改动已恢复，退出时会重新写回", "warn")
            self._write(self.txt_vault,
                        "上次改的密码没来得及写回软件（程序被强行关掉或被杀），"
                        "已从本机恢复记录里恢复；退出时会重新写回 exe。", "warn")
        if UI_SCALE != 1.0:
            self._rescale_ui(self)
        self._fit_window()

        self.after(80, self._drain)
        self.bind_all("<MouseWheel>", self._wheel_route)
        # Win+D 之后主窗口被还原：把那扇被 Tk 藏起来的助手窗跟着叫回来
        self.bind("<Map>", self._on_root_map, add="+")
        # 跟随系统时，Windows 里切了深/浅色，这边最多 3 秒后跟上
        self.after(1200, self._tick_theme)
        # 拖放要在窗口真正建好之后再挂（要拿 HWND）
        self.drop = FileDropTarget(self, self._on_drop,
                                   on_hover=self._on_drop_hover,
                                   zone_at=self._zone_at_screen)
        self.after(200, self.drop.install)
        # 3.3：启动 1.5 秒后后台查一次新版本（离线/失败静默，不拖慢启动）
        self.after(1500, self._start_update_check)

    # -------------------------------------------------- 主窗口被还原
    def _on_root_map(self, e=None):
        """主窗口从最小化回来时，把被 Win+D 藏掉的助手窗一起叫回来。

        `<Map>` 会被所有子控件的 Map 事件带着触发（子控件的 bindtags 里有 toplevel），
        所以必须认 e.widget 是不是自己，否则主窗口一建控件就跑一遍。
        """
        if e is not None and e.widget is not self:
            return
        w = getattr(self, "_winrar_helper", None)
        if w is None:
            return
        try:
            if not w.winfo_exists():
                self._winrar_helper = None
                return
            if w.wm_state() == "withdrawn":
                w.deiconify()
                w.lift()
                w.after(80, w._regrab)
        except Exception:
            pass

    # -------------------------------------------------- 拖放
    def _zone_at(self, x, y):
        """落点在哪个拖放区域上：carrier / payload / unpack / rename / None"""
        try:
            w = self.winfo_containing(x, y)
        except Exception:
            return None
        while w is not None:
            for key, zone in self.drop_zones.items():
                if w is zone:
                    return key
            w = getattr(w, "master", None)
        return None

    def _zone_at_screen(self, x, y):
        """屏幕坐标落在哪个拖放区域（OLE 拖放用）。

        不依赖 WindowFromPoint：直接比每张卡片外框的屏幕矩形，且只认当前页面
        可见（mapped）的卡片。整张卡片（含内边距）都算落点，比 _zone_at 只认
        内层 Frame 宽松一点，拖到卡片边缘也能高亮 / 松手生效。
        """
        for key, zone in self.drop_zones.items():
            try:
                w = zone.master if getattr(zone, "master", None) is not None else zone
                if not w.winfo_ismapped():
                    continue
                wx, wy = w.winfo_rootx(), w.winfo_rooty()
                ww, wh = w.winfo_width(), w.winfo_height()
                if ww > 1 and wh > 1 and wx <= x < wx + ww and wy <= y < wy + wh:
                    return key
            except Exception:
                continue
        return None

    def _zone_hl_widget(self, key):
        """返回该区域负责显示悬停描边的控件（区域自己或外层卡片）"""
        zone = self.drop_zones.get(key)
        if zone is None:
            return None
        for w in (zone, getattr(zone, "master", None)):
            if w is None:
                continue
            try:
                w.cget("highlightbackground")
                return w
            except Exception:
                continue
        return None

    def _drop_hover_clear(self):
        if self._drop_hover_saved is not None:
            w, old = self._drop_hover_saved
            self._safe_conf(w, "highlightbackground", old)
        self._drop_hover = None
        self._drop_hover_saved = None

    def _on_drop_hover(self, zone):
        """OLE DragEnter / DragOver / DragLeave 折算出的悬停区域（Tk 线程）"""
        if zone == self._drop_hover:
            return
        self._drop_hover_clear()
        w = self._zone_hl_widget(zone)
        if w is None:
            return
        try:
            old = str(w.cget("highlightbackground"))
            w.configure(highlightbackground=ACCENT)
            self._drop_hover = zone
            self._drop_hover_saved = (w, old)
        except Exception:
            self._drop_hover = None
            self._drop_hover_saved = None

    @staticmethod
    def _expand_paths(paths, sub=True):
        """把拖进来的文件/文件夹展开成文件列表（文件夹按需递归）"""
        out = []
        for p in paths:
            if os.path.isdir(p):
                if sub:
                    for r, _d, fs in os.walk(p):
                        for f in fs:
                            out.append(os.path.join(r, f))
                else:
                    try:
                        for f in os.listdir(p):
                            fp = os.path.join(p, f)
                            if os.path.isfile(fp):
                                out.append(fp)
                    except Exception:
                        pass
            elif os.path.isfile(p):
                out.append(p)
        return out

    def _flash(self, key, ms=700):
        """拖放成功后让那块区域闪一下边框：区域自己带描边就闪自己，否则闪它外面的卡片"""
        zone = self.drop_zones.get(key)
        if not zone:
            return
        for w in (zone, getattr(zone, "master", None)):
            if w is None:
                continue
            try:
                old = w.cget("highlightbackground")
            except Exception:
                continue
            try:
                w.configure(highlightbackground=ACCENT)
            except Exception:
                continue
            self.after(ms, lambda o=w, c=old: self._safe_conf(o, "highlightbackground", c))
            return

    @staticmethod
    def _safe_conf(w, opt, val):
        try:
            w.configure(**{opt: val})
        except Exception:
            pass

    def _on_drop(self, x, y, paths):
        """拖放落点分派（WM_DROPFILES / OLE Drop 都已由 FileDropTarget 转到 Tk 线程）"""
        self._drop_hover_clear()
        paths = [p for p in paths if os.path.exists(p)]
        if not paths:
            return
        zone = self._zone_at(x, y)
        if zone is None:
            # OLE Drop 给的坐标是屏幕坐标、且落点可能落在卡片边距上：用矩形兜底
            zone = self._zone_at_screen(x, y)

        if zone == "carrier":
            f = next((p for p in paths if os.path.isfile(p)), None)
            if not f:
                self._status("载体得是文件（视频/图片），文件夹不行", "warn")
                return
            self.set_carrier(f)
            extra = "（拖了 %d 个，只取第一个）" % len(paths) if len(paths) > 1 else ""
            self._status("载体已换成 %s%s" % (os.path.basename(f), extra), "ok")
            self._flash("carrier")
            return

        if zone == "payload":
            n = 0
            for p in paths:
                p = p.replace("/", os.sep)
                if p not in self.payload:
                    self.payload.append(p)
                    n += 1
            self._refresh_payload()
            skip = len(paths) - n
            self._status("已拖入 %d 项到「要隐藏的内容」%s" % (
                n, "（%d 项重复，已跳过）" % skip if skip > 0 else ""), "ok")
            self._flash("payload")
            return

        if zone == "unpack":
            f = next((p for p in paths if os.path.isfile(p)), None)
            if not f:
                self._status("还原页要拖文件（伪装后的 mp4/jpg 等）", "warn")
                return
            self.var_dis.set(f.replace("/", os.sep))
            self._status("已选中伪装文件 %s" % os.path.basename(f), "ok")
            self._flash("unpack")
            return

        if zone == "rename":
            got = self._expand_paths(paths, sub=self.var_rn_sub.get())
            if not got:
                self._status("没找到可改名的文件", "warn")
                return
            before = len(self.rn_files)
            self._rn_add(got)
            self._status("已拖入 %d 个文件，共 %d 个待改名" % (
                len(self.rn_files) - before, len(self.rn_files)), "ok")
            self._flash("rename")
            return

        if zone == "vault":
            f = next((p for p in paths if os.path.isfile(p)), None)
            if not f:
                self._status("这里要拖一个压缩包文件（zip/rar/7z），文件夹不行", "warn")
                return
            self.var_vtest.set(f.replace("/", os.sep))
            self.lbl_ptest.configure(text="", foreground=MUTED)
            self._status("已选好 %s，点【开始测试】" % os.path.basename(f), "ok")
            self._flash("vault")
            return

        if self.nb._cur is self.tab_vault:
            self._status("把压缩包拖到上面那张「密码库」卡片里，就会填进【测密码】", "warn")
            return
        self._status("把文件拖到「① 载体文件」或「② 要隐藏的内容」里才会生效", "warn")

    # -------------------------------------------------- 主题
    def set_theme(self, mode, persist=True):
        """切换主题：dark / light / auto，并把已经建好的控件全部重新上色"""
        global THEME_MODE
        if mode not in THEME_NAMES:
            mode = "auto"
        THEME_MODE = mode
        set_palette(resolve_theme(mode))
        self._theme_name = current_palette_name()

        self.configure(bg=BG)
        try:
            _apply_theme(self)
        except Exception:
            pass
        recolor_tree(self)
        try:
            self.theme_switch.set_mode(mode)
        except Exception:
            pass
        try:
            self.nb.select(self.nb._cur)     # 侧栏选中态用的是全局色，重新刷一次
        except Exception:
            pass

        eff = "浅色" if self._theme_name == "light" else "深色"
        self._status("主题：%s" % THEME_NAMES[mode] if mode != "auto"
                     else "主题：跟随系统（当前%s）" % eff, "info")
        if persist:
            cfg = load_settings()
            cfg["theme"] = mode
            save_settings(cfg)

    def _tick_theme(self):
        try:
            if THEME_MODE == "auto" and resolve_theme("auto") != self._theme_name:
                self.set_theme("auto", persist=False)
        except Exception:
            pass
        try:
            self.after(3000, self._tick_theme)
        except Exception:
            pass

    def _wheel_route(self, event):
        """鼠标滚轮：文本/列表/表格自己滚，其余交给当前页面的滚动容器"""
        try:
            w = self.winfo_containing(event.x_root, event.y_root)
        except Exception:
            return
        while w is not None:
            if isinstance(w, ScrollPage):
                if w._shown:
                    w.wheel(event)
                return
            try:
                if w.winfo_class() in ("Text", "Listbox", "Treeview", "TCombobox"):
                    return
            except Exception:
                return
            w = getattr(w, "master", None)

    # -------------------------------------------------- 外壳（顶栏 / 侧栏 / 状态栏）
    def _build_shell(self):
        top = tk.Frame(self, bg=NAV, height=S(66))
        top.pack(fill="x")
        top.pack_propagate(False)

        # 品牌方块：让顶栏左边有块实心的分量，比纯文字标题更像成品
        logo = tk.Frame(top, bg=ACCENT, width=S(30), height=S(30))
        logo.pack(side="left", padx=(S(22), S(12)))
        logo.pack_propagate(False)
        tk.Label(logo, text="伪", bg=ACCENT, fg=ON_ACCENT,
                 font=(FONT, 13, "bold")).pack(fill="both", expand=True)

        tk.Label(top, text="文件伪装器", bg=NAV, fg=FG,
                 font=(FONT, 15, "bold")).pack(side="left", padx=(0, S(10)))
        tk.Label(top, text="FILE  DISGUISER", bg=NAV, fg=MUTED2,
                 font=("Segoe UI", 8)).pack(side="left", pady=(S(10), 0))
        tk.Label(top, text="v" + APP_VERSION, bg=CARD2, fg=FG2,
                 font=("Segoe UI", 8), padx=S(9), pady=S(2)).pack(
            side="right", padx=S(22))
        self.theme_switch = ThemeSwitch(top, on_change=self.set_theme)
        self.theme_switch.pack(side="right", padx=(0, S(4)), pady=S(2))
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # 状态栏（左侧一个语义色小圆点 + 文字）
        bar = tk.Frame(self, bg=NAV, height=S(30))
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        tk.Frame(self, bg=BORDER, height=1).pack(side="bottom", fill="x")
        self.lbl_status_dot = tk.Label(bar, text="●", bg=NAV, fg=MUTED,
                                       font=(FONT, 7))
        self.lbl_status_dot.pack(side="left", padx=(S(20), S(5)))
        self.lbl_status = tk.Label(bar, text="就绪", bg=NAV, fg=MUTED,
                                   font=(FONT, 9))
        self.lbl_status.pack(side="left")
        # 3.3：有新版本时在这里显示「有新版本 vX.Y，点此下载」（平时空着）
        self.lbl_update = tk.Label(bar, text="", bg=NAV, fg=ACCENT,
                                   font=(FONT, 9), cursor="hand2")
        self.lbl_update.pack(side="left", padx=(S(14), 0))
        self.lbl_update.bind("<Button-1>", self._open_update)
        # 3.5：最近一次查到的 Release 信息（fetch_latest_release 的结果）；None = 还没查到/失败
        self._rel = None
        self._updating = False          # 正在下载/替换（防重复点）
        self.lbl_status_r = tk.Label(bar, text="", bg=NAV, fg=MUTED2,
                                     font=(FONT, 8))
        self.lbl_status_r.pack(side="right", padx=S(20))

        # 主体：左侧导航 + 右侧页面
        mid = tk.Frame(self, bg=BG)
        mid.pack(fill="both", expand=True)

        self.nb = SideNav(mid)
        self.nb.pack(side="left", fill="y")
        tk.Frame(mid, bg=BORDER, width=1).pack(side="left", fill="y")

        host = tk.Frame(mid, bg=BG)
        host.pack(side="left", fill="both", expand=True)
        area = tk.Frame(host, bg=BG)
        area.pack(fill="both", expand=True, padx=S(20), pady=S(16))
        area.grid_rowconfigure(0, weight=1)
        area.grid_columnconfigure(0, weight=1)
        self.page_area = area

        self.tab_pack = ScrollPage(area)
        self.tab_unpack = ScrollPage(area)
        self.tab_rename = ScrollPage(area)
        self.tab_vault = ScrollPage(area)
        self.tab_github = ScrollPage(area)      # 3.5：GitHub 链接 + 软件更新
        self.tab_help = ScrollPage(area)
        for pg in (self.tab_pack, self.tab_unpack, self.tab_rename,
                   self.tab_vault, self.tab_github, self.tab_help):
            pg.grid(row=0, column=0, sticky="nsew")

        self.nb.add(self.tab_pack, "伪装")
        self.nb.add(self.tab_unpack, "还原")
        self.nb.add(self.tab_rename, "批量改名")
        self.nb.add(self.tab_vault, "常用密码")
        self.nb.add(self.tab_github, "GitHub 与更新")
        self.nb.add(self.tab_help, "帮助与说明")

        # 侧栏底部：内置组件状态（小标题 + 圆点 + 名称状态）
        foot = tk.Frame(self.nb, bg=NAV)
        foot.pack(side="bottom", fill="x", padx=S(16), pady=S(14))
        tk.Frame(foot, bg=BORDER, height=1).pack(fill="x", pady=(0, S(8)))
        tk.Label(foot, text="内置组件", bg=NAV, fg=MUTED2, font=(FONT, 7),
                 anchor="w").pack(fill="x")
        self.lbl_tool_7z = self._tool_line(foot)
        self.lbl_tool_rar = self._tool_line(foot)

    def _tool_line(self, parent):
        """侧栏底部的一行组件状态：圆点 + 文字，返回 (圆点, 文字) 便于改色"""
        row = tk.Frame(parent, bg=NAV)
        row.pack(fill="x", pady=(S(4), 0))
        dot = tk.Label(row, text="●", bg=NAV, fg=MUTED2, font=(FONT, 7))
        dot.pack(side="left", padx=(0, S(5)))
        lbl = tk.Label(row, text="", bg=NAV, fg=MUTED, font=(FONT, 8), anchor="w")
        lbl.pack(side="left")
        return dot, lbl

    def _refresh_tools_badge(self):
        seven = bool(find_7z())
        rar = bool(find_unrar())
        # 说明：随包带的是 RARLAB 官方的 UnRAR（WinRAR 自带的那个解压命令行，只解不压），
        # 不是 WinRAR 本体 —— 本体是收费软件，不能随程序分发。这里写「RAR 解压」更准确。
        for pair, ok, name in ((self.lbl_tool_7z, seven, "7-Zip"),
                               (self.lbl_tool_rar, rar, "RAR 解压")):
            dot, lbl = pair
            try:
                dot.configure(fg=(OK if ok else WARN))
                lbl.configure(text="%s %s" % (name, "内置" if ok else "缺失"),
                              fg=(MUTED if ok else WARN))
            except Exception:
                pass
        try:
            # 3.1：密码存进 exe 尾缀区，旁边不再生成 passwords.dat
            _src = vault_source()
            if _src == "self":
                _vt = "密码库 · 已存进软件（%d 条）" % len(vault_load())
            elif _src == "file":
                _vt = "密码库 · %s" % os.path.basename(vault_path())
            else:
                _bn = len(builtin_vault_items())
                _vt = ("密码库 · 软件内置 %d 条" % _bn) if _bn else "密码库 · 空"
            self.lbl_status_r.configure(text=_vt)
        except Exception:
            pass

    def _status(self, msg, level="info"):
        """状态栏提示。level 只影响左边小圆点和文字的颜色，不影响文案。"""
        col = globals().get(self._STATUS_ROLES.get(level, "MUTED"), MUTED)
        try:
            self.lbl_status.configure(text=msg, fg=col)
        except Exception:
            pass
        try:
            self.lbl_status_dot.configure(fg=col)
        except Exception:
            pass

    # -------------------------------------------------- 3.5 新版本提示 / 软件更新
    def _open_update(self, e=None):
        """状态栏的「有新版本」点一下 → 跳到「GitHub 与更新」页"""
        try:
            self.nb.select(self.tab_github)
        except Exception:
            pass

    def _start_update_check(self):
        """启动 1.5 秒后后台查一次最新 Release（离线/失败静默）。"""
        if os.environ.get("FD_SKIP_UPDATE"):
            return

        def work():
            try:
                rel = fetch_latest_release()
                if rel:
                    self.q.put(("update", rel))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def check_update_clicked(self):
        """【检查更新】：手动查一次 GitHub（失败给提示，不弹窗）。"""
        if self._updating:
            return
        try:
            self.btn_up_check.configure(state="disabled")
            self.lbl_up_state.configure(text="正在连接 GitHub 检查最新版本…")
        except Exception:
            pass
        self._status("正在检查更新…", "busy")

        def work():
            try:
                rel = fetch_latest_release(timeout=6.0)
            except Exception:
                rel = None
            self.q.put(("update_check", rel))

        threading.Thread(target=work, daemon=True).start()

    def _apply_update_info(self, rel, manual=False):
        """拿到 Release 信息后刷新页面控件与状态栏（auto / 手动共用）。"""
        if not isinstance(rel, dict) or not rel.get("tag"):
            if manual:
                self._check_update_failed()
            return
        self._rel = rel
        tag = rel.get("tag") or ""
        newer = version_newer(tag, APP_VERSION)
        asset = rel.get("asset") or None
        frozen = bool(_self_exe_path())
        try:
            self.lbl_up_latest.configure(text="最新版本：%s" % tag)
            if asset:
                self.var_up_url.set(asset["url"])
                self.lbl_up_asset.configure(
                    text="下载附件（GitHub 直链）：%s　%s" % (
                        asset["name"], human_size(asset.get("size") or 0)))
            else:
                self.var_up_url.set(rel.get("html_url") or GITHUB_RELEASES_URL)
                self.lbl_up_asset.configure(
                    text="这个版本没有可下载的 exe 附件，请点【打开发布页】手动下载")
            if newer:
                self.lbl_up_state.configure(
                    text="发现新版本 %s（当前 v%s）。点【下载并更新】从 GitHub 直接下载%s。"
                         % (tag, APP_VERSION,
                            "，替换后自动重启（保留软件内密码库）" if frozen
                            else "；源码运行只下载到临时目录、不替换自身"))
                self.lbl_update.configure(text="有新版本 %s，点此更新" % tag)
                self._status("发现新版本 %s" % tag, "ok")
            else:
                self.lbl_up_state.configure(
                    text=("已是最新版本（v%s）。" % APP_VERSION) if manual
                    else "当前 v%s 已是最新（GitHub 最新 %s）。" % (APP_VERSION, tag))
                self.lbl_update.configure(text="")
                if manual:
                    self._status("已是最新版本", "ok")
        except Exception:
            pass
        self._refresh_update_buttons()

    def _check_update_failed(self):
        try:
            self.lbl_up_state.configure(
                text="检查失败：连不上 GitHub（网络或代理问题）。稍后再试，或点【打开发布页】手动下载。")
        except Exception:
            pass
        self._status("检查更新失败（连不上 GitHub）", "warn")
        self._refresh_update_buttons()

    def _refresh_update_buttons(self):
        rel = self._rel or {}
        asset = rel.get("asset") or {}
        newer = bool(rel.get("tag")) and version_newer(rel.get("tag"), APP_VERSION)
        busy = self._updating
        try:
            self.btn_up_check.configure(state=("disabled" if busy else "normal"))
            can = (not busy) and newer and bool(asset.get("url"))
            self.btn_up_go.configure(state=("normal" if can else "disabled"))
            self.pb_up.configure(style=("TProgressbar" if busy else "Idle.TProgressbar"))
        except Exception:
            pass

    def _copy_url(self, url, what="链接"):
        url = (url or "").strip()
        if not url:
            return
        ok = False
        try:
            ok = bool(set_clipboard_text(url))
        except Exception:
            ok = False
        self._status(("已复制%s到剪贴板" if ok else "复制失败") % what,
                     "ok" if ok else "warn")

    def _copy_update_url(self):
        self._copy_url(self.var_up_url.get(), "下载链接")

    def start_update(self):
        """【下载并更新】：从 GitHub Release 附件直链下载新 exe → 校验 → 替换自身 → 重启。"""
        if self._updating:
            return
        rel = self._rel or {}
        tag = rel.get("tag") or ""
        asset = rel.get("asset") or {}
        if not tag or not version_newer(tag, APP_VERSION):
            messagebox.showinfo(APP_NAME, "当前已经是最新版本（v%s）。" % APP_VERSION)
            return
        if not asset.get("url"):
            open_url(rel.get("html_url") or GITHUB_RELEASES_URL)
            return
        exe = _self_exe_path()
        msg = ("从 GitHub 下载并更新到 %s？\n\n当前版本：v%s\n新版本：%s\n下载文件：%s（%s）\n下载链接：%s\n\n"
               % (tag, APP_VERSION, tag, asset.get("name") or "",
                  human_size(asset.get("size") or 0), asset["url"]))
        if exe:
            msg += "更新包会保留软件里已存的密码库（写在新 exe 尾部），替换完成后自动重新打开。"
        else:
            msg += "当前是源码运行模式：只下载到临时目录，不会替换自身。"
        if not messagebox.askyesno(APP_NAME, msg):
            return
        dest = (exe + ".update.dl") if exe else os.path.join(
            tempfile.gettempdir(), asset.get("name") or "FileDisguiser-update.exe")
        self._updating = True
        self._refresh_update_buttons()
        self.pb_up["value"] = 0
        self.lbl_up_state.configure(text="正在从 GitHub 下载 %s …" % (asset.get("name") or ""))
        self._status("正在下载新版本…", "busy")
        url = asset["url"]
        expect = int(asset.get("size") or 0)

        def work():
            try:
                n = download_release_asset(
                    url, dest, timeout=30.0, expect_size=expect,
                    progress=lambda d, t: self.q.put(("update_prog", d, t)),
                    cancel=lambda: not self._updating)
                self.q.put(("update_dl_done", rel, dest, n))
            except Exception as e:
                self.q.put(("update_dl_fail", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _finish_update_download(self, rel, dl, n):
        """下载完成：校验 + 接上自存密码库尾缀 → 交给助手替换并重启。"""
        global _pending_self_items
        exe = _self_exe_path()
        if not exe:
            self._updating = False
            self.pb_up["value"] = 100
            self.lbl_up_state.configure(text="已下载到：%s（源码运行模式，不替换自身）" % dl)
            self._status("新版本已下载", "ok")
            self._refresh_update_buttons()
            try:
                messagebox.showinfo(APP_NAME, "新版本 exe 已下载到：\n%s\n\n"
                                    "当前是源码运行模式，不会替换自身。" % dl)
            except Exception:
                pass
            return
        old_items = (_pending_self_items if _pending_self_items is not None
                     else _read_self_vault())
        tmp = _self_tmp_path(exe)
        ok, msg, _carried = prepare_update_tmp(dl, tmp, old_items)
        try:
            if os.path.isfile(dl):
                os.remove(dl)
        except Exception:
            pass
        if not ok:
            self._update_failed(msg)
            return
        launched = _self_commit_pending(tmp, _journal_path(), pid=os.getpid(), restart=True)
        if not launched:
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            self._update_failed("没能启动更新助手（exe 所在目录可能不可写，或缺少 selfcommit_helper.ps1）")
            return
        _pending_self_items = None      # 已写进 tmp 尾部，退出时别再提交一次
        self._updating = False
        self.pb_up["value"] = 100
        self.lbl_up_state.configure(text="下载完成（%s）。%s，正在替换并重启…" % (human_size(n), msg))
        self._status("更新已就绪，程序马上重启…", "ok")
        self.after(400, self._quit_for_update)

    def _update_failed(self, msg):
        self._updating = False
        try:
            self.pb_up["value"] = 0
            self.lbl_up_state.configure(text="更新失败：%s" % msg)
        except Exception:
            pass
        self._status("更新失败", "err")
        self._refresh_update_buttons()
        exe = _self_exe_path()
        if exe:
            for suf in (".update.dl", ".update.dl.part"):
                p = exe + suf
                try:
                    if os.path.isfile(p):
                        os.remove(p)
                except Exception:
                    pass
        try:
            messagebox.showerror(APP_NAME, "更新失败：%s\n\n可以点【打开发布页】手动下载新的 exe 覆盖本程序。" % msg)
        except Exception:
            pass

    def _quit_for_update(self):
        """替换助手已拉起：关掉主窗口结束本进程，助手等进程退出后替换并重启。"""
        try:
            self.destroy()
        except Exception:
            pass

    def _fit_window(self):
        """按内容实际所需尺寸调整窗口，并居中（不超过屏幕可用高度）"""
        self.update_idletasks()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        avail_h = sh - S(90)
        if h < S(800):
            h = S(800)
        if h > S(900):
            h = S(900)
        if h > avail_h:
            h = avail_h
        if w < S(1120):
            w = S(1120)
        if w > S(1240):
            w = S(1240)
        if w > sw - S(40):
            w = sw - S(40)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self.minsize(min(w, S(960)), min(h, S(600)))

    # -------------------------------------------------- 高分屏适配
    def _rescale_ui(self, widget):
        """按屏幕缩放把已布局控件的像素级内边距和文本框内边距放大"""
        for w in widget.winfo_children():
            try:
                mgr = w.winfo_manager()
                if mgr == "pack":
                    pi = w.pack_info()
                    w.pack_configure(padx=S(int(float(pi.get("padx") or 0))),
                                     pady=S(int(float(pi.get("pady") or 0))))
                elif mgr == "grid":
                    gi = w.grid_info()
                    w.grid_configure(padx=S(int(float(gi.get("padx") or 0))),
                                     pady=S(int(float(gi.get("pady") or 0))))
                if w.winfo_class() in ("Text", "Listbox"):
                    w.configure(padx=S(10), pady=S(8))
            except Exception:
                pass
            self._rescale_ui(w)

    # -------------------------------------------------- 通用组件
    def _page_head(self, parent, title, desc=""):
        """页面标题行：粗标题 + 「· 一句话说明」，只占一行，不挤卡片预算"""
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x", pady=(0, S(8)))
        tk.Label(head, text=title, bg=BG, fg=FG,
                 font=(FONT, 13, "bold")).pack(side="left")
        if desc:
            tk.Label(head, text="·  " + desc, bg=BG, fg=MUTED,
                     font=(FONT, 9)).pack(side="left", padx=(S(9), 0),
                                            pady=(S(3), 0))
        return head

    @staticmethod
    def _prep_tree(tree):
        """给表格加上斑马纹用的 tag（换主题时 recolor_widget 会跟着刷）"""
        try:
            tree.tag_configure("odd", background=CARD2)
        except Exception:
            pass
        return tree

    @staticmethod
    def _tree_insert(tree, values, tags=()):
        """插一行，自动按奇偶加斑马纹；tags 传现有的状态色 tag 一起用"""
        odd = ("odd",) if len(tree.get_children()) % 2 else ()
        return tree.insert("", "end", values=values, tags=odd + tuple(tags))

    def _card(self, parent, title=None, hint=None):
        """统一风格的卡片：细边框 + 紧凑内边距（3.4 起 12px）+ 标题行"""
        outer = tk.Frame(parent, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BORDER,
                         bd=0)
        # 3.4：内边距 16→12、标题下边距 12→8、卡片间距 12→10，给改名/密码页腾出
        # 一屏余量（5 个页面一起受益，不用再靠"差几像素"硬撑）。
        outer.pack(fill="x", pady=(0, S(10)))
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="x", padx=S(18), pady=S(12))
        if title:
            head = ttk.Frame(inner, style="Card.TFrame")
            head.pack(fill="x", pady=(0, S(8)))
            # 标题前一条 3px 强调竖条，跟侧栏选中的那条保持一致
            tk.Frame(head, bg=ACCENT, width=S(3), height=S(13)).pack(
                side="left", padx=(0, S(9)))
            ttk.Label(head, text=title, style="Head.TLabel").pack(side="left")
            if hint:
                ttk.Label(head, text=hint, style="MutedCard.TLabel").pack(side="right")
        return inner

    def _log_widget(self, parent, height=7):
        wrap = tk.Frame(parent, bg=INPUT_BG, highlightthickness=1,
                        highlightbackground=BORDER, bd=0)
        wrap.pack(fill="both", expand=True, pady=(S(2), 0))
        txt = tk.Text(wrap, height=height, bg=INPUT_BG, fg=FG2, insertbackground=FG,
                      relief="flat", wrap="word", font=("Consolas", 9),
                      padx=S(14), pady=S(10), bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(S(2), S(2)), pady=S(2))
        txt.pack(side="left", fill="both", expand=True, padx=(S(2), 0), pady=S(2))
        txt.tag_configure("ok", foreground=OK)
        txt.tag_configure("warn", foreground=WARN)
        txt.tag_configure("err", foreground=ERR)
        txt.tag_configure("muted", foreground=MUTED2)
        txt.tag_configure("hint", foreground=MUTED2)
        txt.insert("end", LOG_HINT + "\n", "hint")     # 空状态占位
        return txt

    @staticmethod
    def _write(txt, msg, tag=None):
        try:
            if txt.get("1.0", "end").strip() == LOG_HINT:
                txt.delete("1.0", "end")
        except Exception:
            pass
        ts = time.strftime("%H:%M:%S ")
        txt.insert("end", ts, "muted")
        txt.insert("end", msg + "\n", tag or ())
        txt.see("end")

    # -------------------------------------------------- 伪装页
    def _build_pack_tab(self):
        t = self.tab_pack.inner
        self._page_head(t, "伪装", "把要藏的东西塞进视频/图片，双击照样能播")

        # 左右两栏：左 = 素材，右 = 设置；动作按钮留在下方首屏可见
        cols = tk.Frame(t, bg=BG)
        cols.pack(fill="x")
        cols.columnconfigure(0, weight=1, uniform="packcol")
        cols.columnconfigure(1, weight=1, uniform="packcol")
        left = tk.Frame(cols, bg=BG)
        right = tk.Frame(cols, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, S(7)))
        right.grid(row=0, column=1, sticky="nsew", padx=(S(7), 0))

        # 载体
        c = self._card(left, "① 载体文件", hint="MP4 最稳")
        self.drop_zones["carrier"] = c
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.var_carrier = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_carrier)
        e.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览", style="Ghost.TButton",
                   command=self.pick_carrier).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="清空", style="Ghost.TButton",
                   command=lambda: self.set_carrier("")).pack(side="left", padx=(6, 0))
        self.lbl_carrier_info = ttk.Label(c, text="推荐 MP4 做载体，兼容性最好；JPG/PNG 也可。",
                                          style="MutedCard.TLabel")
        self.lbl_carrier_info.pack(anchor="w", pady=(6, 0))
        self.var_carrier.trace_add("write", lambda *_: self._carrier_changed())

        # 内容
        c = self._card(left, "② 要隐藏的内容")
        self.drop_zones["payload"] = c
        box = ttk.Frame(c, style="Card.TFrame")
        box.pack(fill="both", expand=True)
        lbw = ttk.Frame(box, style="Card.TFrame")
        lbw.pack(side="left", fill="both", expand=True)
        self.lst = tk.Listbox(lbw, height=4, bg=INPUT_BG, fg=FG2, selectbackground=SEL_BG,
                              selectforeground=FG, relief="flat", highlightthickness=1,
                              highlightbackground=BORDER2, activestyle="none",
                              font=("Microsoft YaHei UI", 9))
        self.lst.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(lbw, orient="vertical", command=self.lst.yview)
        self.lst.configure(yscrollcommand=sb.set)
        sb.pack(side="left", fill="y")
        btns = ttk.Frame(box, style="Card.TFrame")
        btns.pack(side="left", fill="y", padx=(8, 0))
        for txt, fn in [("添加文件", self.add_files), ("添加文件夹", self.add_folder),
                        ("移除选中", self.remove_selected), ("全部清空", self.clear_payload)]:
            ttk.Button(btns, text=txt, style="Ghost.TButton",
                       command=fn).pack(fill="x", pady=2)
        self.lbl_payload = ttk.Label(
            c, text="还没有内容：把文件/文件夹直接拖到这张卡片上，或点右侧【添加文件】",
            style="MutedCard.TLabel")
        self.lbl_payload.pack(anchor="w", pady=(6, 0))

        # 加密
        c = self._card(right, "③ 压缩与加密")
        r1 = ttk.Frame(c, style="Card.TFrame")
        r1.pack(fill="x")
        ttk.Label(r1, text="加密方式", style="Card.TLabel").pack(side="left")
        self.var_enc = tk.StringVar(value="不加密")
        cb = ttk.Combobox(r1, textvariable=self.var_enc, state="readonly", width=24,
                          values=["不加密", "标准加密 ZipCrypto（兼容好）", "AES-256（更安全）"])
        cb.pack(side="left", fill="x", expand=True, padx=(8, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self._enc_changed())

        r2 = ttk.Frame(c, style="Card.TFrame")
        r2.pack(fill="x", pady=(8, 0))
        ttk.Label(r2, text="密码　", style="Card.TLabel").pack(side="left")
        self.var_pwd = tk.StringVar()
        self.ent_pwd = ttk.Entry(r2, textvariable=self.var_pwd, width=18, show="*")
        self.ent_pwd.pack(side="left", fill="x", expand=True, padx=(8, 6))
        self.var_show = tk.BooleanVar(value=False)
        ttk.Checkbutton(r2, text="显示", variable=self.var_show,
                        command=lambda: self.ent_pwd.configure(
                            show="" if self.var_show.get() else "*")).pack(side="left")

        r3 = ttk.Frame(c, style="Card.TFrame")
        r3.pack(fill="x", pady=(8, 0))
        ttk.Button(r3, text="从密码库选择", style="Ghost.TButton",
                   command=lambda: self.vault_pick(self.var_pwd)).pack(side="left")
        ttk.Button(r3, text="存入密码库", style="Ghost.TButton",
                   command=lambda: self.vault_store(self.var_pwd.get())).pack(side="left", padx=(6, 0))

        self.lbl_7z = ttk.Label(c, text="", style="MutedCard.TLabel")
        self.lbl_7z.pack(anchor="w", pady=(6, 0))
        self._enc_changed()
        self._check_7z()

        # 输出
        c = self._card(right, "④ 输出文件")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.var_out = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_out).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="另存为", style="Ghost.TButton",
                   command=self.pick_out).pack(side="left", padx=(6, 0))

        # 动作（放在两栏下面，保证首屏可见）
        act = tk.Frame(t, bg=BG)
        act.pack(fill="x", pady=(S(2), S(10)))
        self.btn_go = ttk.Button(act, text="开始伪装", style="Accent.TButton",
                                 command=self.start_pack)
        self.btn_go.pack(side="left")
        ttk.Button(act, text="打开输出目录", style="Ghost.TButton",
                   command=self.open_out_dir).pack(side="left", padx=6)
        ttk.Button(act, text="清空日志", style="Ghost.TButton",
                   command=lambda: self.txt_pack.delete("1.0", "end")).pack(side="left")
        self.pb_pack = ttk.Progressbar(t, mode="determinate", maximum=100,
                                       style="Idle.TProgressbar")
        self.pb_pack.pack(fill="x", pady=(0, S(8)))
        self.txt_pack = self._log_widget(t, height=6)

    # -------------------------------------------------- 还原页
    def _build_unpack_tab(self):
        t = self.tab_unpack.inner
        self._page_head(t, "还原", "自动找出藏在文件尾部的压缩包，一键解压（自动试密码、含内层包/分卷）")

        c = self._card(t, "① 选择伪装文件")
        self.drop_zones["unpack"] = c
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.var_dis = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_dis).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览", style="Ghost.TButton",
                   command=self.pick_disguised).pack(side="left", padx=(6, 0))
        self.var_dis.trace_add("write", lambda *_: self.auto_detect())

        c = self._card(t, "② 检测结果（双击某一行可选中）")
        cols = ("kind", "start", "size", "note")
        self.tree = self._prep_tree(ttk.Treeview(c, columns=cols, show="headings", height=3))
        for k, txt, w in [("kind", "格式", 70), ("start", "起始偏移", 110),
                          ("size", "数据大小", 100), ("note", "说明", 460)]:
            self.tree.heading(k, text=txt)
            self.tree.column(k, width=w, anchor="w")
        self.tree.pack(fill="x")
        self.tree.bind("<Double-1>", lambda e: self._use_selected())

        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="重新检测", style="Ghost.TButton",
                   command=self.auto_detect).pack(side="left")
        ttk.Label(row, text="密码", style="Card.TLabel").pack(side="left", padx=(16, 6))
        self.var_pwd2 = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_pwd2, width=22, show="*").pack(side="left")
        ttk.Button(row, text="从密码库选", style="Ghost.TButton",
                   command=lambda: self.vault_pick(self.var_pwd2)).pack(side="left", padx=(10, 0))
        ttk.Button(row, text="填入 WinRAR", style="Ghost.TButton",
                   command=self.vault_deliver).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="存入密码库", style="Ghost.TButton",
                   command=lambda: self.vault_store(self.var_pwd2.get())).pack(side="left", padx=(6, 0))

        c = self._card(t, "③ 还原")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.btn_extract = ttk.Button(row, text="提取为压缩包", style="Ghost.TButton",
                                      command=self.do_extract_file)
        self.btn_extract.pack(side="left")
        self.btn_unzip = ttk.Button(row, text="一键解压（自动试密码）", style="Accent.TButton",
                                    command=self.do_extract_dir)
        self.btn_unzip.pack(side="left", padx=6)
        self.var_extract_out = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_extract_out).pack(side="left", fill="x",
                                                              expand=True, padx=(6, 0))
        ttk.Button(row, text="另存为", style="Ghost.TButton",
                   command=self.pick_extract_out).pack(side="left", padx=(6, 0))

        self.pb_unpack = ttk.Progressbar(t, mode="determinate", maximum=100,
                                         style="Idle.TProgressbar")
        self.pb_unpack.pack(fill="x", pady=(0, S(8)))
        self.txt_unpack = self._log_widget(t, height=4)

    # -------------------------------------------------- 批量改名页
    def _build_rename_tab(self):
        t = self.tab_rename.inner
        self._page_head(t, "批量改名", "先删掉不要的字、再统一后缀，改完还能撤销")
        self.rn_files = []          # 待改名的绝对路径
        self.rn_words = []          # 要删掉的文字（多条规则）
        self.rn_plan = []           # 当前预览计划
        self.rn_undo_pairs = []     # 最近一次成功改名的 [(旧, 新)]

        # 左右两栏：左 = 选文件，右 = 规则
        cols = tk.Frame(t, bg=BG)
        cols.pack(fill="x")
        cols.columnconfigure(0, weight=1, uniform="rncol")
        cols.columnconfigure(1, weight=1, uniform="rncol")
        left = tk.Frame(cols, bg=BG)
        right = tk.Frame(cols, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, S(7)))
        right.grid(row=0, column=1, sticky="nsew", padx=(S(7), 0))

        # ① 选文件（3.4 重排：文件计数从卡片底部挪到标题右侧，底部那行整个省掉）
        c = self._card(left, "① 选择要改名的文件", hint="还没有选文件")
        self.lbl_rn_files = c.winfo_children()[0].winfo_children()[-1]
        self.drop_zones["rename"] = c
        box = ttk.Frame(c, style="Card.TFrame")
        box.pack(fill="x")
        wrap = ttk.Frame(box, style="Card.TFrame")
        wrap.pack(side="left", fill="both", expand=True)
        cols_ = ("no", "old", "dir")
        self.rn_tree = self._prep_tree(ttk.Treeview(wrap, columns=cols_, show="headings",
                                                    height=4, selectmode="extended"))
        for k, txt, w in [("no", "#", 34), ("old", "文件名", 178),
                          ("dir", "所在文件夹", 150)]:
            self.rn_tree.heading(k, text=txt)
            self.rn_tree.column(k, width=w, anchor="w", stretch=(k != "no"))
        self.rn_tree.pack(side="left", fill="both", expand=True)
        rsb = ttk.Scrollbar(wrap, orient="vertical", command=self.rn_tree.yview)
        self.rn_tree.configure(yscrollcommand=rsb.set)
        rsb.pack(side="right", fill="y", padx=(S(6), 0))

        btns = ttk.Frame(box, style="Card.TFrame")
        btns.pack(side="left", fill="y", padx=(S(8), 0))
        for txt, fn in [("添加文件", self.rn_add_files), ("添加文件夹", self.rn_add_folder),
                        ("移除选中", self.rn_remove), ("全部清空", self.rn_clear)]:
            ttk.Button(btns, text=txt, style="Ghost.TButton",
                       command=fn).pack(fill="x", pady=S(2))
        self.var_rn_sub = tk.BooleanVar(value=True)
        ttk.Checkbutton(btns, text="含子文件夹", variable=self.var_rn_sub).pack(
            fill="x", pady=(S(4), 0))

        # ② 规则
        c = self._card(right, "② 规则", hint="两条都留空就不改")
        r1 = ttk.Frame(c, style="Card.TFrame")
        r1.pack(fill="x")
        ttk.Label(r1, text="统一后缀", style="Card.TLabel").pack(side="left")
        self.var_rn_ext = tk.StringVar(value="不改")
        cb = ttk.Combobox(r1, textvariable=self.var_rn_ext, width=12, values=RENAME_EXTS)
        cb.pack(side="left", padx=(S(8), S(6)))
        cb.bind("<<ComboboxSelected>>", lambda e: self.rn_refresh_plan())
        cb.bind("<KeyRelease>", lambda e: self.rn_refresh_plan())
        ttk.Label(r1, text="也可直接手打", style="MutedCard.TLabel").pack(side="left")

        r1b = ttk.Frame(c, style="Card.TFrame")
        r1b.pack(fill="x", pady=(S(6), 0))
        self.var_rn_nameonly = tk.BooleanVar(value=False)
        ttk.Checkbutton(r1b, text="只改主文件名，不动后缀", variable=self.var_rn_nameonly,
                        command=self.rn_refresh_plan).pack(side="left")
        self.var_rn_autoidx = tk.BooleanVar(value=True)
        ttk.Checkbutton(r1b, text="重名自动加序号", variable=self.var_rn_autoidx,
                        command=self.rn_refresh_plan).pack(side="left", padx=(S(12), 0))

        r2 = ttk.Frame(c, style="Card.TFrame")
        r2.pack(fill="x", pady=(S(10), 0))
        ttk.Label(r2, text="删除文字", style="Card.TLabel").pack(side="left")
        self.var_rn_word = tk.StringVar()
        ent_word = ttk.Entry(r2, textvariable=self.var_rn_word, width=12)
        ent_word.pack(side="left", fill="x", expand=True, padx=(S(8), S(6)))
        ent_word.bind("<Return>", lambda e: self.rn_add_word())
        ttk.Button(r2, text="添加", style="Ghost.TButton",
                   command=self.rn_add_word).pack(side="left")

        r2b = ttk.Frame(c, style="Card.TFrame")
        r2b.pack(fill="x", pady=(S(6), 0))
        ttk.Button(r2b, text="移除选中", style="Ghost.TButton",
                   command=self.rn_del_word).pack(side="left")
        ttk.Button(r2b, text="清空规则", style="Ghost.TButton",
                   command=self.rn_clear_words).pack(side="left", padx=(S(6), 0))
        self.var_rn_case = tk.BooleanVar(value=False)
        ttk.Checkbutton(r2b, text="区分大小写", variable=self.var_rn_case,
                        command=self.rn_refresh_plan).pack(side="left", padx=(S(12), 0))

        self.rn_wlist = tk.Listbox(c, height=3, bg=INPUT_BG, fg=FG,
                                   selectbackground=SEL_BG, selectforeground=FG,
                                   relief="flat", highlightthickness=1,
                                   highlightbackground=BORDER2, activestyle="none",
                                   font=("Microsoft YaHei UI", 9))
        self.rn_wlist.pack(fill="x", pady=(S(6), 0))

        # ③ 预览
        c = self._card(t, "③ 预览（确认无误再执行，改完还能撤销）")
        pwrap = ttk.Frame(c, style="Card.TFrame")
        pwrap.pack(fill="x")
        cols_ = ("no", "old", "new", "status")
        self.rn_ptree = self._prep_tree(ttk.Treeview(pwrap, columns=cols_,
                                                     show="headings", height=3))
        for k, txt, w in [("no", "#", 42), ("old", "原文件名", 300),
                          ("new", "改后文件名", 300), ("status", "状态", 240)]:
            self.rn_ptree.heading(k, text=txt)
            self.rn_ptree.column(k, width=w, anchor="w")
        self.rn_ptree.pack(side="left", fill="x", expand=True)
        psb = ttk.Scrollbar(pwrap, orient="vertical", command=self.rn_ptree.yview)
        self.rn_ptree.configure(yscrollcommand=psb.set)
        psb.pack(side="right", fill="y", padx=(S(6), 0))
        self.rn_ptree.tag_configure("ok", foreground=OK)
        self.rn_ptree.tag_configure("same", foreground=MUTED)
        self.rn_ptree.tag_configure("bad", foreground=ERR)

        act = tk.Frame(t, bg=BG)
        act.pack(fill="x", pady=(S(0), S(4)))
        self.btn_rn_apply = ttk.Button(act, text="执行改名", style="Accent.TButton",
                                       command=self.rn_apply)
        self.btn_rn_apply.pack(side="left")
        ttk.Button(act, text="刷新预览", style="Ghost.TButton",
                   command=self.rn_refresh_plan).pack(side="left", padx=S(6))
        ttk.Button(act, text="撤销上次", style="Ghost.TButton",
                   command=self.rn_undo_last).pack(side="left")
        ttk.Button(act, text="打开所在文件夹", style="Ghost.TButton",
                   command=self.rn_open_dir).pack(side="left", padx=S(6))
        self.lbl_rn_stat = ttk.Label(act, text="", style="Muted.TLabel")
        self.lbl_rn_stat.pack(side="left", padx=(S(14), 0))

        self.txt_rename = self._log_widget(t, height=3)
        self.rn_refresh_list()

    # ---------------------------------------- 批量改名：文件列表
    def rn_add_files(self):
        fs = filedialog.askopenfilenames(title="选择要改名的文件")
        if fs:
            self._rn_add(list(fs))

    def rn_add_folder(self):
        d = filedialog.askdirectory(title="选择文件夹")
        if not d:
            return
        got = []
        if self.var_rn_sub.get():
            for root, _dirs, files in os.walk(d):
                for f in files:
                    got.append(os.path.join(root, f))
        else:
            for f in os.listdir(d):
                p = os.path.join(d, f)
                if os.path.isfile(p):
                    got.append(p)
        if not got:
            self._write(self.txt_rename, "这个文件夹里没有文件", "warn")
            return
        self._rn_add(got)

    def _rn_add(self, paths):
        have = {os.path.normcase(os.path.abspath(p)) for p in self.rn_files}
        n = 0
        for p in paths:
            try:
                p = os.path.abspath(p)
                k = os.path.normcase(p)
            except Exception:
                continue
            if k in have or not os.path.isfile(p):
                continue
            self.rn_files.append(p)
            have.add(k)
            n += 1
        if n:
            self._write(self.txt_rename, "加入 %d 个文件，共 %d 个" % (n, len(self.rn_files)))
        self.rn_refresh_list()

    def rn_remove(self):
        sel = self.rn_tree.selection()
        if not sel:
            return
        for i in sorted((self.rn_tree.index(x) for x in sel), reverse=True):
            if 0 <= i < len(self.rn_files):
                self.rn_files.pop(i)
        self.rn_refresh_list()

    def rn_clear(self):
        self.rn_files = []
        self.rn_refresh_list()

    def rn_refresh_list(self):
        if not hasattr(self, "rn_tree"):
            return
        self.rn_tree.delete(*self.rn_tree.get_children())
        for i, p in enumerate(self.rn_files, 1):
            self._tree_insert(self.rn_tree,
                              (i, os.path.basename(p), os.path.dirname(p)))
        if self.rn_files:
            self.lbl_rn_files.configure(text="已选 %d 个文件" % len(self.rn_files))
        else:
            self.lbl_rn_files.configure(text="还没有选文件")
        self.rn_refresh_plan()

    # ---------------------------------------- 批量改名：规则
    def rn_add_word(self):
        w = self.var_rn_word.get() or ""
        if not w.strip():
            return
        if w not in self.rn_words:
            self.rn_words.append(w)
        self.var_rn_word.set("")
        self.rn_refresh_words()

    def rn_del_word(self):
        for i in reversed(self.rn_wlist.curselection()):
            if 0 <= i < len(self.rn_words):
                self.rn_words.pop(i)
        self.rn_refresh_words()

    def rn_clear_words(self):
        self.rn_words = []
        self.rn_refresh_words()

    def rn_refresh_words(self):
        self.rn_wlist.delete(0, "end")
        for w in self.rn_words:
            show = w if w.strip() == w else "「%s」" % w.replace(" ", "␠")
            self.rn_wlist.insert("end", "  " + show)
        self.rn_refresh_plan()

    def rn_opts(self):
        return {"words": list(self.rn_words),
                "match_case": bool(self.var_rn_case.get()),
                "name_only": bool(self.var_rn_nameonly.get()),
                "auto_index": bool(self.var_rn_autoidx.get()),
                "ext": self.var_rn_ext.get()}

    # ---------------------------------------- 批量改名：预览与执行
    def rn_refresh_plan(self):
        if not hasattr(self, "rn_ptree"):
            return
        self.rn_plan = rename_plan(self.rn_files, self.rn_opts()) if self.rn_files else []
        self.rn_ptree.delete(*self.rn_ptree.get_children())
        n_ok = 0
        for i, r in enumerate(self.rn_plan, 1):
            if r["status"] == RN_OK:
                n_ok += 1
                tag = "ok"
            elif r["status"] == RN_SAME:
                tag = "same"
            else:
                tag = "bad"
            status = r["status"] + ("：" + r["note"] if r["note"] else "")
            self._tree_insert(self.rn_ptree, (i, r["old"], r["new"], status), (tag,))
        self.lbl_rn_stat.configure(
            text=("可改 %d / 共 %d" % (n_ok, len(self.rn_plan))) if self.rn_plan else "")
        if hasattr(self, "btn_rn_apply"):
            self.btn_rn_apply.configure(state="normal" if n_ok else "disabled")

    def rn_apply(self):
        if not self.rn_plan:
            messagebox.showinfo(APP_NAME, "先选文件，再设置要删的文字或统一后缀")
            return
        todo = [r for r in self.rn_plan if r["status"] == RN_OK]
        if not todo:
            messagebox.showinfo(APP_NAME, "没有任何文件会被改动，看看预览右边的状态说明。")
            return
        if not messagebox.askyesno(APP_NAME,
                                   "要改名 %d 个文件？\n改完可以用【撤销上次】还原。"
                                   % len(todo)):
            return
        try:
            ok, errs = rename_execute(
                self.rn_plan,
                log=lambda m: self._write(self.txt_rename, m, "err"))
        except Exception as e:
            self._write(self.txt_rename, "改名失败：%s" % e, "err")
            return

        if ok:
            self.rn_undo_pairs = ok
            self._write(self.txt_rename, "已改名 %d 个文件" % len(ok), "ok")
            for src, dst in ok[:8]:
                self._write(self.txt_rename, "  %s  ->  %s" % (
                    os.path.basename(src), os.path.basename(dst)), "muted")
            if len(ok) > 8:
                self._write(self.txt_rename, "  ...（其余 %d 个略）" % (len(ok) - 8), "muted")
            mapping = {os.path.normcase(s): d for s, d in ok}
            self.rn_files = [mapping.get(os.path.normcase(p), p) for p in self.rn_files]
        if errs:
            self._write(self.txt_rename, "%d 个失败，原因见上面日志" % len(errs), "err")
        self.rn_refresh_list()

    def rn_undo_last(self):
        if not self.rn_undo_pairs:
            messagebox.showinfo(APP_NAME, "没有可撤销的记录（只记住最近一次成功的改名）")
            return
        n, errs = rename_undo(
            self.rn_undo_pairs,
            log=lambda m: self._write(self.txt_rename, m, "err"))
        self._write(self.txt_rename, "已撤销 %d 个改名" % n, "ok" if n else "warn")
        if errs:
            self._write(self.txt_rename, "%d 个没能还原" % len(errs), "err")
        back = {os.path.normcase(d): s for s, d in self.rn_undo_pairs}
        self.rn_files = [back.get(os.path.normcase(p), p) for p in self.rn_files]
        self.rn_undo_pairs = []
        self.rn_refresh_list()

    def rn_open_dir(self):
        if not self.rn_files:
            return
        sel = self.rn_tree.selection()
        try:
            idx = self.rn_tree.index(sel[0]) if sel else 0
        except Exception:
            idx = 0
        if 0 <= idx < len(self.rn_files):
            try:
                os.startfile(os.path.dirname(self.rn_files[idx]))
            except Exception:
                pass

    # -------------------------------------------------- GitHub 与更新页（3.5）
    def _build_github_tab(self):
        t = self.tab_github.inner
        self._page_head(t, "GitHub 与更新", "更新直接从 GitHub 下载；项目链接也在这里")

        # ① 软件更新
        c = self._card(t, "① 软件更新", hint="当前版本 v" + APP_VERSION)
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="当前版本：v%s" % APP_VERSION, style="Card.TLabel").pack(side="left")
        self.lbl_up_latest = ttk.Label(row, text="最新版本：尚未检查", style="Card.TLabel")
        self.lbl_up_latest.pack(side="left", padx=(S(18), 0))
        self.lbl_up_state = ttk.Label(
            c, text="启动时会自动检查一次；也可以点【检查更新】。",
            style="MutedCard.TLabel")
        self.lbl_up_state.pack(anchor="w", pady=(S(8), 0))
        lrow = ttk.Frame(c, style="Card.TFrame")
        lrow.pack(fill="x", pady=(S(8), 0))
        ttk.Label(lrow, text="下载链接", style="Card.TLabel").pack(side="left")
        self.var_up_url = tk.StringVar(value="（检查更新后显示 GitHub Release 附件直链）")
        ttk.Entry(lrow, textvariable=self.var_up_url, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(S(8), S(6)))
        ttk.Button(lrow, text="复制", style="Ghost.TButton",
                   command=self._copy_update_url).pack(side="left")
        self.lbl_up_asset = ttk.Label(
            c, text="下载链接就是 GitHub Release 附件的地址，不走第三方网盘。",
            style="MutedCard.TLabel")
        self.lbl_up_asset.pack(anchor="w", pady=(S(6), 0))
        brow = ttk.Frame(c, style="Card.TFrame")
        brow.pack(fill="x", pady=(S(10), 0))
        self.btn_up_check = ttk.Button(brow, text="检查更新", style="Ghost.TButton",
                                       command=self.check_update_clicked)
        self.btn_up_check.pack(side="left")
        self.btn_up_go = ttk.Button(brow, text="下载并更新", style="Accent.TButton",
                                    command=self.start_update, state="disabled")
        self.btn_up_go.pack(side="left", padx=(S(8), 0))
        ttk.Button(brow, text="打开发布页", style="Ghost.TButton",
                   command=lambda: open_url((self._rel or {}).get("html_url")
                                            or GITHUB_RELEASES_URL)).pack(side="left", padx=(S(8), 0))
        self.pb_up = ttk.Progressbar(t, mode="determinate", maximum=100,
                                     style="Idle.TProgressbar")
        self.pb_up.pack(fill="x", pady=(0, S(8)))

        # ② GitHub 仓库
        c = self._card(t, "② GitHub 仓库", hint="hxh996633/file-disguiser")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="项目地址", style="Card.TLabel").pack(side="left")
        self.var_github_url = tk.StringVar(value=GITHUB_REPO_URL)
        ttk.Entry(row, textvariable=self.var_github_url, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(S(8), S(6)))
        ttk.Button(row, text="复制", style="Ghost.TButton",
                   command=lambda: self._copy_url(GITHUB_REPO_URL, "GitHub 链接")).pack(side="left")
        brow = ttk.Frame(c, style="Card.TFrame")
        brow.pack(fill="x", pady=(S(10), 0))
        ttk.Button(brow, text="打开 GitHub 仓库", style="Ghost.TButton",
                   command=lambda: open_url(GITHUB_REPO_URL)).pack(side="left")
        ttk.Button(brow, text="Release 发布页", style="Ghost.TButton",
                   command=lambda: open_url(GITHUB_RELEASES_URL)).pack(side="left", padx=(S(8), 0))
        ttk.Button(brow, text="问题反馈 Issues", style="Ghost.TButton",
                   command=lambda: open_url(GITHUB_ISSUES_URL)).pack(side="left", padx=(S(8), 0))
        ttk.Label(c, text="源码、更新日志和历史版本都在 GitHub 上；把链接发给别人，也能直接去 Release 下载。",
                  style="MutedCard.TLabel").pack(anchor="w", pady=(S(8), 0))

    # -------------------------------------------------- 帮助页
    def _build_help_tab(self):
        c = self._card(self.tab_help.inner, "使用说明", hint="建议先读一遍")
        wrap = tk.Frame(c, bg=CARD)
        wrap.pack(fill="both", expand=True)
        txt = tk.Text(wrap, bg=CARD, fg=FG2, relief="flat", wrap="word",
                      font=(FONT, 10), padx=0, pady=0,
                      bd=0, highlightthickness=0, height=26)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        help_text = """{name} v{ver}

【原理】
压缩包数据直接拼接在视频/图片文件末尾：
  · 播放器/看图软件从头解析，读到有效数据就停，忽略尾部多余字节 —— 照常播放显示。
  · ZIP 的中央目录索引（EOCD）在文件末尾，解压软件从尾部倒着找签名 ——
    前面有多少无关数据都不影响。
一段二进制数据，被两个软件各自当成合法文件。

【怎么用】
1. 伪装：选载体（建议 mp4）→ 添加要隐藏的文件/文件夹 → 可选密码 → 开始伪装。
2. 播放验证：生成的伪装文件双击就能正常播放。
3. 还原：把它拖进"还原"页，程序自动定位尾部的压缩包，一键提取或解压。

【直接拖文件进来】
  · 「① 载体文件」和「② 要隐藏的内容」都能从资源管理器直接拖文件/文件夹进去，
    不用点【浏览】。
  · 拖到「①」= 当载体（一次拖多个只取第一个文件；文件夹不行）。
  · 拖到「②」= 加进要隐藏的内容，文件夹会整个加进去，重复的自动跳过。
  · 「还原」页拖文件进去 = 直接选中那个伪装文件；「批量改名」页拖进去 = 加进待改名列表
    （文件夹按「含子文件夹」勾选决定要不要递归）。
  · **「常用密码」页拖一个压缩包进去** = 直接填进下面的【测密码】，拖完点【开始测试】就行。
  · 拖到别处不会有副作用，状态栏会提示该往哪儿拖。

【对方怎么还原（不需要装本软件）】
  · 改后缀：output.mp4 → output.zip，用任意解压软件打开（ZIP 特有优势）。
  · 或用 7-Zip / WinRAR 直接打开 output.mp4，会自动识别尾部结构。
  · 命令行：7z x output.mp4 -o./out

【格式兼容性】
  载体：MP4 最好 > AVI > MKV/MOV（部分播放器会对尾部数据敏感）
        JPG/PNG 尾部附加数据不影响显示，也很好用
  压缩：ZIP 最通用（目录在尾部，是唯一能"改后缀即解压"的格式）
        RAR/7z 签名在头部，拼接后无法改后缀解压，需用 7-Zip 的扫描功能

【批量改名】
  · 用来收拾文件名，两个能力可以单独用，也能一起用（顺序：先删文字，再统一后缀）。
  · **统一后缀**：下拉里挑 mp4 / rar / zip / 7z …，也能直接手打任意后缀
    （打 "mp4" 或 "*.mp4" 都认，不用带点）。适合把伪装文件改回压缩包后缀。
  · **删除文字**：把文件名里不想要的字整批删掉。可以加多条规则，
    例如同时删「删」「.001」「[下载]」，按添加顺序全部删干净。
    默认不区分大小写，需要精确匹配就勾「区分大小写」。
    勾「只改主文件名，不动后缀」，就只处理点号前面的部分。
  · **先看预览再执行**：预览里会写清楚每个文件改成什么、哪些改不了
    （重名冲突 / 名字已被占用 / 没有变化），不会闷着改。
  · 执行后可以点【撤销上次】原样还原（只记最近一次）。
  · 改名的两个阶段：先全部改成临时名，再落成目标名 —— 所以
    A→B、B→C 这种互相占名的批量改名也不会互相踩掉。

【常用密码库】
  · 在「常用密码」页把常用来加密压缩包的密码存下来，起个好记的名字。
  · **双击列表里的任意一行，就复制那一条的密码**（右键也有同样的菜单）。
  · 列表旁有**竖向滚动条**，密码多的时候可以上下滚动。
  · 列表上方有**「全选」**复选框（列表里 Ctrl/Shift 点选多行也能同步它），
    配合【删除】可以一次性删掉选中的多条 —— 全选后点删除就是清空整个密码库。
  · **密码重复了会自动合并（v2.7）**：同一个密码存过好几条时，点【合并重复】就把它们
    并成一条 —— 位置留在最前面那条，复制次数和命中次数**相加**，其它名字写进备注
    「又名：…」，备注去重后拼起来。合并前会先把库备份成 passwords.dat.bak。
  · 新增/编辑时如果密码跟库里某条完全一样，也会直接并进那条（不会再多出一条）；
    保存后如果库里还有重复组，日志会提示「还有 N 组密码重复」。
  · 「复制并导入 WinRAR」：复制的同时，自动把密码填进 WinRAR / 7-Zip 正弹着的
    密码输入框并按下确定。用法是——先在 WinRAR 里打开加密文件让密码框弹出来，
    再回来点这个按钮；没弹出密码框时，它就只帮你复制到剪贴板。
  · **「从 WinRAR 导入」**：把 WinRAR「整理密码」里存着的密码整批读进来。
    点一下就行——程序会自己打开（或复用已打开的）整理密码窗口，逐条读取，
    最后按「取消」关闭，不会改动 WinRAR 的任何设置。WinRAR 里没设标签的记录，
    导入后名称是空的，可以点【编辑】补个名字。
  · 伪装页 / 还原页的密码框旁边也有【从密码库选】和【存入密码库】。
  · 存哪：就是和「文件伪装器.exe」**同一个文件夹**里的 passwords.dat，
    拷走 exe 时把它一起拷走就带着密码走了。
  · **exe 自带一份密码库（3.0）**：打包时会把当时那份 passwords.dat 封进 exe 里
    （叫 passwords.seed.dat）。所以**只拷一个 exe** 到别的电脑，双击运行就能看到
    那几十条密码，一条不少 —— 但**不会**在 exe 旁边生成 passwords.dat，
    只有你真的改了库（新增/编辑/删除/合并/导入/测密码命中）才会写出这个文件。
    删掉 passwords.dat 就等于回到内置那份，程序不会又给你生成一份。
    内置的是**打包那一刻**的快照，之后在旧电脑上改了密码，想让新 exe 也带上，
    就重新跑一次 build_exe.py（它会重新封一份当前库）。
  · 加密：**2.9 起默认不加密**（明文 JSON）。理由很实在 —— 加密的钥匙是挂在
    「那台电脑 + 那个 Windows 账户」上的，文件拷得走、钥匙拷不走，换电脑/换账户
    /重装系统库就打不开了。里面存的是自己常用的解压密码，明文省事得多。
    **exe 里内置那份同样是明文** —— 谁拿到这个 exe 就等于拿到这些密码，
    别把 exe 发给外人。
    真想要加密：在同目录 settings.json 里写 {{"vault_encrypt": true}}（代价就是上面那条）。
    2.7/2.8 存的老库（账户级 / 机器级）新版照样认，下次保存自动转成明文。
  · **库解不开时绝不删、绝不覆盖**（从别的电脑拷过来就是这种情况）：程序照常启动，
    把那份密文改名成 passwords.dat.locked-<时间> 留档，密码库页顶部挂一条醒目提示。
    要拿回里面的密码：在**能打开它的那台电脑**上【导出 JSON】→ 拷过来 →【从 JSON 导入】。
  · 导出功能会生成**明文** JSON，用完记得删；「复制后 60 秒自动清空剪贴板」同理。
  · 旧版本把 passwords.dat 放在别处的，第一次运行会自动搬过来，不用手动找。
  · 勾上「复制后 60 秒自动清空剪贴板」，到期如果剪贴板里还是那个密码就清掉，
    免得密码一直躺在剪贴板里。

【批量试密码（哪个密码能开这个包？）】
  · 「常用密码」页最下面有【测密码】一行：点【选压缩包】挑一个加密压缩包，
    或者**直接把压缩包拖到那张「密码库」卡片上**（拖进来就自动填好），
    再点【开始测试】，程序会拿密码库里存着的密码**一个一个去试**。
  · 只做校验、不解压，不会在硬盘上留下解压出来的东西。
  · 试对了：那一行的密码**自动复制到剪贴板**，右边显示命中的条目名，日志里写明是第几个。
  · 试错了：日志逐条写「[3/25] ab****gh … 不对」，括号里是进度，密码打了码。
  · 全部不对会明确告诉你试了几个；如果这个包**根本没加密**，第一步就会看出来。
  · 只认 7-Zip 能打开的压缩包（zip/rar/7z…）。**伪装后的 mp4 不能直接测**，
    先到「还原」页把它提取成压缩包，再来测。

【WinRAR 助手（给 WinRAR 补一个能用的自动检测密码）】
  · WinRAR 自带的「自动检测密码」只认它自己的密码簿，猜不中就干等；这里换成
    **用本程序密码库 + 7-Zip 去验**，试出来直接填进 WinRAR 的密码框，由 WinRAR 自己解压。
  · 入口：「常用密码」页【测密码】那一行的【WinRAR 助手】按钮。
  · 用法三步：
    ① 双击那个加密压缩包，让 WinRAR 把密码框弹出来；
    ② 打开【WinRAR 助手】——程序会自动认出这台机器上 WinRAR 正开着哪个包
       （窗口标题 → WinRAR 的「最近打开」记录 → 常见目录按文件名找，三层兜底）；
    ③ 点【自动试密码】。命中就把密码填回 WinRAR 并按下确定，WinRAR 接着解压。
  · **认不出是哪个包也行**：三层都没认出来时，不再让你去手动选路径，而是**直接把密码
    一条条喂给 WinRAR**，让它自己判断对错（密码框就在屏幕上，这就是「盲试」）。
    代价是慢一点（v3.4 提速后每条约 0.2~0.4 秒，37 条约 10 秒）；认得出包时还是走 7-Zip，毫秒级。
    盲试的前提是 **密码框已经弹出来了**，没弹就没地方喂。
  · 认出了名字但路径没找到时，状态行会写「WinRAR 要开：xxx.rar」——这时也可以点
    【浏览】手动选，比盲试快得多。
  · 认得出包就一定走 7-Zip，不会去盲试（认包优先）。状态行显示「认不出是哪个包」
    才是真的没线索 —— 这时候点【浏览】手动选一下，比盲试快几十倍。
  · **`.7z` 盲试只能试一条**：这种格式在 WinRAR 里密码错一次就不再重弹密码框（改成弹
    「诊断信息」），所以盲试到 `.7z` 上，喂完第一条就没框可投了。程序会直接告诉你
    「这个格式错一次就不给第二次机会」并停下，不会再谎报「N 个密码都不对」。
    对 `.7z`，请点【浏览】把包选出来 —— 选出来就走 7-Zip，一条几毫秒，能试完整库。
  · 勾上**「后台盯着」**：助手窗口开着的时候，WinRAR 一弹密码框就自动试、自动填，
    等于给 WinRAR 装了个随叫随到的密码管家。关掉窗口就停。
  · 【用试出的密码自己解压…】不需要 WinRAR 参与，直接解到指定文件夹（.rar 用内置 UnRAR）。
  · 全程**只读 WinRAR**：不写它的注册表、不改它的设置，唯一动的就是那个密码输入框；
    密码只在本程序内存里过一遍，命中后会按你的设置 60 秒清空剪贴板。

【密码会自己往前排（试对一次就往前提）】
  · 试密码是**按「常用密码」列表从上往下**一个一个试的，所以排得越前，越早被试到。
  · 一个密码被真实的压缩包验证成功，说明它还在用 —— 程序会把它在列表里往前挪一位，
    下次就少试一个。这个动作只改本地密码库的顺序，不动密码本身。
  · 「常用密码」页表格下面【全选】那一行的右边有两个勾选，三档状态：
    - 勾「试对后上移一位」（默认）：每命中一次升一位，慢慢爬到前面；
    - 勾「直接置顶」：一命中就直接排到第一个，下次第一个试它（急用选这个）；
    - 两个都不勾：只记录命中次数，顺序不动。
    两个勾选**互斥**，勾一个另一个自动取消；选择记在 settings.json 里，下次打开还是这个。
  · 表格的「命中」列就是这个密码被压缩包验证过几次；「复制」列是手动复制次数。
  · 想手动调整顺序：右键任意一行 →「上移一位」/「置顶」。

【主题（深色 / 浅色 / 跟随系统）】
  · 右上角有【深色】【浅色】【跟随系统】三个按钮，点一下立刻生效，不用重启。
  · 「跟随系统」读的是 Windows 的「应用模式」：
    设置 → 个性化 → 颜色 → 选择默认应用模式（浅色 / 深色）。
    系统里改了，程序最多 3 秒内自动跟上。
  · 选好会记在 exe 同目录的 settings.json 里，下次打开还是这个。
  · 深浅两套只是配色不同，功能、布局、数据完全一样。

【GitHub 与更新（最新版本直接来自 GitHub）】
  · 左侧「GitHub 与更新」页集中放了两样东西：软件更新 和 GitHub 项目链接。
  · 项目地址：{repo}
    源码、更新日志、历史版本都在这里；Release 发布页：{rel}
  · 启动 1.5 秒后会在后台查一次 GitHub 最新 Release，有新版本时状态栏会显示
    「有新版本 vX.Y，点此更新」，点一下跳到该页。
  · 更新怎么走：点【检查更新】→ 看到新版本后点【下载并更新】→ 程序从
    GitHub Release 的附件直链下载新 exe（不是第三方网盘）→ 校验 → 写回 exe →
    自动重新打开。下载链接就显示在页面上，也可以点【复制】。
  · 更新会保留软件里已存的密码库：旧 exe 尾部的自存密码库会接到新 exe 尾部，
    升级不会把你自己加的密码冲掉。
  · 当前是源码（python）运行时不会替换自身，只会把新 exe 下载到临时目录。
  · 检查更新需要能连上 GitHub；连不上时页面会提示，可点【打开发布页】手动下载。

【关于 7-Zip / UnRAR】
  · 程序里**已经内置 7-Zip**（tools\\7z），打包加密、解压 AES 压缩包都能自己搞定，
    别人拿到 exe 不用再单独装 7-Zip。
  · 还**内置了 RAR 解压**（tools\\rar），碰到 .rar 压缩包也能直接解，
    不用为了解个 rar 专门去装 WinRAR。
  · 带的是 **RARLAB 官方的 UnRAR**（也就是 WinRAR 自带的那个解压命令行），
    只负责解压、不能打包，所以左下角写的是「RAR 解压 内置」而不是「WinRAR」——
    WinRAR 本体是收费软件，不允许随程序分发。
  · 如果本机装了更新版本的 7-Zip / WinRAR 也不冲突：程序优先用自带的那份，
    找不到才用系统的。
  · 7-Zip 是 LGPL、UnRAR 是免费分发条款，许可证文件都随程序一起打包
    （tools\\7z\\License.txt、tools\\rar\\UnRAR-License.txt）。

【提高隐蔽性】
  · 文件体积是最大破绽。10 分钟 1080P 视频 ≈ 100~300MB，
    生成的伪装文件涨到 2GB 就很可疑 —— 注意控制压缩包大小。
  · 建议加密码（AES-256 更安全，需 7-Zip/WinRAR 打开）。
  · 大文件可以拆成多个伪装文件。

【免责声明】
本工具仅实现一种公开的文件格式拼接技巧，不是加密工具，也不提供任何隐蔽性保证。
请仅用于学习与合法用途，遵守你所在地区的法律法规。因使用本工具产生的一切后果由使用者承担。
""".format(name=APP_NAME, ver=APP_VERSION, repo=GITHUB_REPO_URL,
           rel=GITHUB_RELEASES_URL)
        txt.insert("1.0", help_text)
        txt.configure(state="disabled")
        txt.tag_configure("x", foreground=MUTED)

    # -------------------------------------------------- 伪装页逻辑
    def _check_7z(self):
        self.seven = find_7z()
        if not self.seven:
            self.lbl_7z.configure(
                text="没有可用的 7-Zip：只能「不加密」打包（用内置 zip 模块）", foreground=WARN)
            return
        bundled = False
        try:
            bundled = os.path.normcase(os.path.abspath(self.seven)).startswith(
                os.path.normcase(os.path.abspath(bundle_dir())))
        except Exception:
            pass
        if bundled:
            self.lbl_7z.configure(
                text="内置 7-Zip 已就绪（随程序打包，不用另装），可正常打包加密",
                foreground=MUTED)
        else:
            self.lbl_7z.configure(
                text="已检测到系统安装的 7-Zip：%s" % self.seven, foreground=MUTED)

    def _enc_changed(self):
        v = self.var_enc.get()
        need = v != "不加密"
        state = "normal" if need else "disabled"
        self.ent_pwd.configure(state=state)

    def pick_carrier(self):
        f = filedialog.askopenfilename(
            title="选择载体文件（视频或图片）",
            filetypes=[("视频文件", "*.mp4 *.mkv *.avi *.mov *.flv *.webm *.wmv *.m4v"),
                       ("图片文件", "*.jpg *.jpeg *.png *.gif *.bmp *.webp"),
                       ("所有文件", "*.*")])
        if f:
            self.set_carrier(f)

    def set_carrier(self, f):
        self.var_carrier.set(f.replace("/", os.sep))

    def _carrier_changed(self):
        p = self.var_carrier.get().strip()
        if p and os.path.isfile(p):
            kind = file_kind(p)
            tag = {"video": "视频", "image": "图片"}.get(kind, "未知类型")
            self.lbl_carrier_info.configure(
                text="%s · %s · %s" % (tag, human_size(os.path.getsize(p)),
                                       os.path.basename(p)),
                foreground=OK if kind != "other" else WARN)
            if kind == "other":
                self.lbl_carrier_info.configure(
                    text="⚠ 不是常见的视频/图片扩展名，仍可拼接但可能无法正常播放显示")
            self._auto_out()
        else:
            self.lbl_carrier_info.configure(
                text="推荐 MP4 做载体，兼容性最好；JPG/PNG 也可。", foreground=MUTED)

    def _auto_out(self):
        if self.var_out.get().strip():
            return
        c = self.var_carrier.get().strip()
        if os.path.isfile(c):
            d, n = os.path.split(c)
            stem, ext = os.path.splitext(n)
            self.var_out.set(os.path.join(d, "%s_伪装%s" % (stem, ext)))

    def add_files(self):
        fs = filedialog.askopenfilenames(title="选择要隐藏的文件")
        for f in fs:
            f = f.replace("/", os.sep)
            if f not in self.payload:
                self.payload.append(f)
        self._refresh_payload()

    def add_folder(self):
        d = filedialog.askdirectory(title="选择要隐藏的文件夹")
        if d:
            d = d.replace("/", os.sep)
            if d not in self.payload:
                self.payload.append(d)
            self._refresh_payload()

    def remove_selected(self):
        for i in reversed(self.lst.curselection()):
            del self.payload[i]
        self._refresh_payload()

    def clear_payload(self):
        self.payload = []
        self._refresh_payload()

    def _refresh_payload(self):
        self.lst.delete(0, "end")
        total = 0
        for p in self.payload:
            if os.path.isdir(p):
                n = sum(len(f) for _, _, f in os.walk(p))
                try:
                    sz = sum(os.path.getsize(os.path.join(r, f))
                             for r, _, fs in os.walk(p) for f in fs)
                except Exception:
                    sz = 0
                total += sz
                self.lst.insert("end", "[文件夹] %s  (%d 个文件, %s)" % (p, n, human_size(sz)))
            else:
                try:
                    sz = os.path.getsize(p)
                except Exception:
                    sz = 0
                total += sz
                self.lst.insert("end", "[文件] %s  (%s)" % (p, human_size(sz)))
        if self.payload:
            self.lbl_payload.configure(
                text="共 %d 项，原始大小约 %s" % (len(self.payload), human_size(total)),
                foreground=FG)
        else:
            self.lbl_payload.configure(
                text="还没有内容：把文件/文件夹直接拖到这张卡片上，或点右侧【添加文件】",
                foreground=MUTED)

    def pick_out(self):
        c = self.var_carrier.get().strip()
        init = os.path.splitext(c)[1] if c else ".mp4"
        d, n = os.path.split(self.var_out.get() or c)
        f = filedialog.asksaveasfilename(
            title="保存伪装文件", initialdir=d or None, initialfile=n or ("output" + init),
            filetypes=[("视频/图片（伪装文件）", "*.*")])
        if f:
            self.var_out.set(f.replace("/", os.sep))

    def open_out_dir(self):
        p = self.var_out.get().strip() or self.var_carrier.get().strip()
        d = os.path.dirname(os.path.abspath(p)) if p else ""
        if d and os.path.isdir(d):
            try:
                os.startfile(d)
            except Exception:
                pass

    def start_pack(self):
        if self.busy:
            return
        carrier = self.var_carrier.get().strip()
        out = self.var_out.get().strip()
        if not os.path.isfile(carrier):
            messagebox.showwarning(APP_NAME, "请先选择有效的载体文件")
            return
        if not self.payload:
            messagebox.showwarning(APP_NAME, "请先添加要隐藏的文件或文件夹")
            return
        if not out:
            messagebox.showwarning(APP_NAME, "请先指定输出文件路径")
            return
        if os.path.abspath(out) == os.path.abspath(carrier):
            messagebox.showwarning(APP_NAME, "输出文件不能覆盖载体文件本身")
            return
        enc = self.var_enc.get()
        pwd = self.var_pwd.get() if enc != "不加密" else None
        aes = enc.startswith("AES")
        if enc != "不加密" and not pwd:
            messagebox.showwarning(APP_NAME, "选择了加密，请填写密码")
            return
        if not self.seven and enc != "不加密":
            if not messagebox.askyesno(APP_NAME, "未检测到 7-Zip，无法加密打包。\n"
                                                 "是否改为不加密继续？"):
                return
            pwd = None

        sources = list(self.payload)
        self._set_busy(True)
        self.pb_pack["value"] = 0
        self._write(self.txt_pack, "=== 开始伪装 ===")

        def log(m, tag=None):
            self.q.put(("log", self.txt_pack, m, tag))

        def prog(phase, cur, tot):
            self.q.put(("prog", self.pb_pack, cur, tot, phase))

        def work():
            try:
                pack(carrier, sources, out, password=pwd, aes=aes,
                     progress=prog, log=log, cancel=lambda: self.cancel_flag[0])
                self.q.put(("log", self.txt_pack, "伪装完成 ✔", "ok"))
                self.q.put(("done", "pack", out))
            except Exception as e:
                self.q.put(("log", self.txt_pack, "出错：%s" % e, "err"))
                self.q.put(("done", "pack", None))
                traceback.print_exc()

        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------- 还原页逻辑
    def pick_disguised(self):
        f = filedialog.askopenfilename(
            title="选择伪装文件",
            filetypes=[("所有文件", "*.*")])
        if f:
            self.var_dis.set(f.replace("/", os.sep))

    def auto_detect(self):
        p = self.var_dis.get().strip()
        self.tree.delete(*self.tree.get_children())
        if not p or not os.path.isfile(p):
            return
        if self.busy:
            return
        self._set_busy(True)
        self._write(self.txt_unpack, "=== 检测 %s（%s）===" % (os.path.basename(p),
                                                              human_size(os.path.getsize(p))))

        def work():
            try:
                res = detect_all(p, progress=lambda c, t: self.q.put(
                    ("prog", self.pb_unpack, c, t, "扫描")))
                self.q.put(("cands", res, p))
                if not res:
                    self.q.put(("log", self.txt_unpack,
                                "没有在文件里找到已知的压缩包结构。", "warn"))
                else:
                    self.q.put(("log", self.txt_unpack,
                                "找到 %d 个候选压缩包。" % len(res), "ok"))
            except Exception as e:
                self.q.put(("log", self.txt_unpack, "检测失败：%s" % e, "err"))
            finally:
                self.q.put(("done", "detect", None))

        threading.Thread(target=work, daemon=True).start()

    def _use_selected(self):
        sel = self.tree.selection()
        if sel:
            self._select_cand(self.tree.item(sel[0], "values"))

    def _select_cand(self, vals):
        if not vals:
            return
        start = int(vals[1])
        p = self.var_dis.get().strip()
        stem = os.path.splitext(os.path.basename(p))[0]
        ext = {"zip": ".zip", "rar": ".rar", "7z": ".7z"}.get(vals[0], ".bin")
        d = os.path.dirname(os.path.abspath(p))
        self.var_extract_out.set(os.path.join(d, "%s_提取%s" % (stem, ext)))

    def pick_extract_out(self):
        f = filedialog.asksaveasfilename(title="保存提取出的压缩包",
                                         initialfile=os.path.basename(
                                             self.var_extract_out.get() or "extracted.zip"))
        if f:
            self.var_extract_out.set(f.replace("/", os.sep))

    def _current_start(self):
        sel = self.tree.selection()
        if not sel:
            kids = self.tree.get_children()
            if not kids:
                return None
            self.tree.selection_set(kids[0])
            sel = kids
        return self.tree.item(sel[0], "values")

    def do_extract_file(self):
        vals = self._current_start()
        if not vals:
            messagebox.showwarning(APP_NAME, "请先检测并选择一个嵌入的压缩包")
            return
        src = self.var_dis.get().strip()
        out = self.var_extract_out.get().strip()
        if not out:
            messagebox.showwarning(APP_NAME, "请先指定保存位置")
            return
        start = int(vals[1])
        self._set_busy(True)
        self._write(self.txt_unpack, "正在提取（偏移 %d）..." % start)

        def work():
            try:
                copy_range(src, start, out,
                           progress=lambda c, t: self.q.put(("prog", self.pb_unpack, c, t, "提取")))
                self.q.put(("log", self.txt_unpack,
                            "提取完成：%s（%s）" % (out, human_size(os.path.getsize(out))), "ok"))
                self.q.put(("log", self.txt_unpack,
                            "提示：把它当普通压缩包打开即可；若提示需要密码，就是伪装时设置的密码。"))
                self.q.put(("done", "extract", out))
            except Exception as e:
                self.q.put(("log", self.txt_unpack, "提取失败：%s" % e, "err"))
                self.q.put(("done", "extract", None))

        threading.Thread(target=work, daemon=True).start()

    def do_extract_dir(self):
        """一键解压（3.3）：嗅探 → 自动拿密码库试密码 → 解压 → 内层压缩包/分卷继续解。"""
        vals = self._current_start()
        if not vals:
            messagebox.showwarning(APP_NAME, "请先检测并选择一个嵌入的压缩包")
            return
        src = self.var_dis.get().strip()
        d = filedialog.askdirectory(title="一键解压到哪个目录")
        if not d:
            return
        d = d.replace("/", os.sep)
        pwds = []
        pwd0 = self.var_pwd2.get() or ""
        if pwd0:
            pwds.append(pwd0)
        try:
            pwds += dedup_passwords(self.vault)
        except Exception:
            pass
        self._set_busy(True)
        self._write(self.txt_unpack,
                    "一键解压到 %s（候选密码 %d 个）..." % (d, len(pwds)))

        def work():
            try:
                res = smart_unpack(
                    src, d, passwords=pwds,
                    progress=lambda c, t: self.q.put(("prog", self.pb_unpack, c, t, "解压")),
                    log=lambda m, tag=None: self.q.put(("log", self.txt_unpack, m, tag or "info")),
                    cancel=self.cancel_flag)
                if res.get("ok"):
                    extra = ""
                    if res.get("layers", 1) > 1:
                        extra = "；连内层共解开 %d 层" % res["layers"]
                    self.q.put(("log", self.txt_unpack,
                                "一键解压完成：%s（%s）%s" % (
                                    d,
                                    ("密码 " + mask_password(res["hit"])) if res.get("hit")
                                    else "未加密，无需密码",
                                    extra), "ok"))
                    self.q.put(("done", "unzip", d))
                else:
                    self.q.put(("log", self.txt_unpack,
                                "一键解压失败：%s" % (res.get("msg") or "未知原因"), "err"))
                    self.q.put(("done", "unzip", None))
            except Exception as e:
                self.q.put(("log", self.txt_unpack, "一键解压失败：%s" % e, "err"))
                self.q.put(("done", "unzip", None))

        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------- 常用密码
    def _build_vault_tab(self):
        t = self.tab_vault.inner
        self._page_head(t, "常用密码", "存起来、双击复制，还能一键试出压缩包是哪个密码")

        # 试对之后的排序策略：默认上移一位。3.4 重排：勾选放到搜索行右侧，
        # 「全选/计数」也并进搜索行，原来独占的一行整行省掉。
        _pm = load_settings().get("vault_promote") or "one"
        if _pm not in PROMOTE_MODES:
            _pm = "one"
        self.var_vtop = tk.BooleanVar(value=(_pm == "top"))
        self.var_vpromote = tk.BooleanVar(value=(_pm == "one"))

        c = self._card(t, "密码库（双击任意一行 = 直接复制那个密码）")
        # 整张卡片都接拖入：拖进来的文件直接当成「要测密码的那个压缩包」
        self.drop_zones["vault"] = c

        # 解不开时用的警示条（平时 pack_forget，不占地方）
        self.frm_vault_warn = ttk.Frame(c, style="WarnBox.TFrame",
                                        padding=(S(10), S(7)))
        # wraplength 用**设计像素**（S()），别写物理像素 —— 1120 宽的窗口里卡片内宽
        # 只有约 660 设计像素，写 940 会把最后一行截断（2026-12-10 截图看出来的）
        self.lbl_vault_warn = ttk.Label(self.frm_vault_warn, text="",
                                        style="WarnBox.TLabel", justify="left",
                                        anchor="w", wraplength=S(600))
        self.lbl_vault_warn.pack(fill="x")

        r = ttk.Frame(c, style="Card.TFrame")
        r.pack(fill="x")
        ttk.Label(r, text="搜索", style="Card.TLabel").pack(side="left")
        self.var_vsearch = tk.StringVar()
        e = ttk.Entry(r, textvariable=self.var_vsearch, width=22)
        e.pack(side="left", padx=(8, 16))
        e.bind("<KeyRelease>", lambda ev: self.vault_refresh())
        self.var_vshow = tk.BooleanVar(value=False)
        ttk.Checkbutton(r, text="显示密码", variable=self.var_vshow,
                        command=self.vault_refresh).pack(side="left")
        self.var_vautoclear = tk.BooleanVar(value=True)
        ttk.Checkbutton(r, text="复制后 60 秒自动清空剪贴板",
                        variable=self.var_vautoclear).pack(side="left", padx=(18, 0))
        # 3.4 重排：全选和已选计数并到搜索行，省掉原来单独占的一行（约 36px）
        ttk.Frame(r, style="Card.TFrame", width=S(10)).pack(side="left")
        self.var_select_all = tk.BooleanVar(value=False)
        self.chk_all = ttk.Checkbutton(
            r, text="全选", variable=self.var_select_all,
            command=self._vault_select_all)
        self.chk_all.pack(side="left")
        self.lbl_sel = ttk.Label(r, text="", style="MutedCard.TLabel")
        self.lbl_sel.pack(side="left", padx=(S(10), 0))
        # 排序勾选贴搜索行右侧（先 pack 的靠右，所以顺序反过来写）
        ttk.Checkbutton(r, text="直接置顶", variable=self.var_vtop,
                        command=lambda: self._promote_changed(
                            "top", self.var_vtop.get())).pack(side="right")
        ttk.Checkbutton(r, text="试对后上移一位", variable=self.var_vpromote,
                        command=lambda: self._promote_changed(
                            "one", self.var_vpromote.get())).pack(
            side="right", padx=(0, S(12)))

        # 列表 + 竖向滚动条，放在同一个容器里
        vwrap = ttk.Frame(c, style="Card.TFrame")
        vwrap.pack(fill="x", pady=(8, 0))
        cols = ("no", "name", "pwd", "used", "hits", "note")
        self.vtree = self._prep_tree(ttk.Treeview(vwrap, columns=cols, show="headings",
                                                  height=7, selectmode="extended"))
        for k, txt, w in [("no", "#", 42), ("name", "名称", 130),
                          ("pwd", "密码", 180), ("used", "复制", 50),
                          ("hits", "命中", 50), ("note", "备注", 230)]:
            self.vtree.heading(k, text=txt)
            self.vtree.column(k, width=w, anchor="w")
        self.vtree.pack(side="left", fill="x", expand=True)
        vsb = ttk.Scrollbar(vwrap, orient="vertical", command=self.vtree.yview)
        self.vtree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", padx=(S(6), 0))
        self.vtree.bind("<Double-1>", lambda ev: self.vault_copy())
        self.vtree.bind("<Return>", lambda ev: self.vault_copy())
        self.vtree.bind("<Button-3>", self._vault_menu)
        self.vtree.bind("<<TreeviewSelect>>", lambda ev: self._vault_select_sync())
        self.vault_view = []

        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(S(8), 0))
        for txt, fn in [("新增", self.vault_add), ("编辑", self.vault_edit),
                        ("删除", self.vault_del)]:
            ttk.Button(row, text=txt, style="Ghost.TButton", command=fn).pack(
                side="left", padx=(0, S(6)))
        sep = ttk.Frame(row, style="Card.TFrame", width=S(10))
        sep.pack(side="left")
        ttk.Button(row, text="复制密码", style="Accent.TButton",
                   command=lambda: self.vault_copy()).pack(side="left", padx=(S(6), 0))
        ttk.Button(row, text="复制并导入 WinRAR", style="Ghost.TButton",
                   command=lambda: self.vault_copy(deliver=True)).pack(
            side="left", padx=(S(8), 0))
        ttk.Button(row, text="合并重复", style="Ghost.TButton",
                   command=self.vault_merge_dups).pack(side="left", padx=(S(8), 0))
        self.vault_sel_update_label()

        # 导入 / 导出单独一行，避免窗口窄的时候挤出去
        row3 = ttk.Frame(c, style="Card.TFrame")
        row3.pack(fill="x", pady=(S(8), 0))
        # 3.1：密码存进 exe 自己（尾缀区），旁边不再有 passwords.dat。
        # 这里如实说明当前密码的来源。
        _src = vault_source()
        _sn = len(builtin_vault_items())
        if _src == "self":
            _vtxt = "密码已存进软件本身（%d 条）" % len(vault_load())
        elif _src == "file":
            _vtxt = "库文件 · %s" % os.path.basename(vault_path())
        elif _sn:
            _vtxt = "用软件内置的 %d 条密码（还没改过库）" % _sn
        else:
            _vtxt = "密码库是空的"
        ttk.Label(row3, text=_vtxt, style="MutedCard.TLabel").pack(side="right")
        ttk.Button(row3, text="从 WinRAR 导入", style="Ghost.TButton",
                   command=self.vault_import_winrar).pack(side="left")
        self.btn_vwinrar = row3.winfo_children()[-1]
        ttk.Button(row3, text="从 JSON 导入", style="Ghost.TButton",
                   command=self.vault_do_import).pack(side="left", padx=(S(6), 0))
        ttk.Button(row3, text="导出 JSON", style="Ghost.TButton",
                   command=self.vault_do_export).pack(side="left", padx=(S(6), 0))

        # 批量试密码：拿密码库里的密码逐个测这个压缩包，试出到底是哪一个
        row4 = ttk.Frame(c, style="Card.TFrame")
        row4.pack(fill="x", pady=(S(10), 0))
        ttk.Label(row4, text="测密码", style="Card.TLabel").pack(side="left")
        self.lbl_ptest = ttk.Label(row4, text="（可直接拖入）", style="MutedCard.TLabel")
        self.lbl_ptest.pack(side="right", padx=(S(10), 0))
        self.btn_vtest = ttk.Button(row4, text="开始测试", style="Ghost.TButton",
                                    command=self.vault_test_password)
        self.btn_vtest.pack(side="right", padx=(S(6), 0))
        self.btn_vtest_pick = ttk.Button(row4, text="选压缩包", style="Ghost.TButton",
                                         command=self.vault_test_pick)
        self.btn_vtest_pick.pack(side="right", padx=(S(6), 0))
        self.btn_vwin = ttk.Button(row4, text="WinRAR 助手", style="Ghost.TButton",
                                   command=self.open_winrar_helper)
        self.btn_vwin.pack(side="right", padx=(S(6), 0))
        self.var_vtest = tk.StringVar()
        ttk.Entry(row4, textvariable=self.var_vtest).pack(
            side="left", fill="x", expand=True, padx=(S(8), 0))

        self.txt_vault = self._log_widget(t, height=4)
        self._vault_warn_before = r
        self._vault_warn_refresh()
        self.vault_refresh()
        if vault_source() == "builtin":
            self._write(self.txt_vault,
                        "现在显示的是软件内置的 %d 条密码。加了新密码、删了旧密码，都会直接存进"
                        "软件本身（退出时写回 exe），旁边**不会**生成任何 passwords.dat。"
                        % len(self.vault), "ok")
        if not self.vault and not self.vault_err:
            self._write(self.txt_vault,
                        "密码库是空的。点【新增】存一个常用密码，或者在伪装/还原页填好密码后点【存入密码库】。")
            self._write(self.txt_vault,
                        "要用「导入 WinRAR」时，先在 WinRAR 里打开加密文件让密码框弹出来，再点这个按钮。")

    # -------------------------------------------------- 密码库警示条
    def _vault_warn_refresh(self):
        """密码库解不开时才把警示条挂出来，读成功了它就不占位置"""
        if not hasattr(self, "frm_vault_warn"):
            return
        if not getattr(self, "vault_err", ""):
            self.frm_vault_warn.pack_forget()
            if hasattr(self, "vtree"):
                try:
                    self.vtree.configure(height=7)
                except Exception:
                    pass
            return
        park = getattr(self, "vault_parked", "")
        if park:
            where = "原文件一个字节都没改，已改名存档为 %s" % os.path.basename(park)
        else:
            where = "原文件没动，还在原地（%s）" % os.path.basename(vault_path())
        # 文案压到三行短句：完整错误说明在日志里（`self.vault_err` 太长，塞进警示条
        # 会把页面顶到需要滚动）
        self.lbl_vault_warn.configure(text=(
            "原因：这份库是旧版本在别的电脑（或别的 Windows 账户）上加密的，本机没有那把钥匙。\n"
            "%s。\n"
            "拿回密码：在能打开它的那台电脑上【导出 JSON】→ 拷过来 → 点【从 JSON 导入】。\n"
            "从 2.9 起密码库默认不加密，以后换电脑直接拷 passwords.dat 就能用。"
            % where))
        anchor = getattr(self, "_vault_warn_before", None)
        if anchor is not None:
            self.frm_vault_warn.pack(fill="x", pady=(0, S(8)), before=anchor)
        else:
            self.frm_vault_warn.pack(fill="x", pady=(0, S(8)))
        # 解不开时列表本来就是空的，7 行空白纯浪费 —— 收成 3 行，警示条才有地方放
        if hasattr(self, "vtree"):
            try:
                self.vtree.configure(height=3 if not self.vault else 7)
            except Exception:
                pass

    def vault_refresh(self):
        if not hasattr(self, "vtree"):
            return
        q = (self.var_vsearch.get() or "").strip().lower()
        show = self.var_vshow.get()
        self.vtree.delete(*self.vtree.get_children())
        self.vault_view = []
        for i, it in enumerate(self.vault, 1):
            hit = (q in it["name"].lower() or q in it["note"].lower()
                   or (show and q in it["pwd"].lower()))
            if q and not hit:
                continue
            pwd = it["pwd"] if show else "•" * min(12, max(4, len(it["pwd"])))
            self._tree_insert(self.vtree, (i, it["name"], pwd,
                                           it.get("used", 0), it.get("hits", 0),
                                           it["note"]))
            self.vault_view.append(it)
        self.vault_sel_update_label()

    def vault_selected(self):
        """返回 (在 vault_view 里的下标, 条目字典)；没有则 (None, None)"""
        if not hasattr(self, "vault_view") or not self.vault_view:
            return None, None
        sel = self.vtree.selection()
        if not sel:
            kids = self.vtree.get_children()
            if not kids:
                return None, None
            self.vtree.selection_set(kids[0])
            sel = (kids[0],)
        try:
            idx = self.vtree.index(sel[0])
        except Exception:
            return None, None
        if 0 <= idx < len(self.vault_view):
            return idx, self.vault_view[idx]
        return None, None

    def _vault_menu(self, ev):
        iid = self.vtree.identify_row(ev.y)
        if iid:
            self.vtree.selection_set(iid)
        m = tk.Menu(self, tearoff=0, bg=CARD2, fg=FG, activebackground=MENU_SEL,
                    activeforeground=FG, relief="flat", bd=0)
        m.add_command(label="复制这个密码", command=lambda: self.vault_copy())
        m.add_command(label="复制并导入 WinRAR",
                      command=lambda: self.vault_copy(deliver=True))
        m.add_separator()
        m.add_command(label="上移一位（试密码时更早被试到）",
                      command=lambda: self.vault_move(False))
        m.add_command(label="置顶", command=lambda: self.vault_move(True))
        m.add_separator()
        m.add_command(label="编辑", command=self.vault_edit)
        m.add_command(label="删除", command=self.vault_del)
        try:
            m.tk_popup(ev.x_root, ev.y_root)
        finally:
            m.grab_release()

    def vault_add(self):
        d = _PwdDialog(self, "新增常用密码")
        if d.result:
            if self._vault_absorb(d.result) is not None:
                return                      # 密码重复，已经并进原有那条了
            self.vault.append(d.result)
            self._vault_saved()

    def vault_edit(self):
        idx, item = self.vault_selected()
        if item is None:
            if not self.vault:
                messagebox.showinfo(APP_NAME, "密码库还是空的，先点【新增】")
            return
        d = _PwdDialog(self, "编辑常用密码", item.get("name", ""),
                       item.get("pwd", ""), item.get("note", ""))
        if d.result:
            # 编辑不该把计数清零：复制次数和命中次数继续累计
            d.result["used"] = int(item.get("used") or 0)
            d.result["hits"] = int(item.get("hits") or 0)
            collide = any(x is not item and x.get("pwd") == d.result["pwd"]
                          for x in self.vault)
            for i, it in enumerate(self.vault):
                if it is item:
                    self.vault[i] = d.result
                    break
            if collide:
                # 改成了跟另一条一模一样的密码 → 直接合并，别留两条
                self.vault[:] = vault_merge_duplicates(self.vault)[0]
                self._vault_saved()
                self._write(self.txt_vault,
                            "改完的密码跟库里另一条完全相同，已自动合并成一条", "warn")
                self._status("已合并重复密码", "ok")
                return
            self._vault_saved()

    def vault_del(self):
        idx, item = self.vault_selected()
        if item is None:
            return
        sel = self.vtree.selection()
        if len(sel) > 1:
            # 多选删除
            targets = [self.vault_view[self.vtree.index(iid)] for iid in sel
                       if self.vtree.index(iid) < len(self.vault_view)]
            n = len(targets)
            if not messagebox.askyesno(
                    APP_NAME, "确定删除选中的 %d 条密码？\n此操作会立即写入密码库，不可撤销。" % n):
                return
            ids = {id(t) for t in targets}
            self.vault = [it for it in self.vault if id(it) not in ids]
            self._vault_saved()
            self._write(self.txt_vault, "已删除 %d 条密码" % n, "ok")
            self.vault_sel_update_label()
            return
        if not messagebox.askyesno(APP_NAME, "确定删除「%s」？" % (item["name"] or "未命名")):
            return
        for i, it in enumerate(self.vault):
            if it is item:
                del self.vault[i]
                break
        self._vault_saved()
        self.vault_sel_update_label()

    def _vault_select_all(self):
        """全选 / 全不选"""
        if self.var_select_all.get():
            self.vtree.selection_set(self.vtree.get_children())
        else:
            self.vtree.selection_remove(self.vtree.get_children())
        self.vault_sel_update_label()

    def _vault_select_sync(self):
        """同步全选框与选中数量标签"""
        kids = self.vtree.get_children()
        sel = self.vtree.selection()
        if not kids:
            self.var_select_all.set(False)
        else:
            self.var_select_all.set(len(sel) == len(kids))
        self.vault_sel_update_label()

    def vault_sel_update_label(self):
        if not hasattr(self, "lbl_sel"):
            return
        total = len(self.vtree.get_children())
        n = len(self.vtree.selection())
        if total:
            self.lbl_sel.configure(text="已选 %d / %d 条" % (n, total))
        else:
            self.lbl_sel.configure(text="")

    def _vault_saved(self):
        ok, msg = vault_save(self.vault)
        if ok and getattr(self, "vault_err", ""):
            # 存成功了 = 库已经在本机重建，解除「解不开」状态、收掉警示条
            self.vault_err = ""
            self.vault_parked = ""
            self._vault_warn_refresh()
        self.vault_refresh()
        self._write(self.txt_vault, msg, "ok" if ok else "err")
        if ok:
            dups = vault_dup_groups(self.vault)
            if dups:
                self._write(self.txt_vault,
                            "（还有 %d 组密码重复，共可并掉 %d 条 —— 点【合并重复】一键处理）"
                            % (len(dups), sum(c - 1 for _, c in dups)), "muted")

    def _vault_absorb(self, item):
        """要新增的这条如果跟库里某条的密码完全一样 → 并进去，不再新增一条。

        返回并进去的那条；没有重复返回 None（调用方按普通新增处理）。
        """
        pwd = (item.get("pwd") or "")
        if not pwd or not any(it.get("pwd") == pwd for it in self.vault):
            return None
        merged, _ = vault_merge_duplicates(list(self.vault) + [dict(item)])
        self.vault[:] = merged              # 原地替换，别换 list 对象（助手那边拿着引用）
        self._vault_saved()
        keep = next((it for it in self.vault if it.get("pwd") == pwd), None)
        self._write(self.txt_vault,
                    "这个密码库里已经有了，已并进「%s」（复制/命中次数相加，没有新增一条）"
                    % ((keep or {}).get("name") or "未命名"), "warn")
        return keep

    def vault_merge_dups(self):
        """把密码库里密码完全相同的条目并成一条（点【合并重复】）。

        3.1 起密码存在 exe 里，合并前不再额外备份 passwords.dat.bak
        （老版遗留的明文备份逻辑，留着只会又在旁边生成文件）。
        """
        if not self.vault:
            self._write(self.txt_vault, "密码库是空的，没有可合并的东西", "muted")
            return
        before = len(self.vault)
        merged, drops = vault_merge_duplicates(self.vault)
        self._write(self.txt_vault, "=== 合并重复密码 ===")
        if not drops:
            self._write(self.txt_vault,
                        "%d 条密码一条都不重复，不用合并" % before, "muted")
            return

        # 按「保留的那条」分组写日志，一眼能看出哪几条并到了一起
        by_pwd = {}
        for keep_name, drop_name, pwd in drops:
            by_pwd.setdefault(pwd, (keep_name, []))[1].append(drop_name)
        for pwd, (keep_name, names) in by_pwd.items():
            label = "、".join([n or "未命名" for n in names])
            self._write(self.txt_vault,
                        "%s · %s —— %d 条并成 1 条（并掉：%s）"
                        % (keep_name or "未命名", mask_password(pwd),
                           len(names) + 1, label), "warn")

        self.vault[:] = merged
        self._vault_saved()
        self._status("已合并 %d 条重复密码（%d → %d 条）"
                     % (len(drops), before, len(self.vault)), "ok")

    # ---------------------------------------- 试对之后的排序
    def promote_mode(self):
        """当前排序策略：off / one / top"""
        try:
            if self.var_vpromote.get():
                return "one"
            if self.var_vtop.get():
                return "top"
        except Exception:
            pass
        return "off"

    def _promote_changed(self, which, on=True):
        """两个勾选互斥：勾一个自动取消另一个，都取消就是不动顺序。

        on 是点击之后那个勾选框的新状态（Checkbutton 的 command 里变量已经翻转了）。
        """
        if on:
            if which == "one":
                self.var_vtop.set(False)
            else:
                self.var_vpromote.set(False)
        mode = self.promote_mode()
        cfg = load_settings()
        cfg["vault_promote"] = mode
        save_settings(cfg)
        self._status("试对密码后：%s" % PROMOTE_NAMES[mode], "info")

    def _vault_focus_pwd(self, pwd):
        """刷新之后把光标挪到那条上，滚动到看得见 —— 不然上移完用户找不到它"""
        try:
            idx = next((i for i, it in enumerate(self.vault_view)
                        if it.get("pwd") == pwd), -1)
            if idx < 0:
                return
            kids = self.vtree.get_children()
            if idx < len(kids):
                self.vtree.selection_set(kids[idx])
                self.vtree.focus(kids[idx])
                self.vtree.see(kids[idx])
        except Exception:
            pass

    def vault_promote(self, pwd):
        """试对了一个密码 → 按当前策略在库里往前挪，并把命中次数 +1 后落盘。

        返回 (动作, 原名次, 新名次)，动作是 "one" / "top" / ""（没挪）。
        """
        mode = self.promote_mode()
        act, old, new = promote_in_vault(self.vault, pwd, mode)
        vault_save(self.vault)
        self.vault_refresh()
        self._vault_focus_pwd(pwd)
        return act, old, new

    def vault_move(self, top=False):
        """右键菜单：手动把选中的那条上移一位 / 置顶"""
        idx, item = self.vault_selected()
        if item is None:
            return
        real = next((i for i, it in enumerate(self.vault) if it is item), -1)
        if real <= 0:
            self._status("已经在最前面了", "info")
            return
        new = 0 if top else real - 1
        self.vault.pop(real)
        self.vault.insert(new, item)
        self._vault_saved()
        self._vault_focus_pwd(item.get("pwd"))
        self._status("已搬到第 %d 位" % (new + 1), "ok")

    def vault_store(self, pwd):
        """把当前填着的密码快速存进密码库"""
        pwd = (pwd or "").strip()
        if not pwd:
            messagebox.showinfo(APP_NAME, "密码是空的，先填一个再存")
            return
        for it in self.vault:
            if it["pwd"] == pwd:
                messagebox.showinfo(APP_NAME,
                                    "密码库里已经有这一条了：%s" % (it["name"] or "未命名"))
                return
        d = _PwdDialog(self, "存入密码库", "", pwd, "")
        if d.result:
            self.vault.append(d.result)
            self._vault_saved()
            self._write(self.txt_vault, "已存入密码库，可在「常用密码」页查看", "ok")

    def vault_copy(self, deliver=False):
        idx, item = self.vault_selected()
        if item is None:
            messagebox.showinfo(APP_NAME, "密码库是空的，先点【新增】存一个")
            return
        pwd = item["pwd"]
        if not set_clipboard_text(pwd):
            self._write(self.txt_vault, "复制到剪贴板失败", "err")
            return
        item["used"] = int(item.get("used", 0)) + 1
        ok, msg = vault_save(self.vault)
        self.vault_refresh()
        self._write(self.txt_vault,
                    "已复制第 %d 条「%s」的密码" % (idx + 1, item["name"] or "未命名"), "ok")
        if self.var_vautoclear.get():
            self._clip_value = pwd
            self._schedule_clip_clear(60)
        if deliver:
            ok2, msg2 = deliver_password_to_archiver(pwd)
            self._write(self.txt_vault, msg2, "ok" if ok2 else "warn")

    def vault_deliver(self):
        """还原页：把填着的密码复制并投递到压缩软件密码框"""
        pwd = (self.var_pwd2.get() or "").strip()
        if not pwd:
            messagebox.showinfo(APP_NAME,
                                "先在左边填上密码（或点【从密码库选】），再点这个按钮")
            return
        set_clipboard_text(pwd)
        ok, msg = deliver_password_to_archiver(pwd)
        self._write(self.txt_unpack, msg, "ok" if ok else "warn")

    # ---------------------------------------- 批量试密码
    def vault_test_pick(self):
        f = filedialog.askopenfilename(
            title="选择要测试的压缩包（伪装文件请先在「还原」页提取出来）",
            filetypes=[("压缩包", "*.zip *.rar *.7z *.tar *.gz *.bz2 *.xz"),
                       ("所有文件", "*.*")])
        if f:
            self.var_vtest.set(f.replace("/", os.sep))
            self.lbl_ptest.configure(text="", foreground=MUTED)

    def open_winrar_helper(self):
        """WinRAR 助手：认包 → 拿密码库逐个试 → 填回 WinRAR 密码框"""
        if self.busy:
            messagebox.showinfo(APP_NAME, "正在忙别的活，等它跑完再开 WinRAR 助手")
            return
        old = getattr(self, "_winrar_helper", None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.deiconify()
                    old.lift()
                    old._regrab()
                    return
            except Exception:
                pass
            self._winrar_helper = None
        self._winrar_helper = _WinRARHelper(self, self.vault)

    def vault_test_password(self):
        """拿密码库里的密码逐个试当前压缩包，命中就复制 —— 全程后台线程"""
        if self.busy:
            return
        path = (self.var_vtest.get() or "").strip()
        if not path or not os.path.isfile(path):
            messagebox.showwarning(APP_NAME, "先点【选压缩包】挑一个要测的文件")
            return
        seven = find_7z()
        if not seven:
            messagebox.showwarning(APP_NAME, "找不到 7-Zip，没法测试")
            return
        pwds = dedup_passwords(self.vault)
        if not pwds:
            messagebox.showinfo(APP_NAME, "密码库是空的，先存几个常用密码再来测")
            return

        self.cancel_flag[0] = False
        self._set_busy(True)
        self.lbl_ptest.configure(text="测试中…", foreground=MUTED)
        self._write(self.txt_vault, "=== 测试 %s（%d 个候选密码）==="
                    % (os.path.basename(path), len(pwds)))
        total = len(pwds)

        def log(m, tag=None):
            self.q.put(("log", self.txt_vault, m, tag))

        def work():
            try:
                kind, pwd, tried = crack_archive_password(
                    path, pwds, seven, log=log, cancel=self.cancel_flag)
            except Exception as e:
                kind, pwd, tried = PT_ERR, str(e), 0
            if kind == PT_OK and not pwd:
                res = ("plain", "", 0, total)
            elif kind == PT_OK:
                res = ("hit", pwd, tried, total)
            elif kind == "miss":
                res = ("miss", "", total, total)
            elif kind == "cancel":
                res = ("cancel", "", tried, total)
            else:
                res = ("err", pwd, tried, total)
            self.q.put(("done", "ptest", res))

        threading.Thread(target=work, daemon=True).start()

    def _after_ptest(self, res):
        """试密码结束后的收尾（主线程）：显示结果、命中就复制 + 往前挪"""
        kind, pwd, tried, total = res
        if kind == "hit":
            idx, name = 0, ""
            for i, it in enumerate(self.vault, 1):
                if it.get("pwd") == pwd:
                    idx, name = i, it.get("name") or ""
                    break
            self.lbl_ptest.configure(text="命中：%s" % (name or "第 %d 条" % idx),
                                     foreground=OK)
            self._write(self.txt_vault,
                        "第 %d 个就对上了 → 第 %d 条「%s」：%s"
                        % (tried, idx, name or "未命名", pwd), "ok")
            if set_clipboard_text(pwd):
                self._write(self.txt_vault, "密码已复制到剪贴板", "muted")
                if self.var_vautoclear.get():
                    self._clip_value = pwd
                    self._schedule_clip_clear(60)
            # 这个密码被真实包验证过 → 按策略往前提，下次少试几个
            act, old, new = self.vault_promote(pwd)
            if act == "one":
                self._write(self.txt_vault,
                            "已把它从第 %d 位提到第 %d 位（下次早一步被试到）"
                            % (old, new), "ok")
            elif act == "top":
                self._write(self.txt_vault,
                            "已把它从第 %d 位提到第 1 位（下次第一个试它）" % old, "ok")
            elif new:
                self._write(self.txt_vault,
                            "命中次数 +1（现在是第 %d 位，排序策略：%s）"
                            % (new, PROMOTE_NAMES[self.promote_mode()]), "muted")
            self._status("找到密码了（已复制到剪贴板）", "ok")
        elif kind == "plain":
            self.lbl_ptest.configure(text="这个包没加密", foreground=MUTED)
            self._write(self.txt_vault, "这个压缩包没有密码，不用测", "warn")
            self._status("这个压缩包没加密", "warn")
        elif kind == "miss":
            self.lbl_ptest.configure(text="都不对（试了 %d 个）" % total, foreground=WARN)
            self._write(self.txt_vault, "%d 个密码都试过了，一个都不对" % total, "warn")
            self._status("%d 个密码都不对" % total, "warn")
        elif kind == "cancel":
            self.lbl_ptest.configure(text="已取消", foreground=MUTED)
            self._write(self.txt_vault, "已取消（试了 %d 个）" % tried, "muted")
        else:
            self.lbl_ptest.configure(text="测试失败", foreground=ERR)
            self._write(self.txt_vault, "测试失败：%s" % pwd, "err")
            self._status("密码测试失败", "err")

    def vault_pick(self, var):
        if not self.vault:
            messagebox.showinfo(APP_NAME, "密码库是空的，先点【新增】存一个，或者填完密码点【存入密码库】")
            return
        pwd = _VaultPicker(self, self.vault).pick()
        if pwd is not None:
            var.set(pwd)
            self._vault_saved()

    def vault_import_winrar(self):
        """把 WinRAR「整理密码」里的密码一键导进来"""
        if self.busy:
            return
        self._set_busy(True)
        self._write(self.txt_vault, "=== 从 WinRAR 导入 ===")

        def log(m, tag=None):
            self.q.put(("log", self.txt_vault, m, tag))

        finished = {"v": False}

        def work():
            try:
                items = winrar_read_organizer(log=log)
                if not finished["v"]:
                    self.q.put(("winrar_items", items))
            except Exception as e:
                if not finished["v"]:
                    self.q.put(("log", self.txt_vault, "导入失败：%s" % e, "err"))
                    self.q.put(("done", "winrar", None))
            finally:
                finished["v"] = True

        t = threading.Thread(target=work, daemon=True)
        t.start()

        # 整体看门狗：即使后台线程因某种原因卡住，也最多 90 秒后恢复界面并提示，
        # 绝不会让窗口一直「无响应」。
        def watchdog(left):
            if finished["v"] or not self.busy:
                return
            if left <= 0:
                finished["v"] = True
                self._write(self.txt_vault,
                            "导入超时：WinRAR 响应太慢或窗口被挡住了，请手动打开"
                            "「整理密码」窗口后再试", "err")
                self._set_busy(False)
                return
            self.after(1000, watchdog, left - 1)
        self.after(1000, watchdog, 90)

    def _merge_winrar_items(self, items):
        have = {i["pwd"] for i in self.vault}
        fresh = [i for i in items if i["pwd"] not in have]
        if not items:
            self._write(self.txt_vault, "WinRAR 里没有读到任何密码", "warn")
        elif not fresh:
            self._write(self.txt_vault,
                        "WinRAR 里的 %d 条密码都已经在库里了，没有新增" % len(items), "muted")
        else:
            self.vault.extend(fresh)
            ok, msg = vault_save(self.vault)
            self._write(self.txt_vault,
                        "已导入 %d 条（跳过 %d 条重复）" % (len(fresh), len(items) - len(fresh)),
                        "ok" if ok else "err")
            if not ok:
                self._write(self.txt_vault, msg, "err")
            self._write(self.txt_vault,
                        "提示：WinRAR 里没设标签的记录，导入后名称是空的，"
                        "可以点【编辑】补个好记的名字。", "muted")
        self.vault_refresh()

    def vault_do_import(self):
        f = filedialog.askopenfilename(
            title="从 JSON 导入密码库",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if not f:
            return
        try:
            items = vault_import(f)
        except Exception as e:
            messagebox.showerror(APP_NAME, "导入失败：%s" % e)
            return
        if not items:
            messagebox.showinfo(APP_NAME, "这个文件里没有可用的密码条目")
            return
        if messagebox.askyesno(APP_NAME, "导入 %d 条密码，是否覆盖现有密码库？\n"
                                         "（选“否”则合并进现有列表）" % len(items)):
            self.vault = items
        else:
            have = {i["pwd"] for i in self.vault}
            for i in items:
                if i["pwd"] not in have:
                    self.vault.append(i)
                    have.add(i["pwd"])
        self._vault_saved()

    def vault_do_export(self):
        f = filedialog.asksaveasfilename(
            title="导出密码库（明文 JSON，用完请删除）",
            defaultextension=".json", initialfile="passwords.json",
            filetypes=[("JSON 文件", "*.json")])
        if not f:
            return
        try:
            vault_export(self.vault, f)
        except Exception as e:
            messagebox.showerror(APP_NAME, "导出失败：%s" % e)
            return
        self._write(self.txt_vault, "已导出到 %s（明文，请注意保管）" % f, "warn")

    # ---------------------------------------- 剪贴板自动清理
    def _schedule_clip_clear(self, secs):
        if self._clip_timer is not None:
            try:
                self.after_cancel(self._clip_timer)
            except Exception:
                pass
        self._clip_timer = self.after(int(secs * 1000), self._clip_clear_now)

    def _clip_clear_now(self):
        self._clip_timer = None
        if not self._clip_value:
            return
        cur = get_clipboard_text(tries=10)
        if cur is None:
            self._write(self.txt_vault, "无法确认剪贴板内容，跳过自动清空", "muted")
        elif cur == self._clip_value:
            clear_clipboard()
            self._write(self.txt_vault, "已自动清空剪贴板上的密码", "muted")
        self._clip_value = None

    # -------------------------------------------------- 调度
    def _set_busy(self, b):
        self.busy = b
        state = "disabled" if b else "normal"
        try:
            self.btn_go.configure(state=state)
            self.btn_extract.configure(state=state)
            self.btn_unzip.configure(state=state)
            if hasattr(self, "btn_vwinrar"):
                self.btn_vwinrar.configure(state=state)
            for nm in ("btn_vtest", "btn_vtest_pick"):
                if hasattr(self, nm):
                    getattr(self, nm).configure(state=state)
            if hasattr(self, "btn_rn_apply") and not b:
                self.rn_refresh_plan()      # 恢复按“是否有可改文件”决定可用性
        except Exception:
            pass
        # 空闲时把进度条换成和背景同色的样式，版面上不留一条空槽
        pstyle = "TProgressbar" if b else "Idle.TProgressbar"
        for name in ("pb_pack", "pb_unpack"):
            pb = getattr(self, name, None)
            try:
                if pb is not None:
                    pb.configure(style=pstyle)
            except Exception:
                pass
        self._status("处理中…" if b else "就绪", "busy" if b else "info")

    def _drain(self):
        try:
            while True:
                item = self.q.get_nowait()
                self._handle(item)
        except queue.Empty:
            pass
        self.after(60, self._drain)

    def _handle(self, item):
        kind = item[0]
        if kind == "log":
            _, w, msg, tag = (list(item) + [None])[:4]
            self._write(w, msg, tag)
        elif kind == "prog":
            _, pb, cur, tot, phase = item
            if tot:
                pb["value"] = cur * 100.0 / tot
            pb.update_idletasks()
        elif kind == "cands":
            _, res, path = item
            for r in res:
                self._tree_insert(self.tree, (r["kind"], r["start"],
                                              human_size(r["size"]), r["note"]))
            kids = self.tree.get_children()
            if kids:
                self.tree.selection_set(kids[0])
                self._select_cand(self.tree.item(kids[0], "values"))
        elif kind == "winrar_items":
            self._merge_winrar_items(item[1])
            self._set_busy(False)
        elif kind == "done":
            _, what, result = item
            self._set_busy(False)
            if result and what == "pack":
                self.pb_pack["value"] = 100
                if messagebox.askyesno(APP_NAME, "伪装完成：\n%s\n\n是否现在播放/打开验证一下？"
                                       % result):
                    try:
                        os.startfile(result)
                    except Exception:
                        pass
            elif result and what == "extract":
                if messagebox.askyesno(APP_NAME, "已提取到：\n%s\n\n是否打开所在文件夹？" % result):
                    try:
                        os.startfile(os.path.dirname(result))
                    except Exception:
                        pass
            elif result and what == "unzip":
                if messagebox.askyesno(APP_NAME, "已解压到：\n%s\n\n是否打开文件夹？" % result):
                    try:
                        os.startfile(result)
                    except Exception:
                        pass
            elif what == "ptest":
                self._after_ptest(result)
        elif kind == "update":
            # 3.5：启动自动检查有结果 → 刷新「GitHub 与更新」页 + 状态栏提示
            self._apply_update_info(item[1] if len(item) > 1 else None, manual=False)
        elif kind == "update_check":
            # 3.5：手动【检查更新】的结果（None = 连不上 GitHub）
            self._apply_update_info(item[1] if len(item) > 1 else None, manual=True)
        elif kind == "update_prog":
            # 3.5：下载进度（done / total 字节）
            try:
                done, total = int(item[1] or 0), int(item[2] or 0)
                pct = (done * 100.0 / total) if total else 0
                self.pb_up["value"] = max(0, min(100, pct))
                self.lbl_up_state.configure(
                    text="正在从 GitHub 下载… %s / %s（%.0f%%）"
                         % (human_size(done), human_size(total) if total else "?",
                            pct if total else 0))
            except Exception:
                pass
        elif kind == "update_dl_done":
            self._finish_update_download(item[1], item[2], item[3])
        elif kind == "update_dl_fail":
            self._update_failed(str(item[1]) if len(item) > 1 else "未知错误")


# ================================================================ CLI

def cli(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="disguise_app.py",
                                 description="文件伪装器 / File Disguiser（命令行模式）")
    sub = ap.add_subparsers(dest="cmd")

    p1 = sub.add_parser("pack", help="把内容打包并伪装进载体")
    p1.add_argument("carrier", help="载体文件（mp4/jpg...）")
    p1.add_argument("payload", nargs="+", help="要隐藏的文件/文件夹")
    p1.add_argument("-o", "--out", required=True, help="输出文件")
    p1.add_argument("-p", "--password", default=None)
    p1.add_argument("--aes", action="store_true")

    p2 = sub.add_parser("detect", help="检测伪装文件里嵌入的压缩包")
    p2.add_argument("file")

    p3 = sub.add_parser("extract", help="提取嵌入的压缩包")
    p3.add_argument("file")
    p3.add_argument("-o", "--out", required=True)
    p3.add_argument("--start", type=int, default=None, help="手工指定偏移；不填则自动检测")

    p4 = sub.add_parser("unzip", help="直接解压嵌入的压缩包")
    p4.add_argument("file")
    p4.add_argument("-d", "--dir", required=True)
    p4.add_argument("-p", "--password", default=None)

    p5 = sub.add_parser("winrar", help="WinRAR 联动：看它开着哪个包 / 试密码 / 填回去")
    p5.add_argument("--state", action="store_true", help="只打印当前 WinRAR 状态（JSON）")
    p5.add_argument("--archive", default=None, help="要试的压缩包；不填就自动认")
    p5.add_argument("--crack", action="store_true", help="拿密码库逐个试")
    p5.add_argument("--feed", action="store_true", help="试出来后填进 WinRAR 的密码框")
    p5.add_argument("--extract-to", default=None, help="试出来后解压到这个文件夹")

    # 只读诊断：密码库在哪、有几条、用的是本地文件还是 exe 内置那份
    sub.add_parser("vault", help="看密码库状态（路径 / 条数 / 来自本地文件还是 exe 内置）")

    # 3.3 新增：一键解压 / 单独试密码 / 批量改名（CLI 也能全套跑）
    p6 = sub.add_parser("unpack", help="一键解压：嗅探 + 自动用密码库试密码 + 递归内层包/分卷")
    p6.add_argument("file")
    p6.add_argument("-d", "--dir", required=True, help="解压到哪个目录")
    p6.add_argument("-p", "--password", action="append", default=[], help="额外先试的密码，可写多次")

    p7 = sub.add_parser("crack", help="用密码库试出一个压缩包的密码（加 -d 直接解压）")
    p7.add_argument("file")
    p7.add_argument("-d", "--dir", default=None, help="试出来后解压到这个目录")
    p7.add_argument("-p", "--password", action="append", default=[], help="额外先试的密码，可写多次")

    p8 = sub.add_parser("rename", help="批量改名：删文字 / 统一后缀（默认只预览，--apply 才真改）")
    p8.add_argument("paths", nargs="+", help="文件，或目录（目录只取其中文件，不含子目录）")
    p8.add_argument("--strip", action="append", default=[], help="要删掉的文字，可写多次")
    p8.add_argument("--ext", default="", help="统一改成的后缀（不改就空着）")
    p8.add_argument("--match-case", action="store_true", help="区分大小写")
    p8.add_argument("--name-only", action="store_true", help="只改主文件名，不动后缀")
    p8.add_argument("--auto-index", action="store_true", help="重名时自动加 (1)(2)")
    p8.add_argument("--apply", action="store_true", help="真的执行改名（不加只预览）")

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0

    if a.cmd == "vault":
        vp = vault_path()
        items, err, parked = vault_load_safe()
        # 输出保持 ASCII 键值，方便脚本（和测试）直接 grep
        print("path   : %s" % vp)
        print("exists : %s" % ("yes" if os.path.isfile(vp) else "no"))
        print("source : %s" % vault_source())
        print("items  : %d" % len(items))
        print("journal: %s" % ("yes" if _journal_read() is not None else "no"))
        if err:
            print("error  : %s" % err)
        if parked:
            print("parked : %s" % parked)
        return 0

    if a.cmd == "pack":
        pack(a.carrier, a.payload, a.out, password=a.password, aes=a.aes,
             log=lambda m: print("  " + m))
        print("完成：" + a.out)
        return 0

    if a.cmd == "detect":
        res = detect_all(a.file)
        if not res:
            print("未发现嵌入的压缩包")
            return 1
        for r in res:
            print("%-5s 偏移=%-12d 大小=%-12s %s" % (r["kind"], r["start"],
                                                 human_size(r["size"]), r["note"]))
        return 0

    if a.cmd == "extract":
        start = a.start
        if start is None:
            res = detect_all(a.file)
            if not res:
                print("未发现嵌入的压缩包，可用 --start 手工指定偏移")
                return 1
            start = res[0]["start"]
            print("自动定位：偏移 %d（%s）" % (start, res[0]["kind"]))
        copy_range(a.file, start, a.out)
        print("已提取：" + a.out)
        return 0

    if a.cmd == "unzip":
        res = detect_all(a.file)
        if res and res[0]["kind"] == "zip":
            ok, msg = extract_zip(a.file, a.dir, password=a.password)
            if not ok:
                ok, msg = extract_with_7z(a.file, a.dir, password=a.password)
            print(msg)
            return 0 if ok else 1
        if res:
            ok, msg = extract_with_7z(a.file, a.dir, password=a.password)
            print(msg)
            return 0 if ok else 1
        print("未发现嵌入的压缩包")
        return 1

    if a.cmd == "unpack":
        items, _err, _parked = vault_load_safe()
        pwds = dedup_passwords(list(a.password or []) + dedup_passwords(items))

        def _ulog(m, tag=None):
            print("  " + str(m))

        res = smart_unpack(a.file, a.dir, passwords=pwds, log=_ulog)
        if res["ok"]:
            print("完成：%s（共解开 %d 层%s）" % (
                a.dir, res["layers"],
                ("，密码：" + res["hit"]) if res["hit"] else "，未加密"))
            return 0
        print("失败：%s" % (res.get("msg") or "未知原因"))
        return 1

    if a.cmd == "crack":
        items, _err, _parked = vault_load_safe()
        pwds = dedup_passwords(list(a.password or []) + dedup_passwords(items))
        print("试 %s（%d 个候选密码）" % (a.file, len(pwds)))

        def _clog(m, tag=None):
            print("  " + m)

        st, pwd, tried = crack_archive_password(a.file, pwds, log=_clog)
        if st == PT_ERR:
            print("打不开：%s" % pwd)
            return 1
        if st == "miss":
            print("%d 个密码都不对" % tried)
            return 1
        if st == "cancel":
            print("已取消")
            return 1
        if not pwd:
            print("这个包没加密")
        else:
            print("第 %d 个命中：%s" % (tried, pwd))
        if a.dir:
            ok, msg = _extract_archive_file(a.file, a.dir, pwd or None)
            print(msg)
            return 0 if ok else 1
        return 0

    if a.cmd == "rename":
        opts = {"words": list(a.strip or []), "match_case": a.match_case,
                "name_only": a.name_only, "ext": a.ext, "auto_index": a.auto_index}
        paths = []
        for p in a.paths:
            if os.path.isdir(p):
                paths += [os.path.join(p, x) for x in sorted(os.listdir(p))
                          if os.path.isfile(os.path.join(p, x))]
            elif os.path.isfile(p):
                paths.append(p)
        if not paths:
            print("没有找到文件")
            return 1
        plan = rename_plan(paths, opts)
        n_ok = 0
        for r in plan:
            flag = "OK " if r["status"] == RN_OK else "--- "
            print("%s%s -> %s  [%s%s]" % (flag, r["old"], r["new"], r["status"],
                                          ("：" + r["note"]) if r["note"] else ""))
            if r["status"] == RN_OK:
                n_ok += 1
        if not a.apply:
            print("预览完成：%d 个可改（加 --apply 执行）" % n_ok)
            return 0
        ok, errs = rename_execute(plan, log=lambda m: print("  " + m))
        print("已改名 %d 个%s" % (len(ok), ("，失败 %d 个" % len(errs)) if errs else ""))
        return 1 if errs else 0

    if a.cmd == "winrar":
        st = find_winrar_state()
        if a.state or not (a.crack or a.feed or a.extract_to):
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        archive = a.archive or st["archive"]
        if not archive:
            print("认不出 WinRAR 正在开哪个包，用 --archive 指定一个")
            return 1
        _items, _err, _parked = vault_load_safe()
        if _err:
            print("密码库解不开：%s（%s）" % (_err, vault_path()))
            if _parked:
                print("原文件已改名存档为：%s" % _parked)
            return 1
        pwds = dedup_passwords(_items)
        if not pwds:
            print("密码库是空的（%s）" % vault_path())
            return 1
        print("试 %s（%d 个候选密码）" % (archive, len(pwds)))

        def _log(m, tag=None):
            print("  " + m)

        kind, pwd, tried = crack_archive_password(archive, pwds, log=_log)
        if kind == PT_ERR:
            print("打不开：%s" % pwd)
            return 1
        if kind == "miss":
            print("%d 个密码都不对" % tried)
            return 1
        if not pwd:
            print("这个包没加密")
            return 0
        print("第 %d 个命中：%s" % (tried, pwd))
        set_clipboard_text(pwd)
        print("密码已复制到剪贴板")
        # 命中了就把这条在库里往前挪（策略取 settings.json 里的 vault_promote）
        try:
            items = vault_load()
            mode = load_settings().get("vault_promote") or "one"
            act, old, new = promote_in_vault(items, pwd, mode)
            if act:
                vault_save(items)
                print("已在密码库里把它从第 %d 位提到第 %d 位" % (old, new))
        except Exception as e:
            print("（调整密码库顺序失败：%s）" % e)
        if a.feed:
            ok, msg = deliver_password_to_winrar(pwd)
            print(msg)
            if not ok:
                return 1
        if a.extract_to:
            ext = os.path.splitext(archive)[1].lower()
            if ext == ".rar":
                ok, msg = extract_with_unrar(archive, a.extract_to, pwd)
            else:
                ok, msg = extract_with_7z(archive, a.extract_to, pwd)
            print(msg)
            return 0 if ok else 1
        return 0
    return 0


def main():
    if len(sys.argv) > 1:
        return cli(sys.argv[1:])
    # 3.2：同一份 exe 只许开一个界面（不然两个窗口改同一个库，后退出那个覆盖前一个）
    mutex = _acquire_single_instance()
    if mutex is None:
        _activate_existing_window()
        return 0
    # 3.2：启动时从 journal 恢复上次没写回 exe 的改动（崩溃/被杀/helper 失败）
    _recover_pending_on_start()
    app = DisguiserApp()
    try:
        app.mainloop()
    finally:
        # 3.1：退出前把待提交的密码库（.self.tmp）交还给 exe。
        # helper 会等这个进程退干净、exe 解锁后再替换，这里只负责拉起它。
        # 3.2：连拉起都没成（缺助手/目录不可写）就用弹窗说清楚，journal 里还有一份兜底。
        had_pending = _pending_self_items is not None
        launched = _commit_self_if_pending()
        if had_pending and not launched:
            _notify_commit_failed()
    return 0


if __name__ == "__main__":
    sys.exit(main())
