# -*- coding: utf-8 -*-
"""v3.0.1 验证：内置密码库 —— exe 自带密码，但**打开不落地**。

核心诉求：
  1) 只拷一个 exe 到别的电脑，打开就能看到里面存着的密码；
  2) 打开程序**不许**在 exe 旁边生成 passwords.dat（用户明确要求「不要生成这个」）。
做法：没有本地库时直接把 exe 内置那份（passwords.seed.dat）读进内存显示。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import disguise_app as D

FAIL = []


def ck(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


def write_vault(path, items, magic=b"FDPW2"):
    body = json.dumps({"version": 1, "items": items},
                      ensure_ascii=False).encode("utf-8")
    with open(path, "wb") as f:
        f.write(magic + body)


def read_items(path):
    raw = open(path, "rb").read()
    body = raw[len(b"FDPW2"):] if raw.startswith(b"FDPW2") else raw[len(b"FDPW1"):]
    return json.loads(body.decode("utf-8")).get("items", [])


ITEMS = [{"name": "a.com", "pwd": "p1", "note": "", "used": 2, "hits": 1},
         {"name": "b.com", "pwd": "p2", "note": "x", "used": 0, "hits": 0},
         {"name": "c.com", "pwd": "p3", "note": "", "used": 7, "hits": 3}]

# 沙箱：app_dir / bundle_dir 都指到临时目录，绝不碰真项目目录
sand = tempfile.mkdtemp(prefix="fd_seed_")
app = os.path.join(sand, "app")
bund = os.path.join(sand, "bundle")
os.makedirs(app)
os.makedirs(bund)
_orig_app_dir = D.app_dir
_orig_bundle_dir = D.bundle_dir
D.app_dir = lambda: app
D.bundle_dir = lambda: bund

SEED_IN_BUNDLE = os.path.join(bund, D.SEED_FILE)
TARGET = os.path.join(app, "passwords.dat")

try:
    print("== 1. 没有内置库、没有本地库：空库，不造文件 ==")
    ck(D.find_seed_vault() == "", "找不到内置库返回空串")
    ck(D.builtin_vault_items() == [], "内置条目为空列表")
    ck(D.seed_vault_info() == ("", 0), "seed_vault_info 返回 ('', 0)")
    ck(D.vault_path() == TARGET, "路径是程序目录里的 passwords.dat")
    ck(not os.path.exists(TARGET), "取路径不会生成文件")
    ck(D.vault_load() == [], "读到空库")
    ck(D.vault_source() == "none", "来源标成 none")

    print("== 2. 有内置库：读得出条数 ==")
    write_vault(SEED_IN_BUNDLE, ITEMS)
    p, n = D.seed_vault_info()
    ck(os.path.abspath(p) == os.path.abspath(SEED_IN_BUNDLE), "认出内置库")
    ck(n == 3, "数出来 3 条（实际 %d）" % n)
    ck(len(D.builtin_vault_items()) == 3, "builtin_vault_items 拿到 3 条")

    print("== 3. 本地没有库：直接显示内置那份，但**不落地** ==")
    items = D.vault_load()
    ck(len(items) == 3, "读到 3 条（来自内置）实际 %d" % len(items))
    ck(items[0]["name"] == "a.com" and items[0]["pwd"] == "p1", "内容原样")
    ck(items[0]["used"] == 2 and items[0]["hits"] == 1, "used/hits 是 int 且原样")
    ck(not os.path.exists(TARGET), "**没有生成 passwords.dat**（本次的核心）")
    ck(D.vault_source() == "builtin", "来源标成 builtin")

    print("== 4. 有本地库：本地优先，内置库不参与 ==")
    mine = [{"name": "mine", "pwd": "keepme", "note": "", "used": 0, "hits": 0}]
    write_vault(TARGET, mine)
    ck(D.vault_source() == "file", "来源标成 file")
    got = D.vault_load()
    ck(len(got) == 1 and got[0]["pwd"] == "keepme", "读的是本地那一条，不是内置 3 条")
    ck(read_items(TARGET) == mine, "本地库文件没被内置库替换")

    print("== 5. 本地是空库（0 条）：算「有库」，内置不顶上 ==")
    write_vault(TARGET, [])
    ck(D.vault_source() == "file", "空的本地库也算 file")
    ck(D.vault_load() == [], "读到 0 条 —— 用户清空就是清空")
    ck(read_items(TARGET) == [], "空库文件原样保留")

    print("== 6. 坏内置库：当作没有，也不会崩 ==")
    os.remove(TARGET)
    with open(SEED_IN_BUNDLE, "wb") as f:
        f.write(b"FDENC1" + os.urandom(64))       # 解不开的密文
    ck(D.builtin_vault_items() == [], "密文形式的内置库读不出条目")
    ck(D.seed_vault_info() == ("", 0), "当作没有")
    ck(D.vault_load() == [], "读到空库")
    ck(not os.path.exists(TARGET), "仍然不生成文件")

    write_vault(SEED_IN_BUNDLE, [])               # 合法但是 0 条
    ck(D.seed_vault_info() == ("", 0), "0 条也当作没有")
    with open(SEED_IN_BUNDLE, "wb") as f:
        f.write(b"FDPW2not-a-json")
    ck(D.builtin_vault_items() == [], "非 JSON 也当作没有")

    print("== 7. 真的改了库才会写字：保存后本地库出现 ==")
    write_vault(SEED_IN_BUNDLE, ITEMS)
    items = D.vault_load()
    items.append({"name": "new", "pwd": "p4", "note": "", "used": 0, "hits": 0})
    ok, msg = D.vault_save(items)
    ck(ok, "保存成功：%s" % msg)
    ck(os.path.isfile(TARGET), "这时才生成 passwords.dat")
    ck(len(read_items(TARGET)) == 4, "库里是内置 3 条 + 新增 1 条")
    ck(D.vault_source() == "file", "之后来源变成本地文件")
    ck(not os.path.isfile(os.path.join(bund, "passwords.dat")),
       "内置库本身没被改写（打包目录只读）")

    print("== 8. 内置库优先从 exe 解包目录找（onefile 场景）==")
    other = os.path.join(app, D.SEED_FILE)
    write_vault(SEED_IN_BUNDLE, ITEMS)
    p, n = D.seed_vault_info()
    ck(os.path.abspath(p) == os.path.abspath(SEED_IN_BUNDLE), "取的是解包目录那份")
    os.remove(SEED_IN_BUNDLE)
    write_vault(other, ITEMS)
    p, n = D.seed_vault_info()
    ck(os.path.abspath(p) == os.path.abspath(other), "退而认程序目录那份")
    ck(n == 3, "条数对")
finally:
    D.app_dir = _orig_app_dir
    D.bundle_dir = _orig_bundle_dir
    shutil.rmtree(sand, ignore_errors=True)

print()
if FAIL:
    print("失败 %d 项：" % len(FAIL))
    for m in FAIL:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
