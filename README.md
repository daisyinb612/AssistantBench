# AssistantBench 实验评测项目

AssistantBench 评测实时模型能否从第一视角实验画面和同步原声中确认具体错误，并及时给出指导。实验按物理、化学两个学科管理，同一实验可以有多份素材和多条 task。当前有一个已发布的测电阻 task，以及 Qwen 和 Seed 两条可直接运行的 API 线路。

## 实验清单

代号采用学科前缀和两位序号。物理用 `phy`，化学用 `chem`。序号在学科内独立分配，实验改名时保留代号。

| 实验代号 | 实验名称或方向 | 视角 | 已知可用数量 | 状态 |
| --- | --- | --- | ---: | --- |
| phy_01 | 测电阻 | 第一视角 | 35 | 名称已知 |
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
│   ├── rubrics/    # 按学科存放各实验的评分标准
│   └── raw_videos/ # 按学科和实验存放原始视频
├── groundtruth/    # 按学科存放，每个实验一份空 CSV，不含标注
├── runbench/
│   ├── api_direct/ # Qwen、Seed 实时 API 客户端和共用命令行入口
│   ├── methods/    # 方法适配器及共用输出字段 output.py
│   └── model_list_nokey.json
├── third_party/    # GuideMe 和 ProAssist 外部实现的预留目录
├── result/         # 评测结果，按学科和实验代号归档
├── tasks/          # Harbor 评测任务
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

## 单视频 task

