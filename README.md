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
