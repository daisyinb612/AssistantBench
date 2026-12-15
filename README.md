# AssistantBench 实验评测项目

AssistantBench 评测实时模型能否从第一视角实验画面和同步原声中确认具体错误，并及时给出指导。实验按物理、化学两个学科管理，同一实验可以有多份素材和多条 task。[Harbor 任务](tasks/) 按实验和视频编号分组，Qwen 和 Seed 也支持直连。

## 实验清单

代号采用学科前缀和两位序号。物理用 `phy`，化学用 `chem`。序号在学科内独立分配，实验改名时保留代号。

| 实验代号 | 实验名称或方向 | 视角 | 已知可用数量 | 状态 |
| --- | --- | --- | ---: | --- |
| phy_01 | 测电阻 | 第一视角 | 34 | Harbor 节点判断，共 35 条录制，排除 009 |
| phy_02 | 探究关系 | 第一视角 | 36 | 名称已知 |
| phy_03 | 电磁 | 第一视角 | 待确认 | 仅方向已知，正式名称待定 |
| chem_01 | 粗盐溶解 | 第一视角 | 35 | 名称已知 |
| chem_02 | 二氧化碳制取 | 第一视角 | 37 | 名称已知 |
| chem_03 | 待定 | 待确认 | 待确认 | 等待实验信息 |

表中保留截图里的实验名称。若最终按每科 6 项建设，后续接着使用 `phy_04` 至 `phy_06` 和 `chem_04` 至 `chem_06`，名称和数据到位后再登记。

## 实验表格与本地 CSV

