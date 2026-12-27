# Drift-Guard · 立场守护

**提醒只给你看。接下来聊什么，你来定。**

Drift-Guard 是一个对话观察原型。和 AI 聊得正投入时，它可以私下提醒你一次，让你看见讨论是怎么从最初的问题走到这里的。

**当前开放离线回放。** 你可以查看 31 条合成对话，暂不接入个人聊天。

[English](README.en.md) · [看概念片](#蝶翼上的-x) · [试试回放](#试试回放) · [设计复盘](docs/decision.md) · [源码](observer/navigator/p0)

<a href="#蝶翼上的-x">
  <picture>
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/observer-story.small.dark.png">
    <source media="(max-width: 600px)" srcset="docs/assets/observer-story.small.png">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/observer-story.dark.png">
    <img alt="从做个人网站到聊打字机艺术。Drift-Guard 把最初的建站目的和当前讨论放到了一起。" src="docs/assets/observer-story.png" width="100%">
  </picture>
</a>

## 蝶翼上的 X

本来在做个人网站，怎么聊起了打字机艺术？

https://github.com/user-attachments/assets/f944e699-72b8-4cc0-8013-37886ddd2a91

**产品概念片 · 53.4 秒**　[下载 1080p](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-1080p.mp4) · [下载 4K](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-4K.mp4) · [逐段看判断依据](observer/README.md#从个人网站到打字机艺术)

片中作品、对话和提醒均为情境演示。[31 条合成对话的回放结果](observer/EVIDENCE.md)单独记录。

## 如果 AI 没有犯错，为什么还需要提醒？

你想试试访客能不能在首页直接看清作品细节。鼠标移到蝴蝶上，才发现翅膀是字母排出来的。顺口问一句怎么画，也很自然。再往下，你和 AI 已经聊起了这种艺术形式的来历。

每一步都接得上。**聊得正投入时，你可能想不到要停下来问一句「我们是怎么聊到这儿的？」**

> **Drift-Guard**　本来是给个人网站找设计参考，顺着这只蝴蝶，一路聊到了打字机艺术。

你看完提醒，接着对 AI 说「首页先放放。能用字母画这台录音机吗？」

**这次，Drift-Guard 保持安静。** 你已经说了要把什么放一放，也选好了眼下想试的事。主 AI 看不到提醒，你也不用回复它。想回看时，可以沿时间线找到当时的原话。

## 试试回放

[打开回放文件](observer/preview.html)，在 GitHub 文件页右上角点 **Download raw file**，用浏览器打开保存的 HTML。无需安装、登录或配置模型。

**先试「个人网站的文章分类」。** 隐藏判断，读完两个分支，再点「对比判断」。两次用户都只回了一个 B，AI 随后都要撤掉按年份浏览的入口。

| AI 前一句问了什么 | 用户选 B，决定了什么？ |
| --- | --- |
| 先做一个预览，你想先看哪个？ | 先看按主题的预览。是否撤掉年份入口还没定。 |
| 两者只留一个，另一个删掉，想正式用哪个？ | 正式采用主题入口，去掉年份入口。 |

第一段里，原型看出了 AI 把预览当成了定稿。第二段本该安静，两种方案却都多提醒了一次，时点还不一样。[查看原话和反例](observer/README.md#同一句-b-的两种含义)

### 复现判断

下载仓库后，在根目录运行。支持 macOS 和 Linux，只需 Python 3.9 或更高版本的标准库。

```sh
python3 -B observer/replay.py --case order_try --compare
python3 -B observer/replay.py --case order_pick --compare
python3 -B observer/replay.py --verify
```

网页展示保存的结果。命令行用当时记录的模型分析逐轮重算，覆盖 **31 条路径、149 轮交流**。部分路径共享前文。回放能检查系统何时提醒、引用了什么，也能找到误判。真实讨论中，这句话有没有帮上忙、是不是打扰了用户，还需要真人体验。

[设计复盘](docs/decision.md) · [判断与实现](ARCHITECTURE.md) · [验证结果和局限](observer/EVIDENCE.md) · [文档](docs/README.md) · [历史版本](archive/v1/README.md)