每个 task 使用一个 `tasks/<task_id>/` 目录。当前已发布 1 个，测电阻任务 `phy_01_001` 使用录制时间为 `20260421123527` 的视频（335.104 秒）。Qwen、Seed 和其他方法共用同一 task。[TaskMap](https://my.feishu.cn/wiki/XNDBwJEjuiDMD7ka439csaPBnug?sheet=78d6e8) · [task.toml](tasks/phy_01_001/task.toml)

文本输入为实验名称和含 errotype 编号的量规。回放通过同一条 WebSocket 发送 2 fps JPEG 画面和同步原声。音频为 16 kHz、单声道、小端 PCM16，每 100 ms 一包，完整包为 3,200 字节。方法容器内的回放地址是 `ws://replay:8765`。[任务指令](tasks/phy_01_001/instruction.md)

四项实验各有独立的量规 CSV，`errotype_1` 等编号在各自实验内解释。测电阻有 62 项，电流与电压关系有 64 项，粗盐溶解有 41 项，二氧化碳制取有 50 项。不同测次、开瓶对象以及收尾断电与开始拆线的检查点使用各自的编号。测电阻任务将 `input/rubrics/physics/phy_01_rubric.csv` 只读挂载到方法容器的 `/app/input/rubric.csv`。[飞书量规](https://my.feishu.cn/wiki/TEgOwhro6isqBJkD74CcUwZonjb)

### 本地直接调用 Qwen 或 Seed

两条线路共用入口 `python3 -m runbench.api_direct`，各自使用服务商的实时 API。`runbench/methods/` 中 ProAssist、GuideMe 和自研方法的适配器目前为占位文件。

| `--model` | 服务端模型 | Python 文件 | 密钥环境变量 |
| --- | --- | --- | --- |
| `qwen` | `qwen3.8-omni-flash-realtime` | [qwen.py](runbench/api_direct/qwen.py) | `DASHSCOPE_API_KEY` |
| `seed` | Doubao-Seed-Realtime-1.0，版本 `1.3.0.0` | [seed.py](runbench/api_direct/seed.py) | `VOLCENGINE_SEED_API_KEY` |

使用 Python 3.11+、FFmpeg 和 ffprobe。从仓库根目录安装依赖、配置所选模型的密钥后，在第一个终端启动测电阻任务回放。服务就绪后每个新连接都会从片头重新开始。

```bash
python3 -m pip install -r runbench/requirements.txt
export EBENCH_PHY01_VIDEO="$(realpath input/raw_videos/physics/phy_01_raw_videolist/20260421123527_*.mp4)"
python3 tasks/phy_01_001/environment/replay/replay.py "$EBENCH_PHY01_VIDEO" --max-width 1280
```

该录像的原图为 3840×2160。示例将其缩为 1280×720，以满足 Qwen 对单帧 Base64 大小的限制。回放仍按 2 fps 发送画面，并保留同步原声。第二个终端中选用对应命令。每次重跑时指定新输出目录。

```bash
python3 -m runbench.api_direct --model qwen --experiment 测电阻 \
  --rubric input/rubrics/physics/phy_01_rubric.csv \
  --output-dir result/physics/phy_01/qwen_direct/run01

python3 -m runbench.api_direct --model seed --experiment 测电阻 \
  --rubric input/rubrics/physics/phy_01_rubric.csv \
  --output-dir result/physics/phy_01/seed_direct/run01
```

客户端默认连接 `ws://127.0.0.1:8765`，可用 `--replay-url` 指定已有回放服务。空闲时默认每积累 2 秒新输入触发一次判断，可用 `--decision-interval-s` 调整。模型生成时继续转发音视频，片尾提交剩余输入。Seed 还支持服务端自动开启或打断一轮，日志中的 `trigger` 标明触发来源。客户端主动提交时，`observed_until_s` 取提交截止点；Seed 自动开轮时取收到开轮事件前已发送的最后一个媒体时间戳，这是客户端可观测的上界。

两个模型都通过工具调用上报自己的判断和错误编号。只有模型选择指导且编号存在于量规中，客户端才展示这一轮面向学生的反馈。文字与音频来自同一次反馈回复。模型明确选择沉默时记为 `silent`；跳过结构化判断、指导编号无效或缺少配对的音频与文字时记为 `failed`，原因写入日志。[共用字段定义](runbench/methods/output.py) · [飞书字段说明](https://my.feishu.cn/wiki/LgenwoXGNioiepks6J0cEVGanie)

| 输出目录中的文件 | 内容 |
| --- | --- |
| `result.jsonl` | 原始实时判断，每次一行。保存运行编号、判断编号、输入截止点，以及指导、沉默或失败。 |
| `log.jsonl` | 每个运行事件一行，共 9 列。用 `decision_id` 串联同一次判断，已确认的错误编号写入 `errotype_id`，服务端回复编号写入 `response_id`。[test_qwen_log](https://my.feishu.cn/wiki/DiMLw5gBfieS79khnTTcrvZBnvc?sheet=H6Dcgq) |
| `audio/<decision_id>.wav` | 模型原生返回的 24 kHz 单声道 PCM16 音频，客户端加上 WAV 文件头。`feedback_rawaudio` 保存相对路径。 |

命令行在收齐文字与音频后展示文字、保存 WAV。`feedback_time` 记录终端显示文字的时刻。只有播放器实测到播放起止时才填写 `feedback_start_end_time`。

### 运行单视频 proactive 测试并导出逐项复核

用一个新的 `test_` 运行编号同时命名服务器目录、原始事件和两张测试表里的记录。在上文的视频回放就绪后执行以下命令，`EBENCH_PHY01_VIDEO` 指向回放使用的同一源视频。此例按本次测试设置，每积累 8 秒输入触发一次判断。

```bash
RUN_ID="test_qwen_phy_01_001_$(date -u +%Y%m%dT%H%M%SZ)"
RUN_DIR="test_runs/$RUN_ID"
mkdir -p test_runs
mkdir "$RUN_DIR"
cp input/rubrics/physics/phy_01_rubric.csv "$RUN_DIR/test_rubric.csv"
python3 -m runbench.api_direct --model qwen --experiment 测电阻 \
  --rubric "$RUN_DIR/test_rubric.csv" --run-id "$RUN_ID" --decision-interval-s 8 --output-dir "$RUN_DIR"
python3 -m runbench.proactive_review --video "$EBENCH_PHY01_VIDEO" --video-id phy_01_001 \
  --rubric "$RUN_DIR/test_rubric.csv" --run-id "$RUN_ID" --output-dir "$RUN_DIR"
python3 -m runbench.export_errotype_result --rubric "$RUN_DIR/test_rubric.csv" \
  --review "$RUN_DIR/test_review.jsonl" --decisions "$RUN_DIR/result.jsonl" \
  --output "$RUN_DIR/test_errotype_result.csv"
```

实时阶段只接收实验画面与同步原声。复核阶段用独立会话逐段观察全片（每段最多 24 秒），再根据观察按量规编号给出结论、依据、评语和可定位的证据区间。证据区间的精度为观察片段。无法定位时该字段留空。

结果 CSV 共 15 列，同一视频每个错误编号一行。H 表示该类错误是否实际收到提醒，J 保存现场提示原话。N 保存逐项复核评语，包括 H 为 0 的条目。O 保存支持复核结论的原片区间。`run_id + video_id + errotype_id` 关联结果和日志。上述命令的产物写入指定的服务器目录。[test_qwen_errotype_result](https://my.feishu.cn/wiki/DiMLw5gBfieS79khnTTcrvZBnvc?sheet=7fhzMP) · [字段说明](https://my.feishu.cn/wiki/LgenwoXGNioiepks6J0cEVGanie)

### 使用 Harbor 评分

使用 Harbor 0.28、Docker Compose 以及已接入 Harbor 的方法适配器。在项目根目录设置视频与教师标注文件的绝对路径：

```bash
export EBENCH_PHY01_VIDEO="$(realpath input/raw_videos/physics/phy_01_raw_videolist/20260421123527_*.mp4)"
export EBENCH_PHY01_REFERENCE="/path/to/private/events.csv"
harbor run -p tasks/phy_01_001 -a '<适配器模块:类名>' -o runs/
```

私有 CSV 的字段为 `video_id,node_id,errotype_id,start_s,end_s`。每行一个教师确认的事件，时间窗以片头为零点，含两端。同一错误发生两次时分别标注。确认全片无错误时写一行 `phy_01_001,,,,`。缺少该视频标注时，评分器报告错误并停止。视频仅挂载给回放服务，标注仅以只读方式挂载给独立 verifier。

Harbor reward 为事件 F1。只有节点及错误编号正确、判断依据的输入截止点与反馈开始时间都在教师窗口内的指导才可匹配，每个事件最多命中一次。额外提醒计入误报。`metrics.json` 另存事件召回率、每分钟多余提醒和首次匹配反馈的平均延迟。指导语的科学正确性与教学质量留给内容评审。[Harbor 任务格式](https://docs.harborframework.com/tasks/overview)
