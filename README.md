<div align="center">

<img src="iori/static/mark.svg" width="58" alt="Iori Studio" />

# Iori Studio

**面向钢琴改编的人机协同 AI Agent 系统**

简体中文 &nbsp;·&nbsp; [English](README.en.md) &nbsp;·&nbsp; [安装](docs/install.md) &nbsp;·&nbsp; [架构](docs/architecture.md) &nbsp;·&nbsp; [评测](docs/evaluation.md)

[![Studio checks](https://github.com/ma-zhiheng/iori-studio/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/ma-zhiheng/iori-studio/actions/workflows/test.yml)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-15554e?style=flat&labelColor=25332f)](docs/install.md)
[![MusicXML](https://img.shields.io/badge/Score-MusicXML-b27b48?style=flat&labelColor=25332f)](docs/engrave.md)

[![Kawaikunai · Yuika · Piano arrangement by iori](iori/static/showcase/performance.webp)](https://www.bilibili.com/video/BV15bmUzeEms/)

[**▶ B 站演奏视频**](https://www.bilibili.com/video/BV15bmUzeEms/)　 ·　 [**iori 的钢琴改编个人网站**](https://iori-piano.expert-hen-2833.chatgpt.site/)　 ·　 [**五页钢琴谱 PDF**](https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf)

</div>

## かわいくない　·　Kawaikunai

改编《乱马 ½》的这首片尾曲时，我经常只想改副歌的左手。低音再轻一点，跳进收窄一点，右手刚校好的旋律得留住。Iori Studio 把这件事做成了一个可以反复操作的编辑器。选中几小节，听两个版本，再决定保留哪一个。

<p align="center">
  <a href="https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf"><img src="iori/static/showcase/score-1.png" alt="Kawaikunai · 1 / 5" width="48%"></a>
  &nbsp;
  <a href="https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf"><img src="iori/static/showcase/score-2.png" alt="Kawaikunai · 2 / 5" width="48%"></a>
</p>

*原曲 『ユイカ』　/　钢琴改编 iori　/　第 1、2 页，点击查看全谱。*

这份乐谱和 Blender 模拟演奏来自工作室开发前的多轮人工校订，也是这个项目的起点。

## 本地运行

需要 64 位 Python 3.11–3.13。首次启动会创建虚拟环境并下载依赖。

**Windows**　[下载 ZIP](https://github.com/ma-zhiheng/iori-studio/archive/refs/heads/main.zip)，完整解压后双击 `start.bat`。

**macOS / Linux**

```sh
git clone https://github.com/ma-zhiheng/iori-studio.git
cd iori-studio
sh start.sh
```

浏览器默认打开 [127.0.0.1:8787](http://127.0.0.1:8787)。普通启动就能编配、校订和导出。点页面上方的「本地规则」可以切换工作模式。

| 想怎么改 | 如何开始 |
| --- | --- |
| 已经想好改哪几个音 | 用本地规则试试「第 2 小节左手力度减 12」 |
| 想让模型在电脑上运行 | [安装 llama.cpp 和本机模型](docs/local-ai.md)，再用 `start-local-ai.bat` 或 `sh start.sh --local-ai` 启动 |
| 已有 API | 选择「外部 API」，填写 Chat Completions 地址、模型名和密钥。服务商可能收费 |

## 校订八小节

1. **导入**　上传 MP3、FLAC、WAV 或 MIDI。已有钢琴 MIDI 可从「我的乐谱」直接打开校订。对照人声或乐器时，可上传同步分轨或安装[本地分离模型](docs/stems.md)。
2. **编配**　选择独奏或四手联弹，设置难度、单手跨度与织体密度。可用 MIDI、MusicXML 作参考，也可以把同一首歌的原曲和改编谱[配成一组](docs/pairs.md)。
3. **试听**　圈选副歌，输入「左手轻一点，右手不变」。切换 A / B，对照卷帘里标出的改动，点击五线谱定位到具体的音。采纳后写入新版本。
4. **出版**　导出 PDF、演奏者分谱、MusicXML、MIDI 或 MP3。可先[选几小节试渲染](docs/render.md#先试听和试渲染几个小节)，再输出 1080p 落音视频、Blender 演奏视频和可继续编辑的 `.blend` 工程。

<details>
<summary><strong>没有录音或 API 密钥？用四小节看一次改谱过程</strong></summary>

启动过一次工作室后，在项目目录运行。Windows 用 `.venv\Scripts\python.exe -m iori.walkthrough`，macOS 和 Linux 用 `.venv/bin/python -m iori.walkthrough`。

演示选中第二小节左手。助手尝试修改右手和延长选区，两次都收到拒绝。修正后的四个音力度各减 12，时值各缩短四分之一拍。加上 `--json` 可以逐轮查看操作和检查结果。

模型回复来自本机脚本。查谱、拒绝越界和生成候选使用编辑器的同一套代码。[如何测试自己的模型](docs/agent.md#用自己的模型做小规模验证)

</details>

### 「轻一点」到底改了什么

同一份校订稿，第 25–32 小节有 103 个左手音、76 个右手音。让本机模型决定「轻一点」的幅度，这次它选了 −10。明确写「力度减 12」，结果就是 −12。两次都只动了左手力度，原稿保持不变。

[跟着这八小节读源码](docs/first-edit.md) · [对照实验与失败案例](docs/model-evaluation.md) · [《かわいくない》校订记录](docs/verification.md)

## 改编经验如何影响下一首曲子

同样是分解和弦，主歌里每两拍的起音位置可能与副歌完全不同。Iori 按乐段记录这些节奏形状，以及八度叠加、句间填充和低音移动的统计。下一首曲子需要副歌伴奏时，编配器检索相应音型，再用**新曲的和声**决定实际音高。

| 测试 | 对照 | 结果 |
| --- | --- | --- |
| [伴奏节奏复现](docs/evaluation.md) | 全曲共用音型 → 按乐段取音型 | 完全匹配的两拍单元从 304 增至 704，分母均为 960 |
| [主旋律起音识别](docs/stems.md) | 原曲混音 → 已有独立人声轨 | 《かわいくない》音高及起音 F1 从 0.534 增至 0.692 |

第一项是给定段落标签的合成实验。第二项使用一首开发曲目和 612 个校订音符，起音容差为 100 毫秒。两项测试都不能衡量编曲是否好听。

## 工程文档

[系统架构](docs/architecture.md) · [助手工具与权限](docs/agent.md) · [声部规划](docs/arrange.md) · [本地谱库](docs/references.md) · [编辑器](docs/editor.md) · [制谱](docs/engrave.md) · [渲染](docs/render.md) · [验收与复现](docs/verification.md)

<details>
<summary>运行测试</summary>

在仓库根目录激活虚拟环境。浏览器模块测试使用 Node.js 22.7+。

```sh
python -m pip install pytest
python -m pytest -q
python -m iori.agent_eval
python -m iori.evaluate
node --test tests/editor.mjs tests/drafts.mjs tests/provider.mjs
```

</details>

**范围与数据**　当前按固定速度、4/4 拍和十六分音符网格处理。复杂混音和自由速度需要人工校正。扫描 PDF 需先转成符号谱。升级前请备份 `local/`。模型接收请求、偏好、统计和必要的选区音符，历史留言需主动勾选。音频和完整参考谱留在本机。请只使用有权处理和发布的素材。
