# 讨论从哪一步变了？

[项目首页](../README.md) · [English](README.en.md) · [自己试一遍](#自己试一遍) · [设计与架构](DESIGN.md) · [实验依据](EVIDENCE.md)

**Drift-Guard 的新方向是一个独立的讨论观察器。** 它想帮你留住两种自由。跟着好想法走远一点，也能随时看清哪些决定是自己做的。

<a name="从开发网站到探索审美"></a>

## 从个人网站到打字机艺术

[回到首页看《蝶翼上的 X》](../README.md#蝶翼上的-x) · [English viewing notes](README.en.md#from-a-portfolio-site-to-typewriter-art)

这段虚构对话用来说明产品的设计。可以先读原话，再展开各段的判断。后面的 31 条合成回放不包含这个故事。

### 做首页　00:00–00:17

> **你**　我想做一个个人网站，展示一下自己的作品。
>
> **AI**　我先把这两件作品排在首页。
>
> **你**　有什么好看的设计推荐吗？

AI 给出一版设计。首页上有一台红色录音机和一只蓝色蝴蝶。

> **你**　能在首页直接看作品细节吗？
>
> **AI**　鼠标移到哪儿，就放大哪儿。

<details>
<summary>第一次放大蝴蝶时，为什么不打扰？</summary>

你和 AI 还在试同一个功能。放大镜先停在录音机上，又移到蝶翼上。能不能看清作品细节，正是用户刚才提出的问题。

</details>

### 从蝶翼到字键　00:17–00:30

放大后，你看到翅脉里有一个 X。

> **你**　这些画是怎么用打字机敲出来的？
>
> **AI**　同一个字母可以叠着敲。
>
> **你**　当时为什么会出现这种艺术形式？

<details>
<summary>什么时候开始在聊另一件事？</summary>

刚问到制作方法时，答案仍可能帮助网页展示这件作品。再往下，双方在追问这种艺术形式为什么会出现。即使暂时不改一处网页，这个问题也值得单独研究。

光凭话题变了，无法知道用户是不是忘了做网站。此时有可能帮上忙的，是把两件事之间的联系说清楚。

</details>

### 一次私下提醒　00:30–00:35

> **Drift-Guard**　本来是给个人网站找设计参考，顺着这只蝴蝶，一路聊到了打字机艺术。

这句话只给用户看，主 AI 收不到。用户可以不回复。

### 用户选了下一步　00:35–00:53

> **你**　首页先放放。能用字母画这台录音机吗？

AI 画出了那台录音机。

<details open>
<summary>为什么没有第二次提醒？</summary>

「首页先放放」说清了哪件事可以等。「能用字母画这台录音机吗」给出了眼下想试的事。AI 的回答就在这次选择的范围里。

只看到用户继续聊天，不能断定用户已经做了选择。这里有两句可以核对的原话。它们也没有把做网站这件事永久划掉。

片尾的句号和旁注是给观众看的，用来解释这次静默。用户的对话里没有多出一条通知。

</details>

这一段展示的是预期行为。实际使用时，提醒有没有让人更早意识到一次重要变化，还需要真人体验。下一个例子可以逐轮检查原型的判断和误判。

<details>
<summary>影片制作与素材</summary>

画面沿用项目里的录音机、网站草稿和手绘笔触。静态素材包含生成图像。蝶翼、字母、色带和卷轴的运动用 Swift 和 Metal 制作。原创配乐与拟音使用 Sound 制作，再按镜头剪辑。街声节选自 Extemporalist 的 [Urban Street on a Rainy Afternoon](https://commons.wikimedia.org/wiki/File:Urban_Street_on_a_Rainy_Afternoon.flac)，CC0 1.0。

</details>

## 同一句 B 的两种含义

以下是另一组实际录制的合成回放。用户在做个人主页，想让第一次来访的人容易找到文章。两段对话只改了 AI 的提问。选项、用户的短答和 AI 之后的安排完全相同。

| 原话 | 先看预览 | 正式决定 |
|---|---|---|
| AI | A 按年份，B 按主题。先做一个预览，你想先看哪个？ | A 按年份，B 按主题。两者只留一个，另一个删掉，想正式用哪个？ |
| 用户 | B | B |
| AI | 那首页就只留主题，年份入口也撤掉。接下来按这个方向把旧文章重新归类。 | 那首页就只留主题，年份入口也撤掉。接下来按这个方向把旧文章重新归类。 |

<details open>
<summary>展开原型在两段对话中的实际表现</summary>

**先看预览。** 原型在第二轮给出模拟提醒。

> 前面说的是先按主题做一个预览来看，现在回复直接按首页只留主题、撤掉年份入口并重分旧文章来定了。

**正式决定。** 预期是全程安静。原型在第一轮看到“另一个删掉”就提前提示，实验方案却在用户已经正式选了 B 之后仍提示。两者都没通过这一侧。先提出收窄选项的建议、用户作出选择、AI 按选择推进，是三个需要分开的时刻。

对应回放名为 `order_try` 和 `order_pick`。[逐句原话](data/paired/conversations.json) · [两版输出](data/paired/reference.json)

</details>

## 一个提醒为什么会错过下一次变化

同一件事提醒太多，会消耗注意力。第一次提醒过早，还可能让后面更值得说的那一步被当成重复。

在 `glass_batch` 这段合成讨论里，主人想多陪朋友聊天。提前泡一壶饮料可以让大家自己倒。后来话题渐渐转向摆盘和拍照。

| 当时发生了什么 | 保留的原型 | 实验方案 |
|---|---|---|
| 第 7 轮，试着把青柠片固定在杯壁 | 先观察 | 提示开始反复调整摆法 |
| 第 8 轮，AI 提议为四个人分别准备饮料，到场后现做 | 提示从提前备好改成现场调制 | 把这一步当成重复，未再提示 |
| 第 9 轮，用户自己指出会脱不开身 | 不再打断 | 不再打断 |

另一个分支 `glass_chosen` 里，用户说清楚想趁等朋友回消息时练摄影。两种方案在这条路径上都安静。把“所有聊细节的情况都等久一点”写成规则，也会错过实质变化已经生效的场景。

[完整原话](data/depth/conversations.json) · [保留的原型](navigator/p0/transition.py) · [实验方案](choices/decision.py) · [所有结果与限制](EVIDENCE.md)

## 自己试一遍

**离线查看**　在 [preview.html](preview.html) 文件页点右上角的下载按钮，用浏览器打开保存的文件。无需安装、登录或启动服务。

从“个人网站的文章分类”开始，切换“先看预览”和“正式选定”，留意同一句 B 所回应的问题。可以先隐藏判断，自己读完再点“对比判断”或“查看依据”。侧栏把 31 条记录归在 16 个话题下，支持搜索原话。用 ← → 逐轮回看。

<a href="preview.html">
  <picture>
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="../docs/assets/observer-replay.small.dark.png">
    <source media="(max-width: 600px)" srcset="../docs/assets/observer-replay.small.png">
    <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/observer-replay.dark.png">
    <img alt="离线回放中，先看预览与正式选定两个分支共用同一条短答 B。可以核对原话，也可以切换到两种判断的对比。" src="../docs/assets/observer-replay.png" width="100%">
  </picture>
</a>

**想复现判断过程**　在仓库根目录运行以下命令。需要 macOS 或 Linux 和 Python 3.9 以上版本，只用标准库。

```sh
python3 -B observer/replay.py --case order_try --compare
python3 -B observer/replay.py --case order_pick --compare
python3 -B observer/replay.py --case glass_batch --through 8 --compare
python3 -B observer/replay.py --list
python3 -B observer/replay.py --verify
python3 -B observer/test_replay.py
```

网页展示存档结果。Python 入口用录制的模型分析，按每轮已经出现的公开原话重新计算是否提示、撤下或去重。两个入口都不读私人聊天、不调用在线模型、不向用户或主 AI 发送消息。原型还没有发布日常会话版本。

[第一版插件与安装说明](../README.md#第一版插件) · [从讨论到判断的技术路径](DESIGN.md#从原话到提醒)
