# LinkDownloader Mac

Unofficial Apple Silicon macOS adaptation of [MoyerZhang-Claude/link-downloader](https://github.com/MoyerZhang-Claude/link-downloader) (GPL-3.0).
基于上游 `main`（含 PR #62–#65 的跨平台标准化）的完整桌面端移植，**不是精简预览窗口**：macOS 上直接运行完整的上游 `app/gui.py` 界面与功能。

- 全量功能：视频 / 图集解析下载（B站、YouTube、X、抖音等）、字幕/弹幕、评论抓取、历史与已下载库、设置、B站与网站登录、内置浏览器登录 / 嗅探、网盘与 BT / Telegram 引擎、Google Drive 备份。
- macOS 平台适配集中在新模块：
  - `app/sysplat.py`：数据目录、`open` / `open -R`、废纸篓、系统通知、进程树结束、快捷键显示与 macOS 字体回退。
  - `app/keychain_mac.py` + `app/secure_store.py`：所有登录信息 / Cookie / 网盘账号密钥使用系统钥匙串（Keychain）加密，磁盘不落明文。
  - `app/single_instance.py`：`flock` 单实例锁 + 本地 TCP 唤醒窗口。
  - `app/proc_job.py`：POSIX 进程组，退出时清理 ffmpeg / 网盘引擎 / 浏览器子进程。
  - `app/browser.py`：支持 `/Applications` / `~/Applications` 中的 Edge / Chrome / Brave。
  - `app/pan.py`：自动生成 32 字节网盘账号密钥并写入钥匙串，启动 `pan-engine` 时通过 `PAN_ENGINE_KEY` 传入。
  - `app/gui.py` / `app/hotkey.py` / `app/theme.py` / `app/danmaku.py`：macOS 原生菜单栏、⌘ 快捷键、Carbon 全局快捷键、苹方字体、Finder 定位。
  - `app/config.py` / `app/runtime_update.py`：`~/Library/Application Support/VideoDownloader` 数据目录（仍尊重 `APPDATA` / `VD_DATA_DIR` 测试覆盖）、Homebrew FFmpeg 查找、Darwin Deno 资产下载与 `0o755` 权限。

## 构建与安装（Apple Silicon）

需要 macOS 14.0+、Python 3.12/3.13、Go、FFmpeg/FFprobe（`brew install python@3.12 go ffmpeg`）。

```bash
git clone -b fix/macos-adaptation https://github.com/He0xD4C0/link-downloader.git
cd link-downloader
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-macos.txt
./打包-mac.sh
```

`打包-mac.sh` 会：
1. 编译 Go 网盘引擎 `pan/bin/pan-engine`（darwin/arm64）；
2. 用 PyInstaller 生成自包含的 `dist/LinkDownloader.app`（图标 `app/icon.icns`，内置 Python、Qt、yt-dlp、网盘引擎）；
3. 做本地 ad-hoc 签名；
4. **直接安装到 `/Applications/LinkDownloader.app`**（没有写权限时退回 `~/Applications/LinkDownloader.app`），旧版本备份为 `.previous.*.app`；
5. 生成 `dist/LinkDownloader-<版本>-macos.dmg`（可拖到 Applications 安装）。

也可以手动运行：`open /Applications/LinkDownloader.app`。首次启动如被 Gatekeeper 提示，右键「打开」即可（本地构建未做 Apple Developer 公证）。

### 运行依赖说明

- **FFmpeg / FFprobe**：`LinkDownloader.app` 通过 `/opt/homebrew/bin`、`/usr/local/bin` 与 `PATH` 使用系统原生 FFmpeg。请确保 `ffmpeg` 与 `ffprobe` 可用（`brew install ffmpeg`）。弹幕烧录依赖 FFmpeg 的 `libass`（`ass` 滤镜）；若当前 FFmpeg 不带 `libass`，可使用带 `libass` 的构建或关闭「烧录弹幕」。
- **Deno**：YouTube 解析需要 JS 运行时；未安装时可自动下载并校验 Darwin 版 Deno 到 `~/Library/Application Support/VideoDownloader/runtime/`（约 40 MB），或使用系统已有的 Node / Bun / Deno。
- **内置浏览器**：登录 / 嗅探使用系统中已安装的 Edge / Chrome / Brave。
- **网盘引擎**：已随 `.app` 打包，不再需要单独编译。

## 数据目录

`~/Library/Application Support/VideoDownloader`
（设置、历史数据库、未完成任务、加密登录信息、头像、日志、解析内核更新均在当前用户目录，卸载 / 升级软件不会丢失）。

## 开发与测试

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -X utf8 -m unittest discover -s tests -p 'test_macos.py' -v
.venv/bin/python -X utf8 tools/release_check.py --no-ffmpeg 两端一致性 没用到的变量和拼错的名字 按钮名 核心离线测试 软件更新测试 审计用例 内核接口
```

本地验证覆盖：
- `sysplat` / `config` / `exe_name` / `ffmpeg_dir` / `APPDATA` 与 `VD_DATA_DIR` 隔离；
- Keychain 分块加密往返与拒绝明文落盘；
- POSIX 单实例锁与唤醒、网盘密钥持久化、macOS 浏览器发现；
- 完整 `app.gui.MainWindow` 在 Qt offscreen 下启动（页面、菜单栏、主题、快捷键初始化）；
- `runtime_update` Darwin Deno 资产与权限、Windows 资产不受影响；
- 上游 Windows / Linux / Go / Android 测试与 `tools/release_check.py` 保持不变。

## 已知边界

- 应用内更新（下载并运行 Windows 安装包）仅 Windows 可用；macOS 更新通过重新构建 / 下载新的 `.app` 或 DMG 完成。
- `.app` 为本地 ad-hoc 签名，未做 Apple Developer ID 公证；对外发布需另行签名 / 公证。
- Intel Mac 未验证（`.app` 为 Apple Silicon 构建）。
