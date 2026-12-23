# -*- coding: utf-8 -*-
"""救「换电脑后打不开」的老密码库（FDENC1 = 账户级 DPAPI）。

背景：v2.8 之前密码库用 CryptProtectData(账户级) 写盘，头是 FDENC1。
文件能拷走，但**钥匙留在原来那台机器**：用户 masterkey + 那个账户的 Windows 密码。
所以只要还能拿到旧系统盘（哪怕只能读），本脚本就能离线把库解出来，
再写成 v2.9 的明文格式（FDPW2），直接放回 dist/ 就能用。

关键点（踩过的坑）：
  * 用户 masterkey 的密码派生**必须有 SID 参与**：
        pwdhash = SHA1(密码的 UTF-16LE)
        key     = HMAC-SHA1(pwdhash, (SID + "\\0") 的 UTF-16LE)
    少了 SID 这一步，任何密码都解不开（会误判成"密码记错了"）。
  * masterkey 文件的密码派生：
        PBKDF2(key, salt, rounds, 48, HMAC-SHA512) -> 前32字节 AES 密钥 + 后16字节 IV
  * 明文结构 144 字节 = salt[16] + hmac[64] + key[64]，取末尾 64 字节当 masterkey。

用法：
    python legacy_vault_rescue.py <旧库文件> <旧系统 Users\\X\\...\\Microsoft\\Protect 目录> <Windows 密码> [输出文件]

示例：
    python legacy_vault_rescue.py \
        "dist\\passwords.dat.locked-20261210-224759" \
        "E:\\Users\\Administrator\\AppData\\Roaming\\Microsoft\\Protect" \
        "1" "dist\\passwords.dat"

依赖：pycryptodome（pip install pycryptodome）
"""
import os
import sys
import glob
import json
import uuid
import struct

from Cryptodome.Hash import HMAC, SHA1, SHA512
from Cryptodome.Cipher import AES
from Cryptodome.Util.Padding import unpad

# 算法表: (keylen, module, mode, ivlen, blocksize)
ALG = {
    0x8004: (20, SHA1, None, 0, 64),
    0x8009: (20, SHA512, None, 0, 64),
    0x800E: (16, SHA512, None, 0, 128),
    0x6603: (24, None, None, 8, 8),
    0x6610: (32, AES, AES.MODE_CBC, 16, 16),
}


def u32(d, o):
    return struct.unpack("<L", d[o:o + 4])[0]


def u64(d, o):
    return struct.unpack("<Q", d[o:o + 8])[0]


def parse_mkfile(data):
    return {
        "Version": u32(data, 0),
        "Guid": data[12:12 + 72],
        "Flags": u32(data, 92),
        "MasterKeyLen": u64(data, 96),
        "mk": data[128:128 + u64(data, 96)],
    }


def parse_masterkey(mk):
    return {
        "Version": u32(mk, 0),
        "Salt": mk[4:20],
        "Rounds": u32(mk, 20),
        "HashAlgo": u32(mk, 24),
        "CryptAlgo": u32(mk, 28),
        "data": mk[32:],
    }


def derive(passphrase, salt, keylen, count, hashmod):
    out = b""
    i = 1
    while len(out) < keylen:
        u = salt + struct.pack("!L", i)
        i += 1
        d = bytearray(HMAC.new(passphrase, u, hashmod).digest())
        for _ in range(count - 1):
            a = bytearray(HMAC.new(passphrase, bytes(d), hashmod).digest())
            d = bytearray(x ^ y for x, y in zip(d, a))
        out += bytes(d)
    return out[:keylen]


def pwd_key(password, sid):
    """用户 masterkey 的密码派生 —— SID 必须参与"""
    h = SHA1.new(password.encode("utf-16le")).digest()
    return HMAC.new(h, (sid + "\0").encode("utf-16le"), SHA1).digest()


def decrypt_masterkey(mk, key):
    hashmod = SHA1 if mk["HashAlgo"] == 0x8009 else ALG[mk["HashAlgo"]][1]
    kl, ivl = ALG[mk["CryptAlgo"]][0], ALG[mk["CryptAlgo"]][3]
    blob = derive(key, mk["Salt"], kl + ivl, mk["Rounds"], hashmod)
    pt = ALG[mk["CryptAlgo"]][1].new(
        blob[:kl], mode=ALG[mk["CryptAlgo"]][2], iv=blob[kl:kl + ivl]
    ).decrypt(mk["data"])
    keymat = pt[-64:]
    hk = HMAC.new(key, pt[:16], hashmod).digest()
    if HMAC.new(hk, keymat, hashmod).digest()[:ALG[mk["HashAlgo"]][0]] == \
            pt[16:16 + ALG[mk["HashAlgo"]][0]]:
        return keymat
    return None


