#!/bin/bash
# 双击即可在 macOS 为当前用户安装 jianying-draft-kit（装到 ~/.agents/skills，并链接到 ~/.claude/skills）
cd "$(dirname "$0")" || exit 1
PY=python3
command -v python3 >/dev/null 2>&1 || PY=python
"$PY" -I -B -X utf8 install.py
if [ $? -eq 0 ]; then echo "安装完成，可以关闭此窗口。"; else echo "安装未完成，请查看上方提示。"; fi
read -r -n 1 -p "按任意键关闭" _
echo
