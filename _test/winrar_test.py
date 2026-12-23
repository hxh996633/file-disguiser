# -*- coding: utf-8 -*-
"""真机验证密码自动填入 WinRAR

正例：造加密 RAR -> WinRAR 执行解压并弹出密码框 -> 自动填入正确密码 -> 文件真的被解出来
反例：填入错误密码 -> 文件解不出来（说明密码确实被交给 WinRAR 校验了）
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import disguise_app as D

WORK = os.path.join(HERE, "rarwork")
RAR = r"C:\Program Files\WinRAR\Rar.exe"
WINRAR = r"C:\Program Files\WinRAR\WinRAR.exe"
PWD = "RarPass-2026-中文"
SRC_NAME = "机密.txt"
SRC_BODY = "这是加密 RAR 里的内容，用来验证密码自动填入。\n"

u = ctypes.windll.user32


def kill_winrar():
    for _ in range(3):
        subprocess.run(["taskkill", "/F", "/IM", "WinRAR.exe"],
                       capture_output=True, **D.no_window_kwargs())
        time.sleep(0.4)


def make_rar(tag):
    root = os.path.join(WORK, tag)
    if os.path.isdir(root):
        shutil.rmtree(root)
    os.makedirs(os.path.join(root, "src"), exist_ok=True)
    out = os.path.join(root, "out")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(root, "src", SRC_NAME), "w", encoding="utf-8") as f:
        f.write(SRC_BODY)
    arc = os.path.join(root, "secret.rar")
    # -hp 连文件名一起加密，任何操作都会先弹密码框
    r = subprocess.run([RAR, "a", "-hp" + PWD, "-ep", arc,
                        os.path.join(root, "src", SRC_NAME)],
                       capture_output=True, **D.no_window_kwargs())
    assert r.returncode == 0 and os.path.isfile(arc), "加密 RAR 没造出来"
    return arc, root, out


def wait_dialog(timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r = D.find_password_dialog()
        if r["hwnd"]:
            return r
        time.sleep(0.4)
    return None


def run_case(tag, pwd, expect_extracted):
    arc, root, out = make_rar(tag)
    print("\n===== %s：%s密码 =====" % (tag, "正确" if expect_extracted else "错误"))
    subprocess.Popen([WINRAR, "x", "-o+", arc, out + os.sep])
    d = wait_dialog()
    if not d:
        print("   ✘ 没等到密码框")
        return False
    print("   密码框：", d["desc"])
    ok, msg = D.deliver_password_to_archiver(pwd)
    print("   投递：", msg)
    if not ok:
        return False

    target = os.path.join(out, SRC_NAME)
    for _ in range(60):
        time.sleep(0.5)
        if os.path.isfile(target):
            break
    got = os.path.isfile(target)
    print("   解压结果：", "成功 ✔" if got else "没有文件 ✘")
    if got:
        body = open(target, encoding="utf-8").read()
        print("   内容一致：", "是 ✔" if body == SRC_BODY else "否 ✘")
        if body != SRC_BODY:
            return False
    kill_winrar()
    return got == expect_extracted


def main():
    ok1 = run_case("good", PWD, True)
    ok2 = run_case("bad", "错误的密码-UsedForNegativeTest", False)
    print("\n正例（正确密码能解压）:", "通过 ✔" if ok1 else "失败 ✘")
    print("反例（错误密码解不开）:", "通过 ✔" if ok2 else "失败 ✘")
    if ok1 and ok2:
        print("\n密码自动填入 WinRAR 验证通过 ✔")
        return
    sys.exit(1)


if __name__ == "__main__":
    main()
