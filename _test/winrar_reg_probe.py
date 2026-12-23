# -*- coding: utf-8 -*-
"""探查 WinRAR 在注册表里的密码存储结构（只打印形态，不打印密码本身）"""
import sys
import winreg

BASE = r"Software\WinRAR"


def walk(path, depth=0):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, BASE + "\\" + path)
    except OSError as e:
        print("  " * depth + path, "->", e)
        return
    i = 0
    while True:
        try:
            name, val, vtype = winreg.EnumValue(key, i)
        except OSError:
            break
        i += 1
        if isinstance(val, bytes):
            desc = "bytes[%d] hex=%s" % (len(val), val[:24].hex())
        elif isinstance(val, str):
            desc = "str len=%d head=%r" % (len(val), val[:8])
        else:
            desc = repr(val)
        print("  " * depth + "值 %-28s type=%s %s" % (name or "(默认)", vtype, desc))
    j = 0
    while True:
        try:
            sub = winreg.EnumKey(key, j)
        except OSError:
            break
        j += 1
        print("  " * depth + "[子键] " + sub)
        walk(path + "\\" + sub, depth + 1)


print("HKCU\\" + BASE)
walk("")
