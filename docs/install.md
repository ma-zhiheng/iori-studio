# 在本机启动 Iori Studio

使用 Python 3.11、3.12 或 3.13。请先完整解压仓库，确保启动脚本旁边能看到 `iori` 文件夹、`bootstrap.py` 和 `requirements.txt`。把项目放在自己的可写目录中，路径可以包含中文和空格。首次运行需要联网下载 Python 依赖。

## Windows

双击 `start.bat`，或在项目文件夹的 PowerShell 里运行下面的命令。

```powershell
.\start.bat
```

启动脚本会优先复用这个文件夹中的 `.venv`。首次创建时，脚本按 3.13、3.12、3.11 的次序查询 Windows Python 启动器，再尝试 `python` 命令。不必修改 PowerShell 的脚本执行策略。

## macOS 与 Linux

进入项目目录，运行以下命令。

```sh
sh start.sh
```

脚本会尝试已有的 `.venv/bin/python`，其次寻找兼容的 `python3.13`、`python3.12` 或 `python3.11`。如果系统提示缺少 `venv` 或 `ensurepip`，请先安装与所选 Python 版本配套的虚拟环境组件。

## 可选的本机 AI

普通启动只需要上面的 Python 环境。若要让本机语言模型参与规划和改谱，请先[放置运行库和 GGUF 权重](local-ai.md)。Windows 可双击 `start-local-ai.bat`，其他平台运行 `sh start.sh --local-ai`。这一步与用于音频分离的 Demucs 各自独立。

## 启动选项

| 目标 | Windows PowerShell | macOS / Linux |
| --- | --- | --- |
| 只安装并检查依赖，不开浏览器或服务 | `.\start.bat --check` | `sh start.sh --check` |
| 使用 8790 端口，自己打开浏览器 | `.\start.bat --no-browser --port 8790` | `sh start.sh --no-browser --port 8790` |
| 查看应用的命令行参数 | `.\start.bat --help` | `sh start.sh --help` |

服务只监听本机。以终端显示的网址为准，默认使用 `http://127.0.0.1:8787`。按 Ctrl+C 停止服务。首次试用可以导入自己的音频或 MIDI，无需 API Key。如果没有素材，Windows 可以运行 `.venv\Scripts\python.exe -m iori.walkthrough`，macOS 与 Linux 可以运行 `.venv/bin/python -m iori.walkthrough`，在终端观察一次四小节改谱回放。

## 依赖更新与排错

启动器会在 `.venv/iori-ready` 中保存本次安装使用的 `requirements.txt` 的 SHA-256 摘要。依赖文件变动、找不到记录或关键模块缺失时，下次启动自动调用该虚拟环境中的 pip 重新检查安装。普通启动只检查依赖是否存在，`--check` 会实际加载关键模块。可选资源与外部工具（如 Blender 或本地模型）仍需单独配置。

- **找不到 Python**　先在终端验证 `python --version` 或 `python3 --version`。如果要指定某个已安装版本，可以在仓库根目录运行 `python3.12 bootstrap.py --check`。Windows 也可用 `py -3.12 bootstrap.py --check`。
- **依赖下载失败**　留意 pip 输出所指的具体包和错误，检查网络和 Python 版本，确认当前系统能安装对应依赖后重跑 `--check`。失败的安装不会写入新的完成记录。
- **移动了项目或升级了 Python**　如果旧虚拟环境失效，请先关闭服务，将原来的 `.venv` 重命名为 `.venv-old` 并重新启动。程序会重新建环境。保留 `local` 文件夹和自行设置的 `IORI_HOME` 所在位置，以便继续访问现有项目。
- **端口被占用**　默认端口冲突时程序会尝试空闲端口。手工指定的端口如被占用，请换一个端口重试。
- **已自行安装依赖**　也可以激活自己管理的虚拟环境，直接运行 `python -m iori`。这条命令跳过启动器的依赖检查。
