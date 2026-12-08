#!/bin/sh
# 生成 Windows 安装包 assets/installer/DeepTutorNode-Setup.exe。
#   API=https://你的地址/api/appauto PYTHON_EMBED=<嵌入式 Python 3.13 目录> sh build.sh
# 需要 makensis（apt install nsis）。PYTHON_EMBED 是 python.org 的 Windows embeddable 包解开后的目录
# （python313._pth 里保留 python313.zip 和 .）。图标和左侧图片在 installer/ 下（app.ico、wizard.bmp）。
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
PKG=$(dirname "$HERE")
: "${API:?设置 API，例如 http://43.155.216.202:3782/api/appauto}"
: "${PYTHON_EMBED:?设置 PYTHON_EMBED（嵌入式 Python 3.13 目录）}"
VERSION=$(sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$PKG/assets/node/deeptutor_node.py" | head -1)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp -r "$PYTHON_EMBED" "$STAGE/python"
cp "$PKG/assets/node/deeptutor_node.py" "$HERE/app.ico" "$HERE/wizard.bmp" "$STAGE/"
printf '{"api": "%s", "version": "%s"}' "$API" "$VERSION" > "$STAGE/installer.json"
mkdir -p "$PKG/assets/installer"
OUT="${OUT:-$PKG/assets/installer/DeepTutorNode-Setup.exe}"
makensis -V2 ${TARGET:+-DTARGET="$TARGET"} -DVERSION="$VERSION" -DSRC="$STAGE" -DOUT="$OUT" "$HERE/DeepTutorNode.nsi"
ls -l "$OUT"
