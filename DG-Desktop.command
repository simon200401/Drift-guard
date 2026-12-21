#!/bin/zsh
set -eu
umask 077
cd -- "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
for node in "$HOME"/.nvm/versions/node/*/bin(Nom); do
  if [[ -x "$node/codex" ]]; then export PATH="$node:$PATH"; break; fi
done
print 'Drift-Guard  ·  个人试用 0.1.0'
print '1   DeepSeek Harness'
print '2   Kimi Work（实验适配）'
read -r 'choice?选择客户端，回车默认 DeepSeek，q 退出 > '
case "${choice:-1}" in
  1) host=deepseek ;;
  2) host=kimi ;;
  *) exit 0 ;;
esac
print '1   配置到本机（默认）'
print '2   检查接入与登录'
print '3   使用指南'
print '4   移除接入，保留本地记录'
print '5   打开本机复盘'
read -r 'what?选择操作，q 退出 > '
case "${what:-1}" in
  1)
    print '客户端将加载本地插件，默认关闭。只处理单独发送 DG 开启 的会话。'
    print '开启后每轮问答与相关记忆会交给 Codex CLI 的 GPT-6.2 Sol Low，消耗额度，明文保存在本机。'
    print '请在安装前结束进行中的任务。安装不修改模型、账号和系统权限。'
    if [[ "$host" == deepseek ]]; then
      print '将向 ~/.dsh/profiles/desktop/cordis.patch.yml 追加一段插件配置。'
    else
      print '将在 Kimi Work 个人市场登记四个本地事件，提交、完成、中断和失败。需在客户端确认安装。'
    fi
    read -r 'confirm?输入 y 继续安装，其余退出 > '
    [[ "$confirm" == [yY] ]] || exit 0
    ./DG-Desktop install "$host" ;;
  2) ./DG-Desktop check "$host" ;;
  3) /usr/bin/open "$PWD/使用指南.txt" ;;
  4) ./DG-Desktop remove "$host" ;;
  5)
    list=$(./DG-Desktop review "$host")
    print -r -- "$list"
    [[ "$list" == *"复盘编号留空"* ]] || exit 0
    read -r 'id?复盘编号 > '
    [[ -n "$id" ]] || exit 0
    details=$(./DG-Desktop review "$host" "$id")
    print -r -- "$details"
    /usr/bin/open "${details##*$'\n'}" ;;
esac
