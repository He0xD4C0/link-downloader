# LinkDownloader Mac — Preview 1 / 2.9.2

Unofficial Apple Silicon adaptation of [MoyerZhang-Claude/link-downloader](https://github.com/MoyerZhang-Claude/link-downloader).
基于原版 v2.9.2，独立 macOS 前端；不是原作者发布的 macOS 版本。

Upstream: tag `v2.9.2` base, synced with `upstream/main` (`7d517bf`, including PRs #62–#65).
Copyright (C) 2026 MoyerZhang-Claude. 本移植沿用 GPL-3.0（见 LICENSE），保留原作者署名。
`app/` 是原项目 Python 桌面模块（包含本次修改）；原项目其他平台源码及历史可在上述原仓库获取。
`macos/` 是本次新增的独立前端以及安装、诊断脚本。依赖在安装时由各自合法发行源取得，不随本包分发。
`notices/` 保留原项目共用许可清单（其中含本首版不使用的部件），实际安装依赖见 requirements-macos.txt。
本工具仅用于依法拥有权利或获得明确授权的内容，不提供 DRM 或权限限制的绕过功能。

## 首次安装（Apple Silicon）

1. 检查终端运行 `uname -m` 输出为 arm64，系统版本为 macOS 14.0 或更高（`PySide6-Essentials 6.12.0` 的 wheel 最低要求 macOS 14）。
2. 如果已经安装 Homebrew，运行 `brew install python@3.12 ffmpeg deno`。
   若没有 Homebrew，请先从 https://brew.sh/ 了解并安装，或使用官方 Python 3.12/3.13 和原生 FFmpeg、Deno。
   不需要 Windows、Wine 或模拟器。
3. 解压本包，双击 `1-安装.command`。如果 Finder 不允许打开，在终端进入解压的文件夹并运行
   `/bin/bash ./1-安装.command`。不需要关闭系统保护功能。
4. 看清终端安装提示并输入 y。首次安装要从 PyPI 安装原版锁定版本的依赖。
   若某个包没有 macOS arm64 wheel、下载失败或导入失败，安装会停止，请保留错误信息。
5. 出现 Installed 和 PASS 后，在 Finder 的「个人文件夹 > 应用程序」或
   `~/Applications/LinkDownloader Mac.app` 打开。也可以拖到 Dock。
   此 .app 是启动器，Python 环境保存在当前用户的 Library 下，并非可任意移动的独立自包含二进制。
6. `2-诊断.command` 只输出架构、版本、组件状态和导入检查，不采集登录信息。

安装脚本不使用 sudo，不自动改系统安全设置，不替换原 Windows/Android 软件。
已安装的本移植旧版启动器会保留为 previous 备份；旧版本目录也保留以防更新失败。
启动异常可查看 `~/Library/Application Support/LinkDownloader Mac/Data/logs/launch.log`。
反馈前请勿发送包含令牌、签名链接或私人文件名的日志。

## 第一版实现范围

- 使用原版 app.core 的 URL 提取、解析、画质列表与下载队列，Qt 原生窗口。
- HTTP/HTTPS 普通直接文件链接，可为获授权的 ZIP 等文件指定本地保存位置；不覆盖现有文件，取消后清理本次临时文件。
- FFmpeg/FFprobe 使用原生可执行文件；Deno 支持 Darwin arm64 的官方资产和哈希校验。
- 原版视频任务提供进度、暂停和本次会话内继续/重试。
- 原版 Windows/Android 入口未替换；当前独立启动器使用 macos/launcher.py。

暂不支持：登录、Cookie 导入和账号加密、网盘分享链接及 Go 引擎、BT、Telegram、合集选集、历史/跨会话恢复、原版工具自动升级。
以上不是完整原版功能列表。直链下载依赖能进行原子硬链接的目标文件系统（例如 APFS）；不支持时安全失败。
部分网站需要账户、JS 运行环境或特定网络条件；本预览不会保证任何网站可下载。

## 开发状态与验证

已在 Apple Silicon Mac（Python 3.12）及 CI 中覆盖离线测试（本地 HTTP 服务器、重定向、取消、截断、禁止覆盖、Darwin 平台模拟、`APPDATA` 测试隔离、`exe_name()` 统一、Deno 安装与 `0o755` 权限、无加密后端拒绝明文账号保存、Qt offscreen 启动冒烟）。
已同步上游 PR #62–#65（统一 `exe_name()`、字体与钩子常量、fork R2 workflow 保护等），并在 GitHub Actions 中新增 macOS 检查任务。
当前为公开测试候选版，不是稳定版。

## 从本 Fork 构建（供开发者）

本分支已包含移植源码，无需再应用补丁。用 Python 3 构建带校验清单的安装 ZIP：

```bash
git clone -b macos-arm64 https://github.com/JasonJSL302/LinkDownloader-Mac.git
cd LinkDownloader-Mac
python3 -m unittest discover -s tests -p test_macos_preview.py -v
python3 macos/package_preview.py
```

输出位于 `dist/LinkDownloader-Mac-2.9.2-preview1.zip`。请解压该生成包再运行安装脚本；GitHub 自动生成的 Source code ZIP 没有安装校验清单。
打包不会自动下载安装依赖、修改系统设置或发布到 GitHub。

## 后续计划

- [x] Apple Silicon 首台真机安装及基础功能测试（维护者反馈）
- [x] 首台测试机的 Qt 等所需 Python 依赖安装及导入检查
- [ ] 网盘 Go 引擎移植与授权/Keychain 安全存储
- [ ] 完成退出、暂停及恢复的真机回归
- [ ] 核对第三方组件许可证，再准备正式 macOS 安装包

本分支基于上游 v2.9.2 的固定提交，不直接改上游或本 Fork 的 main 分支。
