# -*- coding: utf-8 -*-
"""跨进程验证：本进程写入剪贴板 -> 退出 -> 由另一个新进程读取"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
sys.path.insert(0, os.path.dirname(HERE))

READER = (
    "import tkinter as tk\n"
    "r=tk.Tk(); r.withdraw()\n"
    "print(repr(r.clipboard_get()))\n"
    "r.destroy()\n"
)

if sys.argv[1:2] == ["write"]:
    import disguise_app as D
    ok = D.set_clipboard_text("跨进程密码-Test#42-中文")
    print("写入结果:", ok)
    sys.exit(0)

# 阶段一：写入并退出
subprocess.run([PY, os.path.abspath(__file__), "write"], check=True)
# 阶段二：新进程读取
r = subprocess.run([PY, "-c", READER], capture_output=True)
print("新进程读到的剪贴板:", r.stdout.decode("utf-8", "ignore").strip())
if r.stderr:
    print("stderr:", r.stderr.decode("utf-8", "ignore")[-300:])
