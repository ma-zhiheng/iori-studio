# Iori Studio｜面向钢琴改编的人机协同 AI Agent 系统

**Local-first piano arrangement · Human-in-the-loop editing · Score & performance rendering**

把一段录音改成可弹的钢琴谱。你可以单听左手，圈出不满意的四小节，让助手尝试新的伴奏，比较前后两版，再决定是否写入乐谱。作品留在自己的电脑上，模型由你选择。

## 从一首改编曲开始

**《かわいくない》 · Kawaikunai**　原曲 『ユイカ』　钢琴改编 iori

[![点击观看 iori 在 B 站发布的《かわいくない》钢琴改编](https://iori-piano.expert-hen-2833.chatgpt.site/assets/performance.webp)](https://www.bilibili.com/video/BV15bmUzeEms/)

**[在 B 站观看演奏视频](https://www.bilibili.com/video/BV15bmUzeEms/)　·　[在线翻阅钢琴谱](https://iori-piano.expert-hen-2833.chatgpt.site/)　·　[下载五页总谱 PDF](https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf)**

这首作品是 Iori Studio 的起点。改编时，我反复试听副歌的八度与低音，在卷帘上标出需要调整的位置，再逐段检查单手跨度、力度和踏板。视频使用 Blender 模拟演奏，音频来自校订后的改编谱。这里展示的是当时人机协作、反复打磨的成品。下面的原创示例可以用仓库里的代码重新生成。

## 在本机复现

**[独奏谱](examples/solo.pdf)　·　[四手联弹谱](examples/duet.pdf)　·　[四轨 MIDI](examples/duet.mid)　·　[1080p 演示视频](examples/tide.mp4)**

[![《潮汐来信》四手联弹的音符和琴键可视化](examples/tide.png)](examples/tide.mp4)

*《潮汐来信》是一首随项目提供的原创十二小节练习曲。上图截自本机生成的四手联弹视频，每种颜色对应一只手。*

## 快速开始

需要 64 位 Python 3.11–3.13，推荐 3.13。首次安装需要联网获取依赖。应用使用 Python 和浏览器，无需安装 Node、Blender 或独立的 FFmpeg。

**Windows**　下载 [ZIP](https://github.com/ma-zhiheng/iori-studio/archive/refs/heads/main.zip) 并完整解压，双击 `start.bat`。首次运行会创建独立的虚拟环境。保留终端窗口，关闭服务时按 Ctrl+C。

**从源码运行**

```bash
git clone https://github.com/ma-zhiheng/iori-studio.git
cd iori-studio
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell 可改用 .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m iori
```

浏览器会打开终端显示的本地地址，默认 [127.0.0.1:8787](http://127.0.0.1:8787)。也可运行 `python -m iori --no-browser --port 8790` 指定端口。请在仓库根目录运行全部命令。

## 第一次校订

1. 首次启动会自动打开《潮汐来信》。点播放，试着单听左手，打开循环听第 1–4 小节。
2. 在改编助手里点「左手轻一点」，生成试听版。用「听 A」「听 B」比较原版和候选版。只有采纳才会保存助手的修改。
3. 双击空白处添加音符，拖动改变音高和起点，拖动右边缘改变时值。点一个音符可精调力度、时值、音高和声部。右键删除。手动修改请点击「保存版本」。
4. 用 Shift 拖选乐段，写一条留言。点校订记录可回到相应位置。历史版本能试听，恢复时会另存新版。
5. 点击「总谱」检查排版，在「导出作品」选择分手 MIDI、MusicXML、PDF、MP3、高清 MP4 或 JSON 快照。四手联弹总谱把两位演奏者排在同一行系统中。

## 改编自己的歌

在「新建改编」导入录音或 MIDI。支持 MP3、FLAC、WAV、M4A、AAC、OGG、Opus、AIFF、WebM。录音最长 10 分钟，单文件最多 280 MB，全部文件合计须小于 320 MB。源 MIDI 会重新提取主旋律和和声，已有精编 MIDI 需要先保留原件。

- **设定演奏条件**　可选独奏或四手联弹、三档难度、最大同时持键跨度、织体密度、力度和延音踏板。风格有抒情、古典、动漫、爵士与极简。
- **导入本地参考**　每次最多 12 份 MIDI、MusicXML 或 MXL。程序按密度、手型跨度、力度与分解型起音调整编配。可以运行 `python -m iori.references "乐谱文件夹"` 建立[可搜索的本地索引](docs/references.md)，随后按曲名、作者或织体选谱。
- **听原曲**　使用导入录音的项目可从当前拍位切回原曲，具体可播放的音频格式取决于浏览器。自动估计速度有偏差时，填入已知 BPM 重新导入。
- **检查与试弹**　查看同键重叠、跨度、持键数、双手交叠与快速跳跃提示。检查结果用于确定试弹顺序，不能代替真人验证。

## 带上自己的模型

点顶部「本地模式」，填入兼容 Chat Completions 的服务地址、模型 ID 和你自己的 API Key。地址通常以 `/v1` 结尾，也可填写完整接口地址。远程服务要求 HTTPS，本机回环地址允许 HTTP。模型需要能遵循 JSON 输出指令。配置只存在当前页面，刷新后需重新填写。

| 环节 | 本地执行 | 可选的模型参与 |
| --- | --- | --- |
| 分析与编配 | 音高路径、和弦估计、配器规则、左手音区规划 | 结合文字、统计摘要与参考特征决定编配参数 |
| 局部校订 | 限定拍位和手部，执行音符操作，检查约束 | 按需查看音符、检查问题、提出修改、根据结果调整 |
| 交付 | 试听、版本管理、制谱、音视频渲染 | 无需调用模型 |

离线时支持常用指令，例如「右手加八度」「左手轻一点」「缩短跳音」。在线模式每次初稿规划至多调用一次，局部修改至多五轮。模型只能调用限定的音乐操作，无法执行任意代码。见[改编助手的工具与边界](docs/agent.md)。

## 本地数据与限制

- 乐谱、版本、留言和原始音频副本默认保存在项目的 `local/`。可用 `IORI_HOME` 指定其他目录。更新或移除程序前请备份该目录。JSON 导出包含当前版本参数、作品名和留言，分享前请检查。
- 只在可信电脑上运行，保持服务绑定回环地址。开启模型功能后，所选服务会收到请求文字、必要的统计数据或选区音符，并可能计费。程序不会向模型发送整份录音、参考谱文件或其文件名。
- 当前按固定 4/4 拍、十六分音符网格和单一速度处理。混音分析提取一条主要旋律并估计三和弦，强鼓点、和声人声和自由速度需要人工校订。总谱仅含编配后的钢琴声部。扫描 PDF 未接入自动识谱。
- 视频采用 88 键与落音动画。默认试听使用合成钢琴，导出可加载[本地钢琴采样](docs/render.md)。暂不支持三维人物和指法动画。

## 工程与测试

[音频转谱](docs/listen.md) · [左右手分配与动态规划](docs/arrange.md) · [参考谱检索](docs/references.md) · [改编规则](skills/piano-arrangement/SKILL.md) · [五线谱排版](docs/engrave.md) · [音视频渲染](docs/render.md)

```bash
python -m pip install pytest
python -m pytest -q
python -m examples.build
```

测试使用原创输入与模拟模型响应，不需要第三方 API Key。最后一条命令会重建并覆盖示例总谱、MIDI、视频和预览图。工程来源于钢琴改编实践，开发过程中使用了 AI 编程辅助。请只导入和分享有权使用的音乐与素材。
