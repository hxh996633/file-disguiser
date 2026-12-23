# -*- coding: utf-8 -*-
"""探测：当前 Windows 账户还能不能解开 dist\\passwords.dat（FDENC1 / DPAPI）。

只读，不改任何文件。
"""
import os
import sys
import ctypes
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(ROOT, "dist", "passwords.dat")
ENC_MAGIC = b"FDENC1"


def dpapi_unprotect(data):
    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    fn = crypt32.CryptUnprotectData
    fn.restype = wintypes.BOOL
    fn.argtypes = [ctypes.POINTER(BLOB), wintypes.LPCWSTR,
                   ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, ctypes.POINTER(BLOB)]
    blob_in = BLOB(len(data), ctypes.cast(
        ctypes.create_string_buffer(data, len(data)),
        ctypes.POINTER(ctypes.c_char)))
    keep = blob_in.pbData
    blob_out = BLOB()
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0,
            ctypes.byref(blob_out))
    if not ok:
        err = ctypes.windll.kernel32.GetLastError()
        return None, "CryptUnprotectData 失败，GetLastError=%d（0x%08X）" % (err, err)
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData), ""
    finally:
        kernel32.LocalFree(blob_out.pbData)
        del keep


def main():
    if not os.path.isfile(P):
        print("没有这个文件：%s" % P)
        return 2
    raw = open(P, "rb").read()
    print("文件：%s" % P)
    print("大小：%d 字节" % len(raw))
    print("文件头：%r" % raw[:6])
    if not raw.startswith(ENC_MAGIC):
        print("不是 DPAPI 加密格式，无需解密。")
        return 0
    dec, err = dpapi_unprotect(raw[6:])
    if dec is None:
        print("解不开：%s" % err)
        return 1
    print("解密成功，明文 %d 字节" % len(dec))
    txt = dec.decode("utf-8", "replace")
    print("前 300 字：%s" % txt[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
