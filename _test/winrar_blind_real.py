# -*- coding: utf-8 -*-
"""盲试真机验证：不告诉程序包在哪，直接把密码一条条喂给 WinRAR。

必须在**同一个进程**里跑完「造包 → 拉 WinRAR → 等密码框 → 盲试 → 验证」，
否则 bash 工具的 job object 会把这个 GUI 子进程一起收掉。
"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import disguise_app as D

RAR = r"C:\Program Files\WinRAR\Rar.exe"
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
PWD = "PWD_Blind#2024"

ok_cnt = 0
fail = []


def chk(cond, msg):
    global ok_cnt
    if cond:
        ok_cnt += 1
        print("  [ok] " + msg)
    else:
        fail.append(msg)
        print("  [FAIL] " + msg)


def main():
    tmp = tempfile.mkdtemp(prefix="fd_blind2_")
    src = os.path.join(tmp, "in.txt")
    with open(src, "w", encoding="utf-8") as f:
        f.write("hello blind try\n")
    arc = os.path.join(tmp, "blind2.rar")
    r = subprocess.run([RAR, "a", "-hp" + PWD, "-y", arc, src],
                       capture_output=True, text=True, errors="ignore",
                       creationflags=0x08000000)
    print("造包 rc=%s %s" % (r.returncode, (r.stdout or "")[-120:].strip()))
    chk(os.path.exists(arc), "测试包已生成 %s" % arc)

    p = subprocess.Popen([WINRAR, arc])
    print("WinRAR pid=%s" % p.pid)
    dlg = {"hwnd": 0}
    for _ in range(60):
        time.sleep(0.2)
        d = D._winrar_pwd_dialog()
        if d["hwnd"]:
            dlg = d
            break
    chk(bool(dlg["hwnd"]), "WinRAR 密码框已弹出 hwnd=%s" % dlg["hwnd"])
    if not dlg["hwnd"]:
        p.terminate()
        return

    # 关键：不调 find_winrar_state，不告诉他包在哪
    logs = []
    t0 = time.time()
    kind, pwd, tried = D.winrar_blind_try(
        ["wrong-one", "wrong-two", PWD, "wrong-three"],
        log=lambda s, t=None: (logs.append(s), print("    " + s)))
    dt = time.time() - t0
    print("== 盲试结果 == %s %r 试了 %d 条 耗时 %.1fs" % (kind, pwd, tried, dt))
    chk(kind == "ok" and pwd == PWD and tried == 3,
        "三条内试中，返回 (%s, %r, %d)" % (kind, pwd, tried))

    time.sleep(1.2)
    still = D._winrar_pwd_dialog()
    chk(not still["hwnd"], "密码对了之后密码框自己消失（WinRAR 认了这个密码）")

    # 主窗口标题应该变成包名
    title = ""
    for h in D._top_windows():
        if D._win_proc_name(h) == "winrar.exe" and D._win_class(h) == "WinRarWindow":
            title = D._win_text(h)
            break
    print("主窗口标题: %r" % title)
    chk("blind2.rar" in title, "主窗口已打开该包（标题含 blind2.rar）")

    # 再验一次：全错密码应当返回 miss，而不是误判成 ok
    p.terminate()
    time.sleep(0.8)
    p2 = subprocess.Popen([WINRAR, arc])
    for _ in range(60):
        time.sleep(0.2)
        if D._winrar_pwd_dialog()["hwnd"]:
            break
    t_all = time.time()
    kind2, pwd2, tried2 = D.winrar_blind_try(["bad-a", "bad-b"],
                                             log=lambda s, t=None: None)
    dt_all = time.time() - t_all
    print("== 全错结果 == %s %r 试了 %d 条 耗时 %.2fs（%.2fs/条）" % (
        kind2, pwd2, tried2, dt_all, dt_all / max(tried2, 1)))
    chk(kind2 == "miss" and tried2 == 2, "全错的密码返回 miss，没误报")
    # 3.4：盲试提速后每条错密码约 0.2 秒（旧版约 1.1 秒）。留足波动余量，2 条应在 1 秒内。
    chk(dt_all < 1.0, "2 条错密码盲试耗时 %.2fs < 1.0s（3.4 提速生效）" % dt_all)
    p2.terminate()

    # 6. .7z：错一次 WinRAR 就不给第二次机会 —— 必须如实报错，不能谎报「全试过了」
    print("\n== .7z 的止损行为 ==")
    tmp7 = tempfile.mkdtemp(prefix="fd_blind7_")
    src7 = os.path.join(tmp7, "in.txt")
    open(src7, "w", encoding="utf-8").write("hello 7z\n")
    arc7 = os.path.join(tmp7, "blind7.7z")
    seven = D.find_7z()          # 用随包 7-Zip；本机不一定装了系统 7-Zip
    subprocess.run([seven, "a", "-t7z", "-mhe=on", "-p" + PWD, arc7, src7],
                   capture_output=True, creationflags=0x08000000)
    chk(os.path.isfile(arc7), "造好 .7z 加密包")

    p3 = subprocess.Popen([WINRAR, arc7])
    for _ in range(60):
        time.sleep(0.2)
        if D._winrar_pwd_dialog()["hwnd"]:
            break
    chk(bool(D._winrar_pwd_dialog()["hwnd"]), ".7z 密码框已弹出")
    kind3, msg3, tried3 = D.winrar_blind_try(
        ["wrong-a", "wrong-b", PWD], log=lambda s, t=None: None)
    print("== .7z 盲试 == %s / 试了 %d 条 / %s" % (kind3, tried3, (msg3 or "")[:60]))
    chk(kind3 == D.PT_ERR, "框不再重弹时返回 err（不能谎报 miss）")
    chk("错一次" in (msg3 or "") or "第二次" in (msg3 or ""),
        "错误说明解释了为什么停下")
    chk(tried3 <= 1, "只投了 %d 条就止损（没有傻试 3 条）" % tried3)
    p3.terminate()

    print("\n通过 %d 项，失败 %d 项" % (ok_cnt, len(fail)))
    for f in fail:
        print("  FAIL: " + f)


if __name__ == "__main__":
    main()
