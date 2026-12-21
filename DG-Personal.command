#!/bin/zsh
# Project-local setup. The user reviews trust inside Codex.
set -eu
umask 077
cd -- "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
for node in "$HOME"/.nvm/versions/node/*/bin(Nom); do
  if [[ -x "$node/codex" ]]; then export PATH="$node:$PATH"; break; fi
done
fail() { print -u2 -r -- "$1"; exit 1; }
select_runtime() {
  if [[ -f "$PWD/Drift-Guard-Personal" ]]; then
    [[ -x "$PWD/Drift-Guard-Personal" ]] || fail '程序不可执行，请用系统归档工具重新解压。'
    runtime=("$PWD/Drift-Guard-Personal")
    return
  fi
  [[ -f codex_personal.py ]] || fail '找不到个人版程序。请完整解压后再试。'
  local py="" candidate
  for candidate in "$PWD/.dg-venv/bin/python3" "$PWD/.venv/bin/python3" \
    /opt/homebrew/bin/python3 /usr/local/bin/python3 /opt/anaconda3/bin/python3 \
    "$HOME/miniconda3/bin/python3" /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    "${commands[python3]:-}"; do
    [[ -x "$candidate" ]] || continue
    if "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
      py="$candidate"
      break
    fi
  done
  [[ -n "$py" ]] || fail '源码版需要 Python 3.10+。Apple Silicon 可使用免 Python 的独立包。'
  if [[ "$py" != "$PWD/.venv/bin/python3" && "$py" != "$PWD/.dg-venv/bin/python3" ]]; then
    if [[ "$choice" == 1 ]]; then
      [[ ! -L .dg-venv ]] || fail '独立环境是符号链接，已停止。'
      print '正在建立项目独立环境，不会修改系统 Python。'
      "$py" -I -B -m venv .dg-venv || fail '创建环境失败，请检查解压目录写入权限或使用独立包。'
      py="$PWD/.dg-venv/bin/python3"
    fi
  fi
  if [[ "$choice" == 1 ]] && ! "$py" -I -B -c 'import dotenv, httpx, pydantic; assert (2,8)<=tuple(map(int,pydantic.VERSION.split(".")[:2]))<(3,0)' 2>/dev/null; then
    if [[ "$py" == "$PWD/.venv/bin/python3" ]]; then
      [[ ! -L .dg-venv ]] || fail '独立环境是符号链接，已停止。'
      "$py" -I -B -m venv .dg-venv || fail '独立环境创建失败，未更改已有 .venv。'
      py="$PWD/.dg-venv/bin/python3"
    fi
    print '正在为本地虚拟环境下载所需依赖。'
    "$py" -I -B -m pip install --disable-pip-version-check --only-binary=:all: 'pydantic>=2.8,<3' 'python-dotenv>=1.0.1,<2' 'httpx>=0.27,<1' || fail '依赖安装失败。检查网络后可重新运行，项目 Hook 尚未写入。'
  fi
  runtime=("$py" -I -B "$PWD/codex_personal.py")
}
print 'Drift-Guard  ·  Codex 个人版'
print '1  首次配置 / 继续安装（默认）'
print '2  检查已安装项目'
print '3  重新打开 Hook 审阅'
print '4  移除项目接入，保留本地记录'
print '5  本机复盘（不调用模型）'
if [[ -f "复盘示例.html" ]]; then print '6  查看虚构示例，无需配置项目'; fi
read -r 'choice?回车开始配置，或输入序号，q 退出 > '
choice=${choice:-1}
case "$choice" in
  1|2|3|4|5) ;;
  6) [[ -f "复盘示例.html" ]] && /usr/bin/open "$PWD/复盘示例.html"; exit 0 ;;
  *) exit 0 ;;
esac
if [[ "$choice" == 1 || "$choice" == 3 ]]; then
  (( $+commands[codex] )) || fail '未找到 Codex CLI。请先安装并登录 Codex CLI，重新打开安装器。'
  codex login status >/dev/null 2>&1 || fail '无法确认登录。请在终端运行 codex login status 检查，必要时运行 codex login。项目未修改。'
fi
if [[ -n "${1:-}" ]]; then
  project=$1
else
  project=$(/usr/bin/osascript -e 'POSIX path of (choose folder with prompt "请选择 Codex 桌面端打开的本机项目根目录")') || exit 0
fi
[[ "$project" == /* && -d "$project" ]] || fail '请选择有效的项目根目录。'
project=${project:A}
print -r -- "项目  $project"
if [[ "$choice" == 1 ]]; then
  print '只配置这个项目。请保留本程序所在目录。'
  print '开启守护后，普通问答交给 Codex CLI 复核，消耗账号额度，本机保留明文。'
fi
typeset -a runtime
select_runtime
case "$choice" in
  1) "${runtime[@]}" install "$project" ;;
  2) "${runtime[@]}" check "$project"; exit ;;
  3) "${runtime[@]}" check "$project" ;;
  4) "${runtime[@]}" remove "$project"; exit ;;
  5)
    list=$("${runtime[@]}" review "$project") || exit 1
    print -r -- "$list"
    [[ "$list" == *"复盘编号留空"* ]] || exit 0
    read -r 'id?输入要打开的复盘编号 > '
    [[ -n "$id" ]] || exit 0
    details=$("${runtime[@]}" review "$project" --session "$id") || exit 1
    print -r -- "$details"
    /usr/bin/open "${details##*$'\n'}"
    exit ;;
esac
print ''
print '接下来只需在 Codex 中完成信任和首次验证'
print '1. 在下面的 Codex 终端输入 /hooks。只核对本项目的 UserPromptSubmit、Stop、Interrupt。'
print -r -- "   命令应来自 $PWD。已经受信任的项目请勿再次切换。"
print '2. 回到桌面端，在同一项目根目录新开对话，单独发送 DG 开启。'
print '3. 试问「周末只有四小时，我想写完两个项目，怎么排？」再发送 DG 状态。'
print '   完成数大于 0 才说明已有复核结果。DG 复盘 看原话，DG 关闭 停用。'
print '请在下方输入 /hooks，按 Esc 返回。'
if [[ -t 0 ]]; then
  read -r 'next?记下 /hooks 后回车打开 Codex，输入 q 可稍后用选项 3 继续 > '
  [[ "$next" != q ]] || exit 0
fi
exec codex -C "$project"