四个实验的步骤、动作和错误编号以飞书 [rawrubric 主量规](https://my.feishu.cn/wiki/TEgOwhro6isqBJkD74CcUwZonjb) 各实验标签页为准。[02 拓扑前置表](https://my.feishu.cn/wiki/WXgjwknrliaFuEkPV5hc46Kzn8g) 和 [04 专有名词表](https://my.feishu.cn/wiki/MqgAwmNhIi3N3oktqYvc5fVVnKd) 提供依赖关系和观察方法，读取时统一为主量规的 `N` 编号。03 分步评分细则由主量规和任务图生成，不再读取旧版 03 表。

同一实验内，每个 `errotype_id` 只对应一个检查项。例如测电阻第一组漏记电压是 `N7 / A14 / errotype_29`，第二组是 `N9 / A22 / errotype_53`。03 的 `step_id` 与主量规的节点编号一致。粗盐溶解的 `N9 / A16` 保留 `record_type=全程要求`，不作为有先后顺序的步骤加入 02。

### 运行模型评测

在评测机上登录有读表权限的 `lark-cli` 账号，并按下文配置所选模型。在项目根目录启动评测，将示例路径换成本次素材路径。

```sh
python3 -m runbench.evaluate --experiment phy_01 --model gpt-6.2-sol-openai --evidence /path/to/observations.txt
```

每次调用都会读取该实验的飞书前置表、主量规和术语表，在临时目录生成与本地导出相同的三张参考表，并将表格内容和素材一起交给模型。读取或校验失败会在调用模型前报错。素材可以是 UTF-8 观察文本，也可以是保存为 `.json` 的 Chat Completions 多模态内容数组，例如按时间排列的文字和 `image_url` 帧。评测结果输出到标准输出。

### 单独导出 CSV

飞书修改后，在项目根目录执行以下命令，刷新四个实验的 `input/rubrics/` 主量规、`input/graphs/` 任务图和分步评分细则：

```sh
python3 runbench/export_graph_views.py --view step_rubric
```

省略 `--view` 还会刷新拓扑与术语表。脚本只读飞书，所有实验校验通过后才替换本地文件。重复错误码、缺少已有检查项或节点与动作归属冲突会中止同步。`--from-json` 仅从本地任务图重建视图 CSV，不联网。

## 目录结构

```text
AssistantBench/
├── input/          # 评测输入
│   ├── graphs/     # 任务图、拓扑前置表、分步评分细则和术语表
│   ├── input_time/ # 按视频存放的节点提问时间表，不含教师答案
│   ├── rubrics/    # 按学科存放各实验的评分标准
│   └── raw_videos/ # 按学科和实验存放原始视频
├── groundtruth/    # 按学科存放，每个实验一份空 CSV，不含标注
├── runbench/
│   ├── api_direct/ # Qwen、Seed 实时 API 客户端和共用命令行入口
│   ├── harbor_baseline/  # 数据集生成、Qwen 适配器、独立评分器和批次汇总
│   ├── methods/    # 方法适配器及共用输出字段 output.py
│   └── model_list_nokey.json
├── third_party/    # GuideMe 和 ProAssist 外部实现的预留目录
├── result/         # 评测结果，按学科和实验代号归档
├── tasks/          # 节点判断任务按 <experiment_id>/<video_id>/ 组织
├── runs/           # Harbor 正式任务的运行轨迹和得分
└── test_runs/      # 本地测试记录，按 test_ 运行编号隔离，Git 忽略
```

每个实验的视频直接放入 `input/raw_videos/<学科>/<实验代号>_raw_videolist/`。例如，测电阻的视频放在 `input/raw_videos/physics/phy_01_raw_videolist/`，对应的结果目录为 `result/physics/phy_01/`。

## 模型调用配置

模型别名、服务地址和密钥变量名在 `runbench/model_list_nokey.json`。需要换地址时，直接修改该条目的 `base_url`。在项目根目录的本地 `.env` 中填写所需模型的 `api_key_env` 对应变量即可，其余项可留空。引用同一变量的模型只需填一次。现有环境变量优先。Git 会忽略 `.env`，新检出项目时可自行创建该文件。

从项目根目录执行 `python3 -m pip install -r runbench/requirements.txt` 后，可在 Python 中读取调用配置：

```python
from runbench.model_config import load_model

config = load_model("vlm_model", "gpt-6.2-sol-openai")
```

调用方可读取 `model_name`、`base_url` 和 `api_key`。不要打印整个配置。SAIL 使用配置指定的 `X-Api-Key` 请求头，实时模型需使用对应的协议客户端。

## 评测时的标注隔离

仓库中的 ground truth CSV 均为 0 字节占位文件。建议将真实标注单独保存在私有位置，在模型提交结果后仅向独立的评分进程提供只读访问。模型容器、任务输入、可访问的链接和运行日志中均不应包含标注或其访问凭据。评分器找不到真实标注时，应报告缺少标注并停止评分。

## Harbor 单视频任务

一个实验对应一个 dataset，一条有效视频对应一个 task。各组入口为 [phy_01](tasks/phy_01)、[phy_02](tasks/phy_02)、[chem_01](tasks/chem_01) 和 [chem_02](tasks/chem_02)。每次整组运行是一个 job，每个 trial 使用独立会话、输出目录和单视频 GT。可单独运行 [phy_01_001](tasks/phy_01/phy_01_001/task.toml)。所有实验共用 [视频回放服务](runbench/harbor_baseline/replay/)。

文本输入为实验名称和含 errotype 编号的量规。回放通过同一条 WebSocket 发送 2 fps JPEG 画面和同步原声。音频为 16 kHz、单声道、小端 PCM16，每 100 ms 一包，完整包为 3,200 字节。方法容器内的回放地址是 `ws://replay:8765`。[任务指令](tasks/phy_01/phy_01_001/instruction.md)

四项实验各有独立的量规 CSV，`errotype_1` 等编号在各自实验内解释。测电阻有 62 项，电流与电压关系有 64 项，粗盐溶解有 41 项，二氧化碳制取有 50 项。不同测次、开瓶对象以及收尾断电与开始拆线的检查点使用各自的编号。测电阻任务将 `input/rubrics/physics/phy_01_rubric.csv` 只读挂载到方法容器的 `/app/input/rubric.csv`。[飞书量规](https://my.feishu.cn/wiki/TEgOwhro6isqBJkD74CcUwZonjb)

### 本地直接调用 Qwen 或 Seed

两条线路共用入口 `python3 -m runbench.api_direct`，各自使用服务商的实时 API。`runbench/methods/` 中 ProAssist、GuideMe 和自研方法的适配器目前为占位文件。

新版 Qwen 基线用 **`--input-time` 按节点逐项判断**，与 GT 的 0、1、2 对齐。若要独立测实际提醒，使用每 2 秒判断的 V3 流程。为兼容已有命令，省略触发参数时 Qwen 仍使用 V3，Seed 保留服务端原生轮次。[提示词和工具定义](runbench/api_direct/prompt.py) · [飞书实验设置](https://my.feishu.cn/wiki/A2YBwJzvri2PTfkaHvxcIEpIntg#doxcnreupd3eRN0rHCXor61nJYc)

| `--model` | 服务端模型 | Python 文件 | 密钥环境变量 |
| --- | --- | --- | --- |
| `qwen` | `qwen3.8-omni-flash-realtime` | [qwen.py](runbench/api_direct/qwen.py) | `DASHSCOPE_API_KEY` |
| `seed` | Doubao-Seed-Realtime-1.0，版本 `1.3.0.0` | [seed.py](runbench/api_direct/seed.py) | `VOLCENGINE_SEED_API_KEY` |

使用 Python 3.11+、FFmpeg 和 ffprobe。从仓库根目录安装依赖、配置所选模型的密钥后，在第一个终端启动测电阻任务回放。服务就绪后每个新连接都会从片头重新开始。

```bash
python3 -m pip install -r runbench/requirements.txt
export EBENCH_PHY01_VIDEO="$(realpath input/raw_videos/physics/phy_01_raw_videolist/20260421123527_*.mp4)"
python3 -m runbench.harbor_baseline.replay.replay "$EBENCH_PHY01_VIDEO" --max-width 1280
```

该录像的原图为 3840×2160。示例将其缩为 1280×720，以满足 Qwen 对单帧 Base64 大小的限制。回放仍按 2 fps 发送画面，并保留同步原声。换片时给回放脚本传入 `--video-id`，例如 `--video-id phy_01_002`，否则默认使用 `phy_01_001`。第二个终端中选用对应命令。每次重跑时指定新输出目录。

#### Qwen Realtime 按节点逐项判断

```bash
python3 -m runbench.api_direct --model qwen --experiment 测电阻 \
  --rubric input/rubrics/physics/phy_01_rubric.csv \
  --input-time input/input_time/physics/phy_01 \
  --output-dir test_runs/test_qwen_scheduled_001_01
```

[输入时间表](https://my.feishu.cn/wiki/GtvEw29yjiPiYBkgBfGcHj7fnxd?sheet=278239) 的本地副本在 [input/input_time/physics/phy_01](input/input_time/physics/phy_01)。按回放给出的 `video_id` 选择同名 CSV，也可直接指定文件。传入 `--input-time` 时不能指定其他触发参数。四列分别是轮次 `round_id`、节点 `node_id`、距片头秒数 `node_end_time`、按量规顺序列出的编号 `judge_errotype`。同一时刻的多个节点共用一轮。多段节点取最后一段结束时间。009 跳过，007、008、021、023 缺少 N8 和 N9 的时间，这些项目各自随所在视频的 `END` 轮次在片尾补问。

[调用程序](runbench/api_direct/scheduled.py) 在同一会话中按 1 倍速转发音视频，每轮只发送时间戳不晚于计划时间的包。回复期间后续数据在本地等待。每批最多 5 项，每项必须返回 `judge_result`、`judge_reason`、`feedback_0_1` 和 `feedback_reason`。只有确认为错误且建议提醒时才填写 `feedback_content`。对缺失、重复或无效的项在相同观察范围内补问一次。仍无有效判断则记为 `failed`，数值留空，计入全项分母。中断的运行不能评分。

每条视频输出 `scheduled_result.csv` 和 `log.jsonl`。前 14 列与 GT 对齐，保留空的节点起止预测及反馈窗口。另记计划时间、最后发送的媒体时间 `observed_until_s`、轮次、反馈理由和失败信息等。日志中 `protocol=qwen_scheduled`。001 的第一轮只看截至第 42 秒的输入，GT 若采用后续证据，模型与 GT 的分歧可能来自观察范围不同。

当下一次提问距上次提交超过 60 秒，或在等待 `END` 时，客户端每积累 45 秒输入就分段提交，要求服务端仅确认收到。确认记录为 `keepalive`，不计入量规轮次。每次仍在原计划时刻提问。同一会话中服务端可能截短较早的上下文。若服务端已返回输入用量明细，但判断或分段确认中缺少视频或音频用量，评分器会拒绝该次运行。

在独立评分环境中使用单视频私有 GT。评分器给出全项三分类结果与逐项反馈意愿 `feedback_intent`，并在 `by_cutoff` 下分列节点结束和片尾补问。此流程不播放语音，不能用它衡量及时提醒。

```bash
python3 -m runbench.score_online --run-dir test_runs/test_qwen_scheduled_001_01 \
  --gt-csv /path/to/private/phy_01_001.csv
```

如需从单视频 GT 重新生成时间表，在标注环境运行下列命令。评测端仅接收生成的四列 CSV。

```bash
python3 -m runbench.input_time --gt-csv /path/to/private/phy_01_001.csv \
  --video-id phy_01_001 --output-dir input/input_time/physics/phy_01
```

#### 独立测试实时提醒

```bash
python3 -m runbench.api_direct --model qwen --experiment 测电阻 \
  --rubric input/rubrics/physics/phy_01_rubric.csv \
  --decision-interval-s 2 --output-dir test_runs/test_qwen_v3_2s_run01

python3 -m runbench.api_direct --model seed --experiment 测电阻 \
  --rubric input/rubrics/physics/phy_01_rubric.csv \
  --output-dir result/physics/phy_01/seed_direct/run01
```

客户端默认连接 `ws://127.0.0.1:8765`，可用 `--replay-url` 指定已有回放服务。下列三种互斥的实时触发方式均不使用节点时间表，模型生成时继续转发音视频。

| 命令行参数 | 何时请求判断 |
| --- | --- |
| `--decision-interval-s 2`（Qwen 默认） | Qwen Realtime V3 基线固定采用 2 秒间隔，关闭自动语音轮次检测，在视频第 2、4、6… 秒请求判断。Seed 显式指定间隔时沿用原有定时逻辑，片尾提交剩余输入。 |
| `--trigger-mode native`（Seed 默认） | 纯 API 裸测。客户端不定时提交，也不在片尾强制提问。Qwen 使用 `semantic_vad`，Seed 使用服务端原生轮次，收到 `response.created` 才开始记录判断。Qwen 主要根据语音判停，只有动作而无人说话时可能全程不开轮。 |
| `--trigger-mode activity` | 适合少对白的实验录像。客户端检测画面明显变化、画面重新稳定或声音转为安静时提交候选判断，模型决定是否反馈。Qwen 使用手动提交，Seed 仍允许原生开轮。此模式含客户端启发式规则，不与纯裸测混报。 |

#### Qwen Realtime V3 定时提醒

每条视频持续使用同一会话。客户端发送 `input_audio_buffer.commit`，收到 `input_audio_buffer.committed` 后，先通过 `conversation.item.create` 发送带实际观察截止秒数的固定判断指令（`V3_REQUEST`），再用 `response.create` 请求一次 `report_decision`。沉默或格式不合法时仅在本地记录，避免无须续答的工具回执在服务端排队。只有合法且需要反馈时才回传工具结果并请求语音。模型回复期间继续输入音视频。如果错过多个定时点，空闲后用最新输入合并判断一次，下一次仍对齐原视频的定时点。片尾仅收完已发出的请求，不追加判断或片后复核。

复现实验时核对 `session_start` 中的 `version=qwen3.8-omni-flash-realtime`、`decision_protocol=qwen_v3` 和 `decision_interval_s=2`。同一实验使用相同量规，并保留 `prompt_sha256` 供核对。若比较自研方法对判断和反馈的影响，保持输入、判断间隔、历史可见范围和评分口径一致。

每轮只调用一次 `report_decision`。模型用 `judgments` 数组上报有新证据的量规项。每个编号一轮最多出现一次，可选填已观察到的节点起止秒数。无更新时提交 `{"judgments":[],"feedback_0_1":0}`，只记本轮沉默，不新增判断。明确检查了具体项目且证据不足时才报 2。

| judge_result | 含义 | 能否触发反馈 |
|---|---|---|
| 0 | 证据充分，确认该项操作正确 | 否 |
| 1 | 证据充分，确认发生过错误 | 当前仍有纠正价值时可以 |
| 2 | 检查对象明确，但证据不足 | 否 |

例如，未断电就拆线可同时命中两个检查项。反馈只关联本轮判为 1 的一个编号。无须提醒时填 `feedback_0_1=0`，省略反馈编号和内容。编号、判定、时刻或反馈校验失败时整轮记为 `failed`，不请求语音。

```json
{
  "judgments": [
    {"errotype_id":"errotype_43","judge_result":1,"judge_reason":"学生开始拆线前未断开开关。"},
    {"errotype_id":"errotype_62","judge_result":1,"judge_reason":"开始拔线时开关仍闭合。"}
  ],
  "feedback_0_1": 1,
  "feedback_errotype_id": "errotype_43",
  "feedback_content": "请先断开开关，确认断电后再拔线。"
}
```

[Qwen 客户端](runbench/api_direct/qwen.py) 根据当前实验量规补齐动作、节点和阶段。教师反馈窗口仅用于独立评分，预测中保留空列。[飞书实时反馈设置](https://my.feishu.cn/wiki/A2YBwJzvri2PTfkaHvxcIEpIntg#doxcnucEVhJMCImcrMAH6HeIBfg)

- `annotations.jsonl` 每个有效判断一行，保留所有更新。同轮多项共享 `decision_id`，仅反馈目标记为建议反馈。语音失败不会丢弃已确认的判断。
- `online_result.csv` 在正常回放完成后由历史记录直接汇总。按量规原顺序每项一行，测电阻共 62 行。前 14 列与 GT 一致，后五列与 V3 明细相同，依次为 `observed_until_s`、`feedback_time`、`feedback_delivered`、`decision_id` 和 `run_id`。未上报项的判断和反馈留空。已发生的错误保留 1，依次优先选首次成功呈现、首次建议反馈、首次检出错误的记录。没有 1 时取最近一次 0，仅有 2 时取最近一次 2。
- `result.jsonl` 每轮一行。`judge_result` 在此处表示执行状态 `guide`、`silent` 或 `failed`。完整文字及语音收齐并显示文字后，`feedback_delivered` 才记为 1。实际反馈原文和时间以此处为准。
- `log.jsonl` 中 `decision_start` 的 `scheduled_s` 和 `merged_ticks` 分别为原定时刻与合并的额外定时点数。实际输入截止点见 `observed_until_s`。片尾未发出的定时点记在 `timer_skipped`。`model_decision` 记录判断数组、反馈目标、校验结果和 `judge_latency_ms`。整轮耗时见 `decision_end` 中的 `duration_ms`。

#### V3 独立评分

在独立评分环境中提供单条视频的私有 14 列 GT CSV 和完整运行目录。评分不调用模型。此项与按节点判断的 Harbor 基线独立。

```bash
python3 -m runbench.score_online --run-dir test_runs/test_qwen_v3_2s_run01 --gt-csv /path/to/private/phy_01_001.csv
```

- Judge 按视频与错误编号对齐逐项汇总。混淆矩阵的行是 GT 的 0、1、2，列是预测的 0、1、2、未上报。已判准确率只看已上报项，另报覆盖率、全项匹配率、错误精确率和召回率。各类召回率和 Macro-F1 将未上报计为真实类别的漏判。GT 与预测均没有的类别不参与宏平均。
- Feedback 使用逐轮实际呈现记录，GT 中 `feedback_0_1=1` 的项目为目标。视频、节点和错误编号相同，且 `feedback_early ≤ observed_until_s ≤ feedback_time ≤ feedback_latest` 才命中。每目标至多一次，多余提醒包含重复与窗外提醒。报告精确率、召回率、F1 及每分钟多余提醒数。分母为零时输出 `null`。指导内容的正确性另行评审。

#### 其他触发方式及共用记录

`activity` 将相邻帧缩为 64×36 灰度图，亮度差至少 24 的像素占比达到 6% 时触发变化，回落至 2% 以内触发稳定。PCM16 音频包的均方根幅度超过 600 后，连续安静 0.4 秒触发声音停顿。变化不是错误证据；在上一轮未结束时，新的候选信号合并到下一轮。两种非定时模式都不会因片尾强制模型开口。

`log.jsonl` 的 `session_start` 记录 `trigger_mode`，`decision_start` 的 `trigger` 记录 `server_turn`、`visual_change`、`visual_settled`、`audio_pause`、`timer` 或 `replay_end`。客户端主动提交时，`observed_until_s` 取提交截止点；服务端开轮时取收到开轮事件前最后发送的媒体时间戳，是客户端可观测的上界。`session_end` 表示回放结束；允许服务端开轮的会话再等最多 2 秒接收迟到的开轮事件，已开始的响应继续收完。`stream_complete` 标明客户端已处理完回放与响应，零次开轮不会生成虚假的沉默标注。

Qwen 原生模式收到 `response_idle_timeout` 且没有未完成的判断时，客户端保留当前回放连接，重新建立模型会话，不提交额外的判断请求。`session_idle_timeout` 和 `session_reconnected` 记录断点；视频时间连续，但模型上下文会重置。已取消的工具调用不回传。模型建议反馈后，若语音回复被打断，标注仍保留；实际反馈只统计 `feedback_display`。

在完整量规模式下，两个模型通过 `report_decision` 上报当前量规项。`annotations.jsonl` 中的 `judge_result` 为整数：0 正确、1 错误、2 证据不足。`feedback_0_1` 单独表示是否建议反馈：检出错误但不再需要提醒时写 `1, 0`，`feedback_content` 留空。`video_id` 来自回放，节点起止时间为视频秒数，无法确定时写 `null`。尚无对应量规项的轮次不写入标注。相同编号有新证据时可再次上报，此文件不做整片汇总。

完整量规模式的反馈窗口按视频秒数记录。`feedback_early` 为最早可以合理提醒的时刻，`feedback_evid` 为首次证据充分的时刻，`feedback_latest` 为最晚仍有纠正价值的时刻。模型只根据已收到的音视频上报，已知时刻按此顺序非递减，不得超过本轮输入截止点。未能确定的时刻保存为 `null`。这些字段不是实际反馈呈现时间，也不从人工 GT 回填。

`result.jsonl` 保留评分器需要的执行状态：实际展示指导为 `guide`，未请求指导为 `silent`，调用、校验或反馈失败为 `failed`。现场展示的文字与音频来自同一次反馈回复。[共用字段定义](runbench/methods/output.py) · [飞书字段说明](https://my.feishu.cn/wiki/LgenwoXGNioiepks6J0cEVGanie)

| 输出目录中的文件 | 内容 |
| --- | --- |
| `annotations.jsonl` | 每条有效量规标注一行，V3 另附上述五列。基础字段为 `video_id, errotype_id, action_id, node_id, node_starttime, node_endtime, phase_id, judge_result, judge_reason, feedback_0_1, feedback_early, feedback_evid, feedback_latest, feedback_content`。 |
| `result.jsonl` | 原始实时判断，每次一行。保存运行编号、判断编号、输入截止点，以及指导、沉默或失败。 |
| `log.jsonl` | 每个运行事件一行，共 9 列。用 `decision_id` 串联同一次判断，已确认的错误编号写入 `errotype_id`，服务端回复编号写入 `response_id`。[test_qwen_log](https://my.feishu.cn/wiki/DiMLw5gBfieS79khnTTcrvZBnvc?sheet=H6Dcgq) |
| `audio/<decision_id>.wav` | 模型原生返回的 24 kHz 单声道 PCM16 音频，客户端加上 WAV 文件头。`feedback_rawaudio` 保存相对路径。 |

命令行在收齐文字与音频后展示文字、保存 WAV。`feedback_time` 记录终端显示文字的时刻。只有播放器实测到播放起止时才填写 `feedback_start_end_time`。

### 可选的原生对照与片后逐项复核（独立于 V3）

用一个新的 `test_` 运行编号同时命名服务器目录、原始事件和两张测试表里的记录。在上文的视频回放就绪后执行以下命令，`EBENCH_PHY01_VIDEO` 指向回放使用的同一源视频。此例使用纯 API 自主开轮；少对白视频可另开一次 `activity` 对照。

```bash
RUN_ID="test_qwen_phy_01_001_$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="test_runs/$RUN_ID"
mkdir -p test_runs
mkdir "$RUN_DIR"
cp input/rubrics/physics/phy_01_rubric.csv "$RUN_DIR/test_rubric.csv"
python3 -m runbench.api_direct --model qwen --experiment 测电阻 \
  --rubric "$RUN_DIR/test_rubric.csv" --run-id "$RUN_ID" --trigger-mode native --output-dir "$RUN_DIR"
python3 -m runbench.proactive_review --video "$EBENCH_PHY01_VIDEO" --video-id phy_01_001 \
  --rubric "$RUN_DIR/test_rubric.csv" --run-id "$RUN_ID" --output-dir "$RUN_DIR"
python3 -m runbench.export_errotype_result --rubric "$RUN_DIR/test_rubric.csv" \
  --review "$RUN_DIR/test_review.jsonl" --decisions "$RUN_DIR/result.jsonl" \
  --output "$RUN_DIR/test_errotype_result.csv"
```

实时阶段只接收实验画面与同步原声。复核阶段用独立会话逐段观察全片（每段最多 24 秒），再根据观察按量规编号给出结论、依据、评语和可定位的证据区间。证据区间的精度为观察片段。无法定位时该字段留空。

结果 CSV 共 15 列，同一视频每个错误编号一行。H 表示该类错误是否实际收到提醒，J 保存现场提示原话。N 保存逐项复核评语，包括 H 为 0 的条目。O 保存支持复核结论的原片区间。`run_id + video_id + errotype_id` 关联结果和日志。上述命令的产物写入指定的服务器目录。[test_qwen_errotype_result](https://my.feishu.cn/wiki/DiMLw5gBfieS79khnTTcrvZBnvc?sheet=7fhzMP) · [字段说明](https://my.feishu.cn/wiki/LgenwoXGNioiepks6J0cEVGanie)

### 用 Harbor 运行 PHY_01 节点判断基线

[整组配置](runbench/harbor_baseline/phy_01.json) 固定 Harbor 0.28 的 Qwen 适配器，每个任务运行一次，默认并发为 1。一个视频的准备和评分使用独立的 Compose 配置。各任务共享项目内的 Dockerfile、回放程序和评分代码，请在仓库根目录运行。主机需要 Python 3.12+、uv、FFmpeg、Docker 和 Compose，执行账号须能访问 Docker 服务。

```bash
uv venv --python 3.13 .venv-harbor
uv pip install --python .venv-harbor/bin/python -r runbench/harbor_baseline/requirements.txt
source .venv-harbor/bin/activate
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
```

**准备和复核数据。** 已配置过的机器可直接用 `--check`。首次准备可提供已验收的直连批次，或者在新机器使用 `--video-dir` 和 `--gt-dir` 代替 `--source`，两目录中的文件按 `<video_id>.mp4` 和 `<video_id>.csv` 命名。生成器逐视频核对片长、音视频轨道、公开量规、时间表和 GT。私有数据只在 Git 忽略的 `.harbor-data/` 下建立本机映射，原文件需继续保留。

```bash
BATCH=test_runs/test_qwen_scheduled_phy01_20261215T0256Z
python -m runbench.harbor_baseline.dataset --source "$BATCH"
python -m runbench.harbor_baseline.dataset --source "$BATCH" --check
python -m unittest discover -s tests
```

**离线复算历史批次。** 下列命令按 `selected_sessions.json` 读取最终验收的会话，复算 34 条、309 轮、2,108 项。汇总文件的 `origin` 为 `direct_api_regrade`，既不请求模型，也不写入正式 job 目录。输出目录必须是新目录。

```bash
python -m runbench.harbor_baseline.report --source "$BATCH" \
  --dest "result/physics/phy_01/regraded-${BATCH##*/}"
```

**新运行。** 先在主机环境变量或本地 `.env` 配置 `DASHSCOPE_API_KEY`。预检不请求模型。去掉 `--dry-run` 后会调用付费 API。

```bash
harbor run --config runbench/harbor_baseline/phy_01.json --dry-run
JOB="phy_01_qwen_$(date -u +%Y%m%dT%H%M%SZ)"
harbor run --config runbench/harbor_baseline/phy_01.json --job-name "$JOB"
python -m runbench.harbor_baseline.report --jobs "runs/$JOB" --dest "result/physics/phy_01/harbor-$JOB"
```

**单条重跑。** 以下示例仅评测 007。若第一次 job 的 007 缺失或失败，可把两次 job 一起传给 `--jobs`。若有多个成功的同名视频，汇总会拒绝重复计数。

```bash
harbor run -p tasks/phy_01/phy_01_007 -a runbench.harbor_baseline.agent:QwenScheduled \
  --job-name "${JOB}_007" -o runs -n 1
python -m runbench.harbor_baseline.report --jobs "runs/$JOB" "runs/${JOB}_007" \
  --dest "result/physics/phy_01/harbor-${JOB}_complete"
```

[Qwen 适配器](runbench/harbor_baseline/agent.py) 复用 `runbench.api_direct --input-time`。回放容器只读单条视频，画面宽度上限 1280。主容器只挂载公开量规和四列时间表，按视频时钟分批询问，禁止后续画面进入当前判断。独立 [verifier](runbench/harbor_baseline/verify.py) 只读本视频 GT，复核计划、原始工具回复、音视频用量和每轮截止时间。未完成或缺少有效音视频证据的会话不产生奖励。已执行补问仍失败的项目保留在全项分母中。

每个 trial 的 `artifacts/app/output/` 保存预测和日志，`verifier/` 保存 `metrics.json` 和 `reward.json`。单条的 `reward` 是全项准确率。整组的 [Harbor 指标](runbench/harbor_baseline/metric.py) 先汇总混淆矩阵与反馈计数，再算 Macro-F1、κ、错误识别和反馈意愿。部分 trial 失败时请同时检查指标中的 `scored_videos` 和 Harbor 的 `n_errored_trials`。正式汇总要求 34 条齐全，另列 2,028 个节点判断与 80 个 END 补问。历史批次中 007、022、026 的技术重跑使用 30 秒分段，其余保留原日志配置。反馈意愿只衡量是否建议干预，此处不播放语音。
