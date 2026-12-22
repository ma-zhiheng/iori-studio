# 跟着八小节读源码

打开一份至少 33 小节的独奏谱。第 25 小节，左手低音盖住了刚校好的右手旋律。你只想听听第 25–32 小节左手轻一点会怎样。**程序怎么知道哪些音能改？又怎么保证保存的就是刚听过的版本？**

手头没有曲谱也能跟读。文末的三个实验都用合成音符。

## 1. 从小节号找到一个音

在改编助手里将结束小节设为 32，起始小节设为 25，声部选「左手」，输入「左手轻一点」，点击「生成试听版」。

打开 [studio.js](../iori/static/studio.js)，搜索 `setRange((a - 1) * 4, b * 4)`。页面从第 1 小节数起，内部从第 0 拍计时。当前按 4/4 拍处理，每拍一个四分音符。第 25 小节从第 96 拍开始，第 33 小节从第 128 拍开始。于是 `msg()` 返回的内容是

```json
{"text":"左手轻一点","start":96,"end":128,"hand":"L"}
```

在 [agent.py](../iori/agent.py) 找到 `_within`。它检查起拍是否满足 `96 <= t < 128`，再检查手部。同一拍的右手音不在范围内。**只想动左手，就在面板选左手。** 即使选「全部」，程序也能从这句简单要求中识别左手，但复杂句未必能解析出同样的限制。

如果只想改第 25 小节开头同时按下的音，写「绝对拍点 96 左手力度减 12」。[intent.single_onset](../iori/intent.py) 把范围缩到 `[96, 96.25)`，在当前网格上会选中同时起音的整个和弦。「第 1 拍」没有这种定位作用。

## 2. 把一句话变成可检查的操作

`$('revise').onclick` 把当前版本号 `base`、消息和模型配置发往 `POST /api/projects/{pid}/preview`。如果手动改过谱还没保存，页面会先保存一次「修改前快照」。[server.py](../iori/server.py) 的 `preview` 读取该版本，确认它仍是最新版，再调用 `agent.revise`。

点击显示当前模式的按钮，可在「工作模式」中切换。普通启动默认使用本地规则，用 `--local-ai` 启动成功后会多出本机 AI 并默认选中。

| 工作模式 | 谁决定下一步 | 请求发往哪里 |
| --- | --- | --- |
| 本地规则 | `_local_ops` 把「轻一点」映射为 `dynamics`，数值为 −12 | 不请求模型 |
| [本机 AI](local-ai.md) | 这台电脑上运行的模型选择工具 | 浏览器传 `local_model: true`，服务端 `_resolve` 补入本机地址与临时密钥 |
| 外部 API | 自选模型服务选择工具 | 你填写的 Chat Completions 地址，可能计费 |

两种模型模式共用一个循环。模型可用 `inspect` 查看选区、用 `audit` 查询原谱风险、用 `propose` 试改，得到有效提案后用 `finish` 结束。每次修订最多请求五次，每份提案从原稿重新计算。实验二用脚本代替模型，专门复现出错和纠正的过程。

「左手轻一点」只限定方向。[phrasing.direction](../iori/phrasing.py) 要求模型只提交一次负值的力度调整，减多少由模型选。换成「左手每个音力度减 12」，程序还会检查操作数值和覆盖范围。如果逐音核对通过，首轮就能停止请求。两次有效提案的音符完全相同时也会提前停下。**停止请求只得到候选版，保存仍需你采纳。** 详见[助手协议](agent.md)。

三种模式共用 `_apply`。每个操作都不能扩大范围。以减 12 为例，[arrange.py](../iori/arrange.py) 的 `transform` 把力度 65 调到 53，最低保留 1。程序按音符 ID 比较前后两份谱，同时检查改前和改后的起音位置。`arrange.audit` 还检查持键区间，拒绝新增或加重的同键重叠、手距超限等问题。原有风险可能保留。旋律够不够清楚，仍要试听。

## 3. 从试听到保存

[proposals.py](../iori/proposals.py) 的 `stage` 暂存候选，绑定工程和基准版本。浏览器拿到音符、差异和候选 ID。`hear(true)` 播放原版 A，`hear(false)` 播放候选 B，都从选区开头开始。

- **放弃**会请求删除候选并回到 A。前面已经保存的手动修改仍在。
- **采纳 B** 时，候选 ID 放在路径里，请求体只带 `base`。服务端从缓存取回已试听的音符，记录工具和差异，调用 [store.save](../iori/store.py)。整个过程无须重新请求模型。
- **恢复历史**时，浏览器走 `/save`。例如从 v2 恢复 v1，程序读取 v1 的内容，以 v2 为基准写入 v3。v2 仍可查看。

导出时，[delivery.js](../iori/static/delivery.js) 指定已保存的版本。[jobs.submit](../iori/jobs.py) 先取出这一版，再把数据交给后台任务。勾选只导出选段时，MP3、视频和 Blender 工程用 [render.excerpt](../iori/render.py) 截取小节。**导出演奏包含所有声部**，可以听到左右手重新平衡后的效果。

## 三个可复现实验

按[安装说明](install.md)准备环境，在仓库根目录激活虚拟环境。下面所有命令均无需 API 密钥。

### 实验一　跨过切点的音

运行 `python`，把下面的代码粘贴到解释器。

```python
from iori.agent import revise
from iori.render import excerpt

rows = [(95.75, "L", 43), (96, "L", 48), (96, "R", 72), (128, "L", 50)]
notes = [dict(id=str(i), t=t, d=1, p=p, v=65, hand=h) for i, (t, h, p) in enumerate(rows)]
score = dict(bpm=99, settings={"mode":"solo", "span":12}, notes=notes)
b = revise(score, "左手轻一点", 96, 128, "L", {})
print([n["v"] for n in notes])
print([(n["id"], n["v"]) for n in b["notes"]])
cut = excerpt({**score, "notes": b["notes"]}, 25, 32)
print([(n["id"], n["t"], n["d"]) for n in cut["notes"]])
```

原稿四个力度仍是 65。候选中只有编号 `1` 变成 53。编号 `0` 早了四分之一拍起音，编号 `2` 属于右手，编号 `3` 正好落在右边界。

**推演**　为什么导出时编号 `0` 又出现了？编辑按起音筛选，导出看持键时间和片段是否相交。这个音在第 96 拍还剩 0.75 拍，导出会在片头重新触键。切点之前的踏板余响不会重建。

### 实验二　观察两次拒绝

退出解释器，在终端运行

```sh
python -m iori.walkthrough
python -m iori.walkthrough --json
```

回放使用一份独立的四小节谱，选第二小节左手。先看终端列出的五个步骤，再对照 JSON 的 `events` 和 `checks`。

**推演**　假设第 8 到第 9 拍之间全是休止，把操作终点从 8 改到 9 能通过吗？不能。`_narrow` 先检查操作声明的范围，尚未执行修改就会拒绝。

### 实验三　让旧提案失效

运行 [test_review.py](../tests/test_review.py) 中的两个测试。

```sh
python -m pip install pytest
python -m pytest -q tests/test_review.py -k "approval or stale"
```

第一个测试核对采纳结果与试听版完全一致，再恢复旧版。第二个模拟放弃、过期和另一窗口抢先保存。

**推演**　两个窗口同时读到 v1，都通过了最新版检查，谁能提交？`store.save` 在同一事务里用 `WHERE id=? AND rev=?` 更新版本并追加乐谱。第一笔提交后，第二笔匹配不到 v1，得到 HTTP 409。候选本身已经失效时则返回 410。
