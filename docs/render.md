# 钢琴试听与视频导出

## 选择导出格式

| 格式 | 内容 | 使用建议 |
| --- | --- | --- |
| 钢琴 MIDI | Type 1，480 ticks / 四分音符，每只手一轨，另有速度轨 | 导入宿主软件，加载自己的钢琴音源 |
| 原曲转录 MIDI | 按已识别的声部分轨，保留原始 BPM，打击乐使用通道 10 | 对照原曲逐轨校音 |
| MP3 | 44.1 kHz 双声道，256 kbps | 手机试听、发送给合作者 |
| 卷帘 MP4 | 720p 或 1080p，30 fps，H.264 + AAC | 对照四个声部的节奏和实际持键时间 |
| 三维 MP4 | Blender 实际渲染，720p 或 1080p，30 fps，H.264 + AAC | 展示机械手独奏或四手联弹 |
| Blender 工程 | 88 键、演奏者、钢琴内部、灯光、相机、关键帧和打包的 WAV | 自行调整场景、材质和镜头 |

卷帘视频中，薄荷绿和杏色分别表示第一位演奏者的右手和左手，蓝色和粉色表示第二位演奏者的右手和左手。音符越亮，触键力度越强。画面顶部显示当前小节、总小节和速度。琴键随手指释放而熄灭，踏板延音仍可听见。

## 先试听和试渲染几个小节

在改编助手里选择小节，保存版本，打开「导出作品」并勾选「仅导出第 … 小节的演奏」。适用于 MP3、两种视频和 Blender 工程。默认始终导出整曲。选段包含两端小节的所有钢琴声部，忽略校订时选择的手部。第一拍已经按下的音会在片头重新触键，末尾跨出选区的音会截短。不会模拟选区开始前的踏板余响，片尾保留音源的自然衰减。作品包、乐谱、MIDI 与 JSON 仍使用整个版本。

例如，只检查第 25 和第 26 小节的琴键与镜头，可从同一份快照导出两个文件。

~~~sh
python -m iori.recital snapshot.json --bars 25 26 --output local/detail.blend
python -m iori.recital snapshot.json --bars 25 26 --height 720 --output local/detail.mp4
~~~

## 从自己的项目快照重建视频

在编辑器中保存当前版本，导出 JSON 快照。激活项目虚拟环境，进入仓库根目录，将下面的 `snapshot.json` 替换为自己的文件路径。命令只读取本地快照，无须启动网页服务，也不会调用模型。

```bash
python -m iori.recital snapshot.json --output local/performance.blend
python -m iori.recital snapshot.json --output local/performance.mp4 --height 1080
python -m iori.recital snapshot.json --output local/roll.mp4 --roll --height 720
```

第一条命令生成可编辑的三维工程，第二条直接渲染三维影片，第三条生成无需 Blender 的卷帘视频。分辨率参数可选 720 和 1080，默认 1080。工具会验证音高、时值、声部、音符编号和总时长。快照上限为 32 MiB。已有输出文件默认保留，如需覆盖，可以添加 `--force`，新文件完成后才会替换旧文件。

## 渲染三维演奏

三维导出使用本机 [Blender](https://www.blender.org/download/)，已在 Windows 的 Blender 5.3.1 测试。程序依次检查 `IORI_BLENDER_EXE`、系统 PATH 和 Windows、macOS 常见安装位置。卷帘视频无须安装 Blender。

先下载工程检查镜头和指法，再决定是否渲染整首曲子。EEVEE 需要可用的图形设备。若后台启动时图形设备不可用，可设置 `IORI_BLENDER_ENGINE=CYCLES` 使用 CPU 路径，渲染可能需要更长时间。界面导出默认每帧 8 个采样。可将 `IORI_BLENDER_SAMPLES` 调到 24 或 32，取值范围为 1 至 128。

工程使用普通网格、材质与动画曲线，打开文件后无需启用脚本。已渲染的立体声音频会打包进工程，可以离线编辑和转移。使用自选音色库时，若要在另一台电脑上从 JSON 快照重新合成同一音色，需要另外配置音色库。

### 动画如何跟随音乐

键盘使用 2.35 厘米的白键间距。每个琴键绕后方支点旋转，键唇下沉约 1 厘米。手指分配通过动态规划权衡换指、横移与保持按键。程序再根据黑白键高度计算指尖位置、指节弯曲、腕部移动和前臂朝向。连续同音需要留出琴键回弹时间，因此动画中可能提前放开上一个音，MIDI 和导出音频保留原节奏。

### 目前的边界

机械手用于展示演奏动态，指法没有经过钢琴教师校验。大跳、交叉手、极密的四手和弦可能出现穿插或关节伸长。一手同时超出五个音时优先展示新触键，所有有效琴键仍然运动。相同琴键同时触发时画面只显示一个接触点。

## 使用自己的钢琴音色

默认音源用非整数倍泛音、琴弦微小失谐与不同衰减速度合成。可以用本机已有的钢琴单音采样替代合成音。请先准备自己有权使用的采样，每个文件只有一个音，按 MIDI 音高命名，例如中央 C 为 `60.wav`，它上方的升 D 为 `63.mp3`。也支持 FLAC。

在启动 Iori Studio 的终端中设置环境变量。以下是 PowerShell 示例。

```powershell
$env:IORI_PIANO_SAMPLES = "D:\Music\PianoSamples"
python -m iori
```

macOS 和 Linux 可以在启动命令前指定同一变量。

```bash
IORI_PIANO_SAMPLES="$HOME/Music/PianoSamples" python -m iori
```

程序读取采样文件夹的第一层，选择最近的音高，通过变速播放补齐中间音。相差超过六个半音时会使用合成音。推荐每隔三个半音准备一次采样，录音开头留白尽量短，单音自然衰减。每个样本最多读取 9 秒。配置作用于导出的 MP3、MP4 和 Blender 工程，浏览器实时试听使用自己的音源。

也可使用本机 [FluidSynth](https://github.com/FluidSynth/fluidsynth/releases) 和带有默认 0 号钢琴音色的 SF2 文件。程序从 PATH 查找 FluidSynth，或读取显式指定的程序路径。设置 `IORI_SOUNDFONT` 后优先使用它，取消此变量即可恢复单音采样或内置合成。音色库只在本机读取，不会打包进工程。

```powershell
$env:IORI_FLUIDSYNTH_EXE = "D:\Audio\bin\fluidsynth.exe"
$env:IORI_SOUNDFONT = "D:\Music\Grand.sf2"
python -m iori
```

## 时间与限制

导出统一采用固定速度和 4/4 拍。同一只手再次按下同一键，会在新音开始时结束前一个音。启用延音踏板后，可按 1、2、4 拍设定换踏板的周期，默认两拍，MIDI 写入 CC64。关闭踏板可以更清楚地检查各声部的连断。

音频与画面共用一条以四分音符为单位的时间轴，末尾留出 0.8 秒让声音衰减。两种视频导出都会临时存放立体声 WAV，10 分钟约需 106 MB。三维视频还需要容纳无声的中间影片。若卷帘视频的中文或日文标题缺字，请在系统中安装支持这些文字的字体，例如 Noto Sans CJK。
