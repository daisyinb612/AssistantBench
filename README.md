# AssistantBench 实验评测项目

按物理、化学两个学科管理实验。实验代号标识实验类型，同一实验可以有多份第一视角素材，也可以产生多条 Harbor Task。可用素材数量与 Task 数量分别统计。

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

点击表名可查看飞书当前版本。四个实验按标签页分开存放。[02 拓扑前置表](https://my.feishu.cn/wiki/WXgjwknrliaFuEkPV5hc46Kzn8g) · [03 分步评分细则](https://my.feishu.cn/wiki/LhKQwgA98iXJxtkhjIFcFLisnne) · [04 专有名词表](https://my.feishu.cn/wiki/MqgAwmNhIi3N3oktqYvc5fVVnKd)

同一实验内，03 的 `step_id` 对应 02 的步骤。全程要求用 `record_type` 标识，`step_id` 留空。

### 运行模型评测

在评测机上登录有读表权限的 `lark-cli` 账号，并按下文配置所选模型。在项目根目录启动评测，将示例路径换成本次素材路径。

```sh
python3 -m runbench.evaluate --experiment phy_01 --model gpt-6.2-sol-openai --evidence /path/to/observations.txt
```

每次调用都会读取该实验在 02、03、04 中的当前标签页，并将表格内容和素材一起交给模型。任一张表读取失败会在调用模型前报错。素材可以是 UTF-8 观察文本，也可以是保存为 `.json` 的 Chat Completions 多模态内容数组，例如按时间排列的文字和 `image_url` 帧。评测结果输出到标准输出。

### 单独导出 CSV

需要本地副本时，以下命令将四个实验的评分 CSV 刷新到 `input/graphs/`。

```sh
python3 runbench/export_graph_views.py --view step_rubric
```

省略 `--view` 会刷新 02、03、04。离线复现 JSON 存档时，`--from-json` 会用本地存档重新生成 CSV。

## 目录结构

```text
AssistantBench/
├── input/          # 评测输入
│   ├── rubrics/    # 按学科存放各实验的评分标准
│   └── raw_videos/ # 按学科和实验存放原始视频
├── groundtruth/    # 按学科存放，每个实验一份空 CSV，不含标注
├── runbench/       # 评测配置，含模型清单文件
├── result/         # 评测结果，按学科和实验代号归档
├── tasks/          # Harbor 评测任务
└── runs/           # 运行轨迹和得分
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

`tasks/phy_01_001/` 对应测电阻素材中录制时间为 `20260421123527` 的视频（335.104 秒）。各方法共用此 task。Docker Compose 中的回放服务以 2 fps 送 JPEG，按同一时间轴每 100 ms 送一包 16 kHz 单声道 PCM16。方法适配器连接环境内的 `ws://replay:8765`，写出与飞书字段一致的 `/app/output/result.jsonl` 和 `log.jsonl`。输入协议见 [任务指令](tasks/phy_01_001/instruction.md)。

仓库已包含测电阻量规 `input/rubrics/physics/phy_01_rubric.csv`。运行时，Docker Compose 将它以只读方式挂载到方法容器的 `/app/input/rubric.csv`。

使用 Harbor 0.28、Docker Compose 以及已接入 Harbor 的方法适配器。在项目根目录设置视频与教师标注文件的绝对路径：

```bash
export EBENCH_PHY01_VIDEO="$(realpath input/raw_videos/physics/phy_01_raw_videolist/20260421123527_*.mp4)"
export EBENCH_PHY01_REFERENCE="/path/to/private/events.csv"
harbor run -p tasks/phy_01_001 -a '<适配器模块:类名>' -o runs/
```

私有 CSV 的字段为 `video_id,node_id,errotype_id,start_s,end_s`。每行一个教师确认的事件，时间窗以片头为零点，含两端。同一错误发生两次时分别标注。确认全片无错误时写一行 `phy_01_001,,,,`。缺少该视频标注时，评分器报告错误并停止。视频仅挂载给回放服务，标注仅以只读方式挂载给独立 verifier。

Harbor reward 为事件 F1。只有节点及错误编号正确、判断依据的输入截止点与反馈开始时间都在教师窗口内的指导才可匹配，每个事件最多命中一次。额外提醒计入误报。`metrics.json` 另存事件召回率、每分钟多余提醒和首次匹配反馈的平均延迟。指导语的科学正确性与教学质量留给内容评审。[Harbor 任务格式](https://docs.harborframework.com/tasks/overview)
