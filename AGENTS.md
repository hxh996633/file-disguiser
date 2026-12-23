# AGENTS.md · 开发硬规则

本文件对**所有**参与本项目开发的人与 AI 助手生效。开工前先读 `docs/开发文档.md`。

## 必须遵守

1. **先读文档**：动手改代码前，读 `docs/开发文档.md` 的「代码结构」「关键机制」「编码约定」。
2. **改代码必须改文档**：任何影响行为、结构、依赖、界面的改动，都要同步更新
   `docs/开发文档.md` 的对应章节，并在末尾「变更记录」加一条 `### vX.Y（日期）`。
   不更新文档会被打包门禁拦住（`build_exe.py` 会拒绝打包）。
3. **改版本号**：`disguise_app.py` 顶部 `APP_VERSION` 与文档「当前版本」、变更记录保持一致。
4. **跑测试再打包**：至少
   `_test/rename_test.py`、`_test/theme_test.py`、`_test/drop_test.py`、
   `_test/bundle_test.py`；打包后再跑 `_test/exe_bundle_test.py`。
5. **同步 README**：用户能看到的变化（新功能、按钮改名、行为变化）要写进 `README.md`。

## 代码红线

- 颜色**不许写字面量** `#xxxxxx`，只能写调色板角色名（`BG` / `CARD` / `FG` …）。
  新增色值要同时加到 `DARK` 与 `LIGHT`，且**全局唯一**（`palette_conflicts()` 必须为空）。
- 像素尺寸一律过 `S()`，不要直接写死像素。
- 后台线程**不许直接操作 tkinter 控件**，一律 `self.q.put(...)` 交给 `_drain`。
- 跨进程点按钮一律 `PostMessageW`，**禁用 `SendMessageW`**（会死锁）。
- 测试里选页面用 `app.nb.select(app.tab_xxx)`，不要写死索引。
- `help_text` 里写 Windows 路径要双反斜杠（`tools\\7z`）。
- 打包脚本里 `subprocess.run` 必须 `env.pop("PYTHONPATH", None)`，否则 `--clean` 会被
  safe-delete 钩子挡住。

## 结构约束

- `disguise_app.py` 是单文件程序，新增逻辑按现有分区放，不要另开模块（打包与分发要简单）。
- 五个页面（伪装/还原/改名/密码/帮助）都要在 1400×1000（125% 缩放）下**一屏放得下**；
  加控件后跑 `_test/ui_shots.py` 看「内容高 vs 可视高」。
- 主操作按钮每页最多一个（`Accent.TButton`），其余用 `Ghost.TButton`。

## 交付标准

一次改动算完成，需要同时满足：

- [ ] 功能可用，且已在源码模式手动验证一遍
- [ ] 测试全通过（含新增功能的测试脚本）
- [ ] `docs/开发文档.md` 已更新（章节 + 变更记录）
- [ ] `README.md` 已同步（如有用户可见变化）
- [ ] `dist\文件伪装器.exe` 已重新打包并验证
- [ ] **已上传 GitHub**：`git push origin main`，并打 tag 建 Release
      （`gh release create vX.Y <含密码库的 exe> --repo hxh996633/file-disguiser`），
      附件名 `FileDisguiser-vX.Y-win64-vault.exe`。流程见 `docs/开发文档.md` 8.3。
      迭代版本不上传 GitHub 视为未交付。

## 上传 GitHub 的硬约束

- **密码库 `passwords.dat` / `passwords.seed.dat` / `.bak` / `build` / `dist` / 截图一律不入库**
  （`.gitignore` 已挡）。密码库只随 Release 附件（exe 内置快照）分发，源码仓库保持干净。
- 公开附件按所有者要求**带着内置密码库**上传（收件人靠它解压），
  所以每次发版都在「公开 44 条密码」—— 只发确认过的 `dist` 产物，别把测试库/调试库发上去。
- 本机 `github.com` 直连超时，`git push` 和 `gh` 走系统代理 `http://127.0.0.1:7877`
  （已写进本仓库 `.git/config` 的 `http.proxy`；`gh` 命令要带
  `HTTPS_PROXY=http://127.0.0.1:7877 HTTP_PROXY=http://127.0.0.1:7877`）。
