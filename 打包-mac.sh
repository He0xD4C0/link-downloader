#!/bin/bash
# macOS 打包脚本：编译 Go 网盘引擎 → PyInstaller 打成 LinkDownloader.app → ad-hoc 签名 → 安装到 /Applications → 生成 DMG
#
# 用法：./打包-mac.sh [--no-install] [--no-dmg]
#   产物：dist/LinkDownloader.app
#         dist/LinkDownloader-<版本>-macos.dmg（默认生成）
#   安装：默认复制到 /Applications/LinkDownloader.app（没有写权限时退回 ~/Applications/LinkDownloader.app）
set -euo pipefail
cd "$(dirname "$0")"

INSTALL=1
MAKE_DMG=1
for arg in "$@"; do
    case "$arg" in
        --no-install) INSTALL=0 ;;
        --no-dmg) MAKE_DMG=0 ;;
        *) echo "不认识的参数：$arg"; exit 1 ;;
    esac
done

if [[ "$(uname -s)" != Darwin ]]; then
    echo "这个脚本只能在 macOS 上运行。"; exit 1
fi

PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
    echo "没有 .venv：请先用 Python 3.12/3.13 创建虚拟环境并安装依赖："
    echo "  python3.12 -m venv .venv"
    echo "  .venv/bin/python -m pip install -r requirements-macos.txt"
    exit 1
fi
if ! "$PY" -c "import PyInstaller" >/dev/null 2>&1; then
    echo "正在安装打包工具 PyInstaller ..."
    "$PY" -m pip install --disable-pip-version-check 'pyinstaller==6.22.3'
fi

# ---------------------------------------------------------------- 1. 网盘引擎（Go）
if command -v go >/dev/null 2>&1; then
    ARCH="$(uname -m)"
    if [ "$ARCH" = "x86_64" ]; then GOARCH=amd64; else GOARCH=arm64; fi
    echo "编译网盘引擎（darwin/${GOARCH}）..."
    mkdir -p pan/bin
    (cd pan && GOOS=darwin GOARCH="$GOARCH" go build -tags nowebtorrent,purego_utp,nosqlite -trimpath \
        -ldflags "-s -w" -o bin/pan-engine ./cmd/pan-engine)
    echo "网盘引擎：pan/bin/pan-engine"
else
    if [ ! -f pan/bin/pan-engine ]; then
        echo "没有找到 Go，也没有编译好的 pan/bin/pan-engine：请先运行 brew install go" >&2
        exit 1
    fi
    echo "没有找到 Go，使用已有的 pan/bin/pan-engine"
fi

# ---------------------------------------------------------------- 2. 打包 .app
echo "正在打包 LinkDownloader.app（约需 1-3 分钟）..."
"$PY" -m PyInstaller build_macos.spec --noconfirm --clean

APP="dist/LinkDownloader.app"
if [ ! -d "$APP" ]; then
    echo "打包失败：没有生成 $APP" >&2
    exit 1
fi

# 本地 ad-hoc 签名：不签的话 Apple Silicon 可能拒绝运行（自己用足够；对外分发需要 Developer ID + 公证）
if codesign --force --deep --sign - "$APP" >/dev/null 2>&1; then
    echo "已完成本地 ad-hoc 签名"
else
    echo "警告：ad-hoc 签名失败（不影响本机运行）"
fi

# ---------------------------------------------------------------- 3. 安装到 /Applications
if [ "$INSTALL" = 1 ]; then
    DEST_DIR="/Applications"
    if [ ! -w "$DEST_DIR" ]; then
        DEST_DIR="$HOME/Applications"
        mkdir -p "$DEST_DIR"
    fi
    DEST_APP="$DEST_DIR/LinkDownloader.app"
    OLD=""
    if [ -e "$DEST_APP" ]; then
        OLD="$DEST_DIR/LinkDownloader.previous.$(date +%Y%m%d-%H%M%S).app"
        rm -rf "$OLD"
        mv "$DEST_APP" "$OLD"
    fi
    if cp -R "$APP" "$DEST_APP"; then
        echo "已安装到：$DEST_APP"
        [ -z "$OLD" ] || echo "旧版本已备份为：$OLD"
    else
        [ -z "$OLD" ] || mv "$OLD" "$DEST_APP"
        echo "安装到 $DEST_APP 失败" >&2
        exit 1
    fi
fi

# ---------------------------------------------------------------- 4. DMG
if [ "$MAKE_DMG" = 1 ]; then
    VER="$(sed -n -E "s/^APP_VERSION = '([^']+)'.*/\1/p" app/__init__.py | head -n 1)"
    DMG="dist/LinkDownloader-${VER:-2.9.2}-macos.dmg"
    rm -f "$DMG"
    STAGE="$(mktemp -d)"
    cp -R "$APP" "$STAGE/"
    ln -s /Applications "$STAGE/Applications"
    hdiutil create -volname "链接解析下载器" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
    rm -rf "$STAGE"
    echo "已生成 DMG：$DMG"
fi

echo
echo "完成：$APP"
echo "可以直接双击运行，或执行：open '$APP'"
