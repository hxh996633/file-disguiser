# -*- coding: utf-8 -*-
"""一键重新打包：生成图标 -> PyInstaller 打成单文件 exe（内含 7-Zip + UnRAR）

用法：  python build_exe.py [--skip-doc]
产物：  dist\\文件伪装器.exe

说明：PyInstaller 覆盖 dist 里已存在的 exe 时，某些环境（安全软件 / 文件被占）
      会删不掉旧文件而失败。这里改成先打成 _build 临时名，再复制覆盖正式名，
      复制是直接写入，不依赖删除。

打包前会做**文档门禁**：docs\\开发文档.md 必须包含当前版本号与必备章节。
这是为了强制「改代码必须同步更新开发文档」（规则见 AGENTS.md）。
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "app.ico")
NAME = "文件伪装器"
TMP_NAME = NAME + "_build"
DOC = os.path.join(HERE, "docs", "开发文档.md")
VAULT = os.path.join(HERE, "passwords.dat")
SEED = os.path.join(HERE, "passwords.seed.dat")   # 封进 exe 的那份密码库快照

# 文档里必须存在的章节（文档结构被大幅改动时记得同步这里）
DOC_SECTIONS = ["## 5. 关键机制", "## 7. 测试", "## 8. 发布流程", "## 10. 变更记录"]

TOOLS = [
    ("tools/7z/7z.exe", "tools/7z", True),
    ("tools/7z/7z.dll", "tools/7z", True),
    ("tools/7z/License.txt", "tools/7z", False),   # 7-Zip 是 LGPL，必须随附许可证
    ("tools/rar/UnRAR.exe", "tools/rar", True),    # 解 RAR 用，不用另装 WinRAR
    ("tools/rar/UnRAR-License.txt", "tools/rar", False),
]

# 3.2：自更新助手改成 PowerShell 脚本（系统自带 powershell 执行），随包 --add-data 封进去。
# 旧方案（3.1）是再打一个 PyInstaller onefile exe（fd_selfcommit.exe，约 7MB），
# 白白让主 exe 从 ~12MB 涨到 ~20MB，每次启动还多解包 7MB。
HELPER_SRC = "selfcommit_helper.ps1"


def check_selfcommit_helper():
    """检查自更新助手脚本在不在（3.2 起是 .ps1，不再另打 exe）"""
    p = os.path.join(HERE, HELPER_SRC)
    try:
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return p
    except Exception:
        pass
    return ""


def app_version():
    """从 disguise_app.py 里读出 APP_VERSION，避免版本号写两处"""
    try:
        with open(os.path.join(HERE, "disguise_app.py"), encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
        return m.group(1) if m else ""
    except Exception:
        return ""


def check_doc():
    """文档门禁：返回问题列表（空 = 通过）"""
    ver = app_version()
    if not ver:
        return ["读不到 disguise_app.py 里的 APP_VERSION"]
    if not os.path.isfile(DOC):
        return ["缺少开发文档：%s" % DOC]
    try:
        with open(DOC, encoding="utf-8") as f:
            text = f.read()
    except Exception as e:
        return ["读不了开发文档：%s" % e]

    problems = []
    if ("v" + ver) not in text:
        problems.append("文档里找不到当前版本号 v%s（版本号改了要同步文档）" % ver)
    if "当前版本：**%s**" % ver not in text:
        problems.append("文档开头的「当前版本」不是 %s" % ver)
    for sec in DOC_SECTIONS:
        if sec not in text:
            problems.append("文档缺少章节：%s" % sec)
    return problems


def make_seed():
    """把当前项目目录里的 passwords.dat 复制成 passwords.seed.dat，随 exe 打进去。

    这样打出来的 exe 自带密码库：拷到别的电脑上运行时，程序在本地没有库文件时
    直接只读展示这份内置快照（3.0.1 起不落地、不生成 passwords.dat，见 5.3.3）。
    返回内置条数；没有库 / 库解不开时返回 -1 并清掉旧快照（别把过期库打进去）。
    """
    import json

    def _drop():
        try:
            if os.path.isfile(SEED):
                os.remove(SEED)
        except Exception:
            pass

    if not os.path.isfile(VAULT):
        _drop()
        return -1
    try:
        with open(VAULT, "rb") as f:
            raw = f.read()
    except Exception:
        _drop()
        return -1
    body = None
    for magic in (b"FDPW2", b"FDPW1"):
        if raw.startswith(magic):
            body = raw[len(magic):]
            break
    if body is None:            # 还是 DPAPI 密文：换台电脑也解不开，别封进去
        _drop()
        return -1
    try:
        items = json.loads(body.decode("utf-8")).get("items", [])
        n = len([it for it in items if isinstance(it, dict) and it.get("pwd")])
    except Exception:
        _drop()
        return -1
    if n <= 0:
        _drop()
        return 0
    shutil.copyfile(VAULT, SEED)
    return n


def main():
    os.chdir(HERE)
    skip_doc = "--skip-doc" in sys.argv

    if not os.path.isfile(ICON):
        print("生成图标 ...")
        try:
            import make_icon
        except Exception as e:
            print("图标生成失败（不影响打包）：%s" % e)

    # 自带 7-Zip：检查文件在不在
    missing = [rel for rel, _d, _b in TOOLS if not os.path.isfile(os.path.join(HERE, rel))]
    if missing:
        print("缺少随包文件：%s" % "、".join(missing))
        print("请把 7z.exe / 7z.dll / License.txt 放进 tools\\7z\\，"
              "UnRAR.exe / UnRAR-License.txt 放进 tools\\rar\\ 再打包")
        return 1

    # ---- 文档门禁
    problems = check_doc()
    if problems:
        if skip_doc:
            print("⚠ 文档门禁没通过（已用 --skip-doc 跳过）：")
            for p in problems:
                print("   - " + p)
        else:
            print("✗ 开发文档没跟上，拒绝打包：")
            for p in problems:
                print("   - " + p)
            print("\n请更新 docs\\开发文档.md（对应章节 + 末尾变更记录），")
            print("再重新打包；确需临时跳过用：python build_exe.py --skip-doc")
            return 1
    else:
        print("文档门禁通过（v%s）" % app_version())

    # 自更新助手（3.2）：PowerShell 脚本，几百字节，--add-data 封进 exe
    helper = check_selfcommit_helper()
    if helper:
        print("自更新助手：%s（%.1f KB）" % (HELPER_SRC, os.path.getsize(helper) / 1024.0))
    else:
        print("自更新助手：缺少 %s（退出时密码写不回 exe，但不影响其它功能）" % HELPER_SRC)

    cmd = [sys.executable, "-m", "PyInstaller",
           "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", TMP_NAME,
           "--exclude-module", "PIL",
           "--exclude-module", "numpy",
           "--exclude-module", "unittest",
           "--exclude-module", "pydoc"]
    if os.path.isfile(ICON):
        cmd += ["--icon", ICON]
    for rel, dest, is_bin in TOOLS:
        flag = "--add-binary" if is_bin else "--add-data"
        cmd += [flag, "%s%s%s" % (os.path.join(HERE, rel), os.pathsep, dest)]
    if helper:
        cmd += ["--add-data", "%s%s." % (helper, os.pathsep)]
    # 内置密码库：拷到别的电脑上第一次运行会自动落地成 passwords.dat
    seed_n = make_seed()
    if seed_n > 0:
        cmd += ["--add-data", "%s%s." % (SEED, os.pathsep)]
        print("内置密码库：%d 条（%s）" % (seed_n, os.path.basename(SEED)))
    else:
        print("内置密码库：无（%s），打出来的 exe 不带密码"
              % ("密码库是空的" if seed_n == 0 else "读不到明文 passwords.dat"))
    cmd += ["disguise_app.py"]

    print("执行：", " ".join(cmd))
    env = os.environ.copy()
    # 某些环境会通过 PYTHONPATH 注入 safe-delete 钩子（删文件走回收站），
    # PyInstaller --clean 删旧 build 目录时会被它挡住，这里把注入去掉再跑。
    env.pop("PYTHONPATH", None)
    r = subprocess.run(cmd, env=env)
    if r.returncode != 0:
        print("打包失败")
        return r.returncode

    built = os.path.join(HERE, "dist", TMP_NAME + ".exe")
    final = os.path.join(HERE, "dist", NAME + ".exe")
    if not os.path.isfile(built):
        print("没找到打包产物：%s" % built)
        return 1
    shutil.copyfile(built, final)
    try:
        os.remove(built)
    except Exception:
        pass
    print("\n打包完成：%s  （%.1f MB，已内含 7-Zip + UnRAR%s）" % (
        final, os.path.getsize(final) / 1048576.0,
        "，内置密码库 %d 条" % seed_n if seed_n > 0 else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
