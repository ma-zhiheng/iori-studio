# 在本机运行改编助手

普通启动使用本地规则，适合力度、移调、时值这类说得清楚的修改。如果想听听模型会怎么处理同一句话，可以让工作室同时启动一个本机模型。两种模式都能生成试听候选，最终由你采纳或放弃。

## 安装一次

先完成[工作室安装](install.md)。以下是实测组合，模型和运行库需要单独下载。只使用你信任的可执行程序和模型文件。

| 文件 | 取得方式 | 放置位置 |
| --- | --- | --- |
| llama.cpp b13595 | [Windows x64 CPU 压缩包](https://github.com/ggml-org/llama.cpp/releases/download/b13595/llama-b13595-bin-win-cpu-x64.zip) · [其他平台](https://github.com/ggml-org/llama.cpp/releases/tag/b13595) | 把程序和随包的动态库一起解压到 `local/llm/runtime/`，使 `llama-server.exe` 直接位于这个目录 |
| Qwen2.5-1.5B-Instruct Q4_K_M | [Hugging Face](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/main/qwen2.5-1.5b-instruct-q4_k_m.gguf) · [ModelScope](https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/master/qwen2.5-1.5b-instruct-q4_k_m.gguf) | 将完整权重改名为 `local/llm/qwen.gguf`，共 1,117,320,736 字节 |

<details>
<summary>本次实测文件的 SHA-256</summary>

| 对象 | 摘要 |
| --- | --- |
| Windows x64 CPU ZIP | `0694c67b00dde53f8db856474cae4b45ae7619bb25dbec16a10dabc540c98a7f` |
| GGUF | `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` |

Windows 下可以用 `Get-FileHash .\local\llm\qwen.gguf` 核对。其他构建或量化版本的摘要会不同。

</details>

## 启动和关闭

Windows 双击 `start-local-ai.bat`。macOS 和 Linux 使用同一目录结构，程序名为 `llama-server`，需要执行权限。可运行 `sh start.sh --local-ai`。本次实机验证环境为 Windows x64 CPU。

也可以显式指定路径。启动器不会下载模型或自动把请求切到云端。

```powershell
.\start.bat --local-ai --llama-server "D:\llama\llama-server.exe" --gguf "D:\models\my-model.gguf"
```

等待终端显示工作室地址。页面顶部应出现「本机 AI」。点击它，选择「测试连接」，检查模型能否按要求输出 JSON。切到「本地规则」只会停止向模型发送新请求。要释放模型内存，请在启动终端按 Ctrl+C。关闭网页标签不会关闭服务。

| 工作模式 | 哪些信息交给模型 | 数据去向 |
| --- | --- | --- |
| 本地规则 | 无 | 只执行本机解析、编配、检查 |
| 本机 AI | 当前指令、参数、偏好、参考特征，必要时读取选区音符 | 本机回环地址上的 llama.cpp |
| 外部 API | 同样的任务上下文，外加你在该模式明确填写的偏好 | 你配置的 Chat Completions 服务，可能收费 |

留言分享需要单独勾选。切换到外部服务会清空本地偏好输入和分享勾选。接口密钥仅供当前页面调用，不会写入乐谱。浏览器选择本机 AI 时只需提供 `local_model: true` 等选项，模型端口和临时访问密钥由 Python 进程管理。服务实现见 [sidecar.py](../iori/sidecar.py) 和 [server.py](../iori/server.py)。

## 第一次改谱

选一个有低音的小节，声部选左手，输入「左手轻一点，右手不变」。试听 B 时留意旋律有没有更清楚。再试「每个音力度减 12」。前一句把幅度留给模型，后一句允许工作室逐音核对。两次都可以放弃，然后回到同一版比较。

如果模型返回了越界操作，工作室会把错误反馈给模型。最多请求五次。遇到无法生成候选的错误，可以点「仅这次用本地规则」，不会重发模型请求，也不会切换后续的工作模式。若另一个窗口已经保存新版本，请先重开工程。

## 用合成乐段复测

在仓库根目录激活虚拟环境。以下两条命令使用同一份谱和同一套判分。第一条不加载模型，第二条会按上面的默认路径单独启动和回收模型，忽略外部 API 环境变量。

```sh
python -m iori.provider_eval --rules --suite phrasing --run
python -m iori.provider_eval --local-ai --suite phrasing --run
```

替换 `phrasing` 为 `numeric`、`indirect` 或 `transfer` 即可复测其余题组。省略 `--run` 只显示计划。退出码 0 表示全部通过，1 表示存在未通过的题，2 表示配置错误。一次评测最多产生 15 次模型请求。上述实测模型的结果不代表其他服务的表现。

[模型与规则逐题对照](model-evaluation.md) · [跟着八小节读源码](first-edit.md) · [模型权限与提案协议](agent.md)

## 排查

- **找不到程序**　确认没有多解压一层目录，所有 DLL 与可执行文件来自同一构建。其他版本若不接受启动参数，先用上面的实测版本。
- **无法加载模型**　先确认文件大小和校验值，再检查可用内存。默认只等待 120 秒。若模型子进程已退出，请重启工作室或切到规则模式。
- **长段落或长提示被拒绝**　实测设置为 6,144 个上下文 token 和最多 384 个输出 token。先试单手、少量小节和一个动作。需要更大上下文时，可自行运行兼容服务，在「外部 API」中配置自己的回环地址。
