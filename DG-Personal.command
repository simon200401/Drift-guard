#!/bin/zsh
# Local macOS launcher. Never accepts trust, submits a chat, or edits global Codex files.
set -eu
cd -- "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
for node in "$HOME"/.nvm/versions/node/*/bin(Nom); do
  if [[ -x "$node/codex" ]]; then export PATH="$node:$PATH"; break; fi
done
py=python3
[[ ! -x "$PWD/.venv/bin/python3" ]] || py="$PWD/.venv/bin/python3"
echo "Drift-Guard · Codex 个人试用版"
echo "1  配置项目并打开 Hook 审阅"
echo "2  查看本机配置"
echo "3  只打开 Hook 审阅"
echo "4  从项目移除（保留本机数据）"
read -r 'choice?选择操作，其他输入退出 > '
case "$choice" in
    1|2|3|4) ;;
    *) exit 0 ;;
esac
project=$(/usr/bin/osascript -e 'POSIX path of (choose folder with prompt "请选择 Codex 桌面端本机项目的根目录")') || exit 0
echo "项目 $project"
case "$choice" in
    1) "$py" -I -B codex_personal.py install "$project" ;;
    2) "$py" -I -B codex_personal.py check "$project"; exit ;;
    3) "$py" -I -B codex_personal.py check "$project" ;;
    4) "$py" -I -B codex_personal.py remove "$project"; exit ;;
esac
echo "请在 Codex 中输入 /hooks，只审阅此项目里指向 codex_personal.py 的三个命令。用 Esc 返回。"
echo "请在桌面端新建该项目对话，单独发送 DG 开启。"
exec codex -C "$project"
