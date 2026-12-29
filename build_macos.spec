# -*- mode: python ; coding: utf-8 -*-
"""macOS 打包配置（LinkDownloader.app）：

    .venv/bin/python -m PyInstaller build_macos.spec --noconfirm --clean

和 build.spec（Windows）的区别：
- 入口还是 main.py（完整上游界面，不是独立精简前端），产出是 .app（BUNDLE），图标用 app/icon.icns；
- 网盘引擎文件叫 pan-engine（没有 .exe），由 打包-mac.sh 编译到 pan/bin/pan-engine；
- 把自带的 yt-dlp 版本、依赖版本写进 build/ 再打进去（在线更新内核时核对用）。
"""
import json
import os
import re
from importlib import metadata as _md

import yt_dlp.version as _ytv
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

with open('app/__init__.py', encoding='utf-8') as _f:
    _m = re.search(r"^APP_VERSION\s*=\s*'([^']+)'", _f.read(), re.M)
APP_VERSION = _m.group(1) if _m else '2.9.2'

hiddenimports = collect_submodules('yt_dlp_ejs') + ['curl_cffi', 'zxingcpp']
datas = [('app/icon.icns', 'app'), ('app/icon.ico', 'app'), ('app/fonts', 'app/fonts'),
         ('app/xunlei_web.js', 'app')]
datas += collect_data_files('yt_dlp_ejs')
# AI 助手说明书：软件准备对话文件夹时从这里复制过去（link_agent/workspace.py）
datas += [('skills/link-downloader/' + name, os.path.dirname('skills/link-downloader/' + name))
          for name in ('SKILL.md', 'agents/openai.yaml')]

# 记下自带的 yt-dlp 版本：在线更新过的内核只有比它新时才用（app/core_update.py）
os.makedirs('build', exist_ok=True)
with open('build/ytdlp_version.txt', 'w', encoding='utf-8') as _f:
    _f.write(_ytv.__version__)
datas.append(('build/ytdlp_version.txt', '.'))

# 记下自带的依赖库版本：在线更新内核前核对新内核的要求
_deps = {}
for _name in ('curl-cffi', 'websockets', 'requests', 'urllib3', 'certifi', 'brotli', 'mutagen', 'pycryptodomex'):
    try:
        _deps[_name] = _md.version(_name)
    except _md.PackageNotFoundError:
        pass
with open('build/bundled_deps.json', 'w', encoding='utf-8') as _f:
    json.dump(_deps, _f)
datas.append(('build/bundled_deps.json', '.'))

for _name in ('common.txt', 'manifest.json'):
    _p = os.path.join('notices', _name)
    if os.path.isfile(_p):
        datas.append((_p, 'notices'))

# AI 助手（MCP）：由 Codex / Claude Code 启动的入口 agent_main.py，和主程序放在同一个 .app 的 Contents/MacOS
mcp_datas = []
for _name in ('mcp', 'mcp-types', 'yt-dlp', 'yt-dlp-ejs', 'pydantic', 'jsonschema', 'opentelemetry-api'):
    mcp_datas += copy_metadata(_name)
# AI 助手解析 YouTube 时和主界面共用同一套 yt-dlp-ejs 脚本
mcp_datas += collect_data_files('yt_dlp_ejs')
mcp_hidden = ['anyio._backends._asyncio', 'yt_dlp_ejs.yt.solver',
              'yt_dlp.extractor.youtube.jsc._builtin.deno'] + collect_submodules('yt_dlp_ejs')

mcp_excludes = ['tkinter', 'unittest', 'pydoc', 'PySide6', 'shiboken6', 'zxingcpp']
m = Analysis(['agent_main.py'], pathex=['.'], datas=mcp_datas, excludes=mcp_excludes,
             hiddenimports=mcp_hidden)

excludes = ['tkinter', 'unittest', 'pydoc', 'PySide6.QtNetwork', 'PySide6.QtQml', 'PySide6.QtQuick',
            'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtXml', 'PySide6.QtOpenGL', 'PySide6.QtPdf',
            'PySide6.QtDBus', 'PySide6.QtConcurrent', 'PySide6.QtPrintSupport']

# 网盘解析下载引擎（Go 编写，源码在 pan/；打包-mac.sh 会先编译成 pan/bin/pan-engine）
binaries = []
if os.path.exists('pan/bin/pan-engine'):
    binaries.append(('pan/bin/pan-engine', '.'))
else:
    raise SystemExit('缺少 pan/bin/pan-engine：请先运行 ./打包-mac.sh（会编译 Go 网盘引擎）')

a = Analysis(['main.py'], pathex=['.'], hiddenimports=hiddenimports, datas=datas, binaries=binaries,
             excludes=excludes)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='LinkDownloader', console=False, upx=False)
mcp_pyz = PYZ(m.pure)
mcp = EXE(mcp_pyz, m.scripts, [], exclude_binaries=True, name='LinkDownloaderMCP', console=False, upx=False)
coll = COLLECT(exe, mcp, a.binaries, a.datas, m.binaries, m.datas, name='LinkDownloader', upx=False)

app = BUNDLE(
    coll,
    name='LinkDownloader.app',
    icon='app/icon.icns',
    bundle_identifier='com.moyerzhang.linkdownloader',
    version=APP_VERSION,
    info_plist={
        'CFBundleName': 'LinkDownloader',
        'CFBundleDisplayName': '链接解析下载器',
        'CFBundleShortVersionString': APP_VERSION,
        'CFBundleVersion': APP_VERSION,
        'LSMinimumSystemVersion': '14.0',
        'NSHighResolutionCapable': True,
        'NSRequiresAquaSystemAppearance': False,
        'LSApplicationCategoryType': 'public.app-category.utilities',
        'NSHumanReadableCopyright': 'GPL-3.0 · 基于 MoyerZhang-Claude/link-downloader',
    },
)
