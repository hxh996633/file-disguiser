# -*- coding: utf-8 -*-
"""端到端自测：伪装 -> 探测 -> 提取 -> 内容校验"""
import os
import sys
import hashlib
import shutil
import zipfile
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import disguise_app as D

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")


def md5(p, limit=None):
    h = hashlib.md5()
    with open(p, "rb") as f:
        left = limit
        while True:
            n = 1024 * 1024 if left is None else min(1024 * 1024, left)
            if n <= 0:
                break
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def setup():
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK)
    # 造内容
    src = os.path.join(WORK, "secret")
    os.makedirs(os.path.join(src, "sub"), exist_ok=True)
    with open(os.path.join(src, "说明.txt"), "w", encoding="utf-8") as f:
        f.write("这是一个测试文件。\n中文内容测试。\n")
    with open(os.path.join(src, "sub", "data.bin"), "wb") as f:
        f.write(os.urandom(300 * 1024))
    with open(os.path.join(src, "photo.jpg"), "wb") as f:
        f.write(os.urandom(120 * 1024))
    return src


def main():
    src = setup()
    carrier = os.path.join(HERE, "carrier.jpg")
    shutil.copyfile(r"C:\Windows\Web\Wallpaper\Windows\img0.jpg", carrier)
    carrier_size = os.path.getsize(carrier)
    carrier_md5 = md5(carrier)
    print("载体: %s  %d bytes  md5=%s" % (carrier, carrier_size, carrier_md5[:12]))

    out = os.path.join(WORK, "disguised.jpg")
    logs = []
    D.pack(carrier, [src], out, log=logs.append)
    print("--- 打包日志 ---")
    for l in logs:
        print("   " + l)

    assert os.path.isfile(out), "输出文件不存在"
    print("\n[1] 载体前缀完整性: ", end="")
    assert md5(out, carrier_size) == carrier_md5, "载体被破坏！"
    print("OK（前 %d 字节与原始图片完全一致，图片可正常打开）" % carrier_size)

    print("[2] 文件体积: %d -> %d（+%d）" % (
        carrier_size, os.path.getsize(out), os.path.getsize(out) - carrier_size))

    print("[3] 自动探测: ")
    cands = D.detect_all(out)
    for c in cands:
        print("      %-5s start=%-10d size=%-10d %s" % (c["kind"], c["start"],
                                                      c["size"], c["note"]))
    assert cands, "没有探测到压缩包"
    assert cands[0]["kind"] == "zip"
    assert cands[0]["start"] == carrier_size, "偏移不等于载体长度: %d vs %d" % (
        cands[0]["start"], carrier_size)
    print("      -> 偏移与载体长度完全吻合 OK")

    print("[4] 改后缀当普通 zip 打开: ", end="")
    renamed = os.path.join(WORK, "renamed.zip")
    shutil.copyfile(out, renamed)
    with zipfile.ZipFile(renamed) as zf:
        names = zf.namelist()
        zf.testzip()
    print("OK  条目: %s" % names)

    print("[5] 7-Zip 直接读伪装文件: ", end="")
    seven = D.find_7z()
    if seven:
        p = subprocess.run([seven, "l", out], capture_output=True)
        txt = p.stdout.decode("gbk", "ignore")
        ok = p.returncode == 0 and "说明.txt" in txt
        print("OK" if ok else "失败 ->\n" + txt[-800:])
        assert ok, "7-Zip 无法识别伪装文件"
    else:
        print("跳过（未装 7-Zip）")

    print("[6] 提取还原: ", end="")
    extracted = os.path.join(WORK, "extracted.zip")
    D.copy_range(out, cands[0]["start"], extracted)
    with zipfile.ZipFile(extracted) as zf:
        assert zf.namelist() == names
    print("OK")

    print("[7] 直接解压并校验内容: ", end="")
    dest = os.path.join(WORK, "unzipped")
    ok, msg = D.extract_zip(extracted, dest)
    assert ok, msg
    a = os.path.join(src, "sub", "data.bin")
    b = os.path.join(dest, "secret", "sub", "data.bin")
    assert os.path.isfile(b), "缺少 " + b
    assert md5(a) == md5(b), "内容不一致"
    print("OK  内容 md5 一致")

    print("\n=== 加密测试 ===")
    if seven:
        out2 = os.path.join(WORK, "disguised_aes.jpg")
        logs2 = []
        D.pack(carrier, [src], out2, password="MyPass123", aes=True, log=logs2.append)
        for l in logs2:
            print("   " + l)
        c2 = D.detect_all(out2)
        print("[A] AES 加密包探测: %s" % [(c["kind"], c["start"]) for c in c2])
        assert c2 and c2[0]["start"] == carrier_size
        # python 不支持 AES zip，应回退 7z
        ok, msg = D.extract_zip(out2, os.path.join(WORK, "aes_try"))
        print("[B] python 直接解压 AES: %s" % msg[:60])
        d2 = os.path.join(WORK, "aes_out")
        ok2, msg2 = D.extract_with_7z(out2, d2, password="MyPass123")
        print("[C] 7-Zip 解压 AES: %s" % msg2)
        assert ok2, "AES 解压失败"
        assert md5(os.path.join(d2, "secret", "sub", "data.bin")) == md5(a)
        print("    AES 内容校验 OK")

        # 无密码解压应失败（且不能挂死）
        ok3, msg3 = D.extract_with_7z(out2, os.path.join(WORK, "aes_nopass"))
        print("[D] 无密码解压 AES: %s" % ("正确拒绝" if not ok3 else "异常：竟然成功了"))
        # 密码错误应失败
        ok4, msg4 = D.extract_with_7z(out2, os.path.join(WORK, "aes_bad"), password="wrong")
        print("[E] 错误密码解压: %s" % ("正确拒绝" if not ok4 else "异常：竟然成功了"))
    else:
        print("跳过（未装 7-Zip）")

    print("\n=== ZipCrypto（标准加密）测试 ===")
    if seven:
        out3 = os.path.join(WORK, "disguised_zc.jpg")
        D.pack(carrier, [src], out3, password="Pass888", aes=False,
               log=lambda m: print("   " + m))
        d3 = os.path.join(WORK, "zc_out")
        d3b = os.path.join(WORK, "zc_bad")
        ok, msg = D.extract_zip(out3, d3, password="Pass888")
        print("[F] python 解压 ZipCrypto: %s" % msg)
        assert ok, msg
        assert md5(os.path.join(d3, "secret", "sub", "data.bin")) == md5(a)
        print("    内容校验 OK")
        ok2, msg2 = D.extract_zip(out3, d3b, password="wrong")
        print("[G] 错误密码: %s" % ("正确拒绝" if not ok2 else "异常：竟然成功了"))

    print("\n=== 真实 MP4 载体测试 ===")
    mp4s = []
    base = r"C:\Users\Administrator\Videos\1"
    if os.path.isdir(base):
        for n in sorted(os.listdir(base)):
            if n.lower().endswith(".mp4"):
                p = os.path.join(base, n)
                if os.path.getsize(p) < 30 * 1024 * 1024:
                    mp4s.append(p)
    if mp4s:
        mv = mp4s[0]
        print("使用真实视频: %s（%s）" % (os.path.basename(mv), human := D.human_size(
            os.path.getsize(mv))))
        mv_copy = os.path.join(WORK, "real.mp4")
        shutil.copyfile(mv, mv_copy)
        n = os.path.getsize(mv_copy)
        m = md5(mv_copy)
        outp = os.path.join(WORK, "real_disguised.mp4")
        D.pack(mv_copy, [src], outp, log=lambda s: print("   " + s))
        print("[H] 前 %d 字节与原始视频一致: %s" % (n, "OK" if md5(outp, n) == m else "失败"))
        assert md5(outp, n) == m
        c = D.detect_all(outp)
        print("[I] 探测: %s" % [(x["kind"], x["start"]) for x in c])
        assert c[0]["start"] == n
        outz = os.path.join(WORK, "real_extracted.zip")
        D.copy_range(outp, n, outz)
        with zipfile.ZipFile(outz) as zf:
            assert zf.testzip() is None
        print("[J] 提取出的压缩包完整可用 OK")
    else:
        print("跳过（没找到小于 30MB 的真实 mp4）")

    print("\n全部测试通过 ✔")


if __name__ == "__main__":
    main()
