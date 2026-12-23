# -*- coding: utf-8 -*-
import ctypes, os, sys, time, threading, faulthandler
faulthandler.dump_traceback_later(30, exit=True)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
import disguise_app as D

u = ctypes.windll.user32
try:
    os.system('taskkill /F /IM WinRAR.exe >nul 2>&1')
except Exception:
    pass
time.sleep(1)

def run():
    print("[t] 开始 winrar_read_organizer", flush=True)
    items = D.winrar_read_organizer(log=lambda m: print("[log]", m, flush=True))
    print("[t] 返回", items, flush=True)

t = threading.Thread(target=run, daemon=True)
t.start()
t.join(timeout=35)
print(">>> 主线程 join 返回，alive =", t.is_alive(), "<<<", flush=True)