def parse_blob(raw):
    o = 0
    b = {}
    b["Version"] = u32(raw, o); o += 4
    b["GuidCredential"] = raw[o:o + 16]; o += 16
    b["MasterKeyVersion"] = u32(raw, o); o += 4
    b["GuidMasterKey"] = raw[o:o + 16]; o += 16
    b["Flags"] = u32(raw, o); o += 4
    n = u32(raw, o); o += 4
    b["Description"] = raw[o:o + n]; o += n
    b["CryptAlgo"] = u32(raw, o); o += 4
    b["CryptAlgoLen"] = u32(raw, o); o += 4
    n = u32(raw, o); o += 4
    b["Salt"] = raw[o:o + n]; o += n
    n = u32(raw, o); o += 4
    b["HMacKey"] = raw[o:o + n]; o += n
    b["HashAlgo"] = u32(raw, o); o += 4
    b["HashAlgoLen"] = u32(raw, o); o += 4
    n = u32(raw, o); o += 4
    b["HMac"] = raw[o:o + n]; o += n
    n = u32(raw, o); o += 4
    b["Data"] = raw[o:o + n]; o += n
    b["SignLen"] = u32(raw, o); o += 4
    b["Sign"] = raw[o:o + b["SignLen"]]
    return b


def fixparity(k):
    out = b""
    for i in range(len(k)):
        t = bin(k[i])[2:].rjust(8, "0")
        out += bytes([int(t[:7] + ("1" if t[:7].count("1") % 2 == 0 else "0"), 2)])
    return out


def blob_derive_key(b, session_key):
    halgo = ALG[b["HashAlgo"]]
    dk = HMAC.new(session_key, digestmod=halgo[1]).digest() if len(session_key) > halgo[4] else session_key
    if len(dk) < ALG[b["CryptAlgo"]][0]:
        dk += b"\x00" * halgo[4]
        ipad = bytearray([i ^ 0x36 for i in bytearray(dk)][:halgo[4]])
        opad = bytearray([i ^ 0x5c for i in bytearray(dk)][:halgo[4]])
        dk = fixparity(halgo[1].new(bytes(ipad)).digest() + halgo[1].new(bytes(opad)).digest())
    return dk


def decrypt_blob(raw, b, key):
    halgo, calgo = ALG[b["HashAlgo"]], ALG[b["CryptAlgo"]]
    kh = SHA1.new(key).digest()
    sk = HMAC.new(kh, b["Salt"], halgo[1]).digest()
    dk = blob_derive_key(b, sk)
    cipher = calgo[1].new(dk[:calgo[0]], mode=calgo[2], iv=b"\x00" * calgo[3])
    try:
        pt = unpad(cipher.decrypt(b["Data"]), calgo[1].block_size)
    except Exception:
        return None
    to_sign = raw[20:len(raw) - len(b["Sign"]) - 4]
    kh2 = kh + b"\x00" * halgo[1].block_size
    ipad = bytearray([i ^ 0x36 for i in bytearray(kh2)][:halgo[1].block_size])
    opad = bytearray([i ^ 0x5c for i in bytearray(kh2)][:halgo[1].block_size])
    a = halgo[1].new(bytes(ipad)); a.update(b["HMac"])
    h1 = halgo[1].new(bytes(opad)); h1.update(a.digest()); h1.update(to_sign)
    h3 = HMAC.new(kh, b["HMac"], halgo[1]); h3.update(to_sign)
    if h1.digest() == b["Sign"] or h3.digest() == b["Sign"]:
        return pt
    return None


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 1
    vault_file, protect_dir, password = sys.argv[1], sys.argv[2], sys.argv[3]
    out_file = sys.argv[4] if len(sys.argv) > 4 else ""

    raw = open(vault_file, "rb").read()
    magic = raw[:6]
    print("库文件:", vault_file, "(%d bytes) 头=%r" % (len(raw), magic))
    if magic not in (b"FDENC1", b"FDENC2"):
        print("这个库不是 DPAPI 密文（%r），不需要救，直接读就行。" % magic)
        return 0

    b = parse_blob(raw[6:])
    want = b["GuidMasterKey"]
    print("需要的 masterkey:", str(uuid.UUID(bytes_le=want)))

    found = None
    for sid_dir in glob.glob(os.path.join(protect_dir, "S-1-5-*")):
        sid = os.path.basename(sid_dir)
        key = pwd_key(password, sid)
        for f in glob.glob(os.path.join(sid_dir, "*")):
            name = os.path.basename(f)
            if len(name) != 36 or not os.path.isfile(f):
                continue
            if uuid.UUID(name).bytes_le != want:
                continue
            print("命中 masterkey 文件，SID =", sid)
            mk = parse_masterkey(parse_mkfile(open(f, "rb").read())["mk"])
            found = decrypt_masterkey(mk, key)
            break
        if found:
            break

    if not found:
        print("失败：密码或 SID 不匹配，masterkey 解不开。"
              "（确认旧账户 Windows 密码；或该库属于别的账户）")
        return 2

    pt = decrypt_blob(raw[6:], b, found)
    if pt is None:
        print("失败：masterkey 解出来了，但库的签名不通过（库可能被改过）")
        return 3

    print("解出明文 %d 字节：%s" % (len(pt), pt[:80]))
    if out_file:
        tmp = out_file + ".tmp"
        open(tmp, "wb").write(b"FDPW2" + pt)
        os.replace(tmp, out_file)
        print("已写成 v2.9 明文库:", out_file)
    try:
        items = json.loads(pt.decode("utf-8"))["items"]
        print("条目数:", len(items))
    except Exception as e:
        print("（JSON 解析跳过：%s）" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
