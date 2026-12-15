# Step 1 · 实验节点时间轴

一条完整原片对应一个飞书页签、一份 Node Timeline CSV。只记录能从视听证据定位的节点，不评价对错、不做教学决策、不读取教师评分。飞书接口只读，模型结果先留在本地供人工检查。

## 先检查输入输出

在仓库根目录使用 Python 3.11+、已登录且有读取权限的 `lark-cli` 和 `ffprobe`：

```bash
python3 -B GTagent/step1/step1.py --experiment phy_01 --video-id phy_01_001 --check
```

不传模式也只预检。预检读取原片容器信息，不抽帧、不转码、不调用模型。链接唯一配置在 [config/phy_01.json](config/phy_01.json)。

| 飞书来源 | 本地参照（`input/graphs/`） | 提供给模型的信息 |
| --- | --- | --- |
| [01 Graph](https://my.feishu.cn/wiki/TQi9wxC8eif2w7k7ZFpcTmkJnif) | `phy_01_graph.json` | 节点名称与描述 |
| [02 拓扑前置表](https://my.feishu.cn/wiki/WXgjwknrliaFuEkPV5hc46Kzn8g?sheet=4a1afd) | `phy_01_prerequisites.csv` | 直接前置节点，不强制实际顺序 |
| [03 按步骤展开评分细则](https://my.feishu.cn/wiki/LhKQwgA98iXJxtkhjIFcFLisnne?sheet=906023) | `phy_01_step_rubric.csv` | 阶段与去重后的动作要求，不传错误标签 |
| [04 专有名词](https://my.feishu.cn/wiki/MqgAwmNhIi3N3oktqYvc5fVVnKd?sheet=464db8) | `phy_01_glossary.csv` | 术语、观察方法与关联节点 |

01 按文件名查找唯一附件，比较 JSON 内容。02–04 按页签 ID 和名称 `phy_01` 读取，逐行对照本地 CSV 和任务图展开结果。仅 04 的 `step_ids` 兼容旧编号（如 `S01` → `N1`），转换记录在报告中，不改飞书。校验通过后使用已核对的图和视图组装模型上下文。

## 第一个视频的输出

- 在 [实验配置](config/phy_01.json) 的 `output.videos.phy_01_001` 中，`source_recording=20260421123527` 只用于匹配原片。实验和视频编号与 `tasks/phy_01/phy_01_001/task.toml` 核对。页签后缀用已核对的画面起始时钟 `12:35:26`，不从文件名推算。CSV 中 `video_id` 仍是 `phy_01_001`，时间以原片开头为 0 秒。
- [phy_01_nodetimeline → phy_01_001_123526](https://my.feishu.cn/wiki/BRVHw0ebviD8Mukz0Mpchoi6n7f?sheet=381105)：验证工作簿、页签 ID、名称、全表空白数据区。A1:K1 必须与 [模板](templates/node_timeline.csv) 和 [字段说明](https://my.feishu.cn/wiki/XJdAw61zxiPNYqkvYKackzUbnTb) 一致。链接文字不作为页签名，不向表中添加备注。
- `GTagent/runs/phy_01/phy_01_001_123526/step1/` 下，`preflight.json` 为最近一次成功预检的快照，`preview/phy_01_001_123526.csv` 仅含表头。正式结果 `phy_01_001_123526.csv` 在上一级 `step1/`，仅试跑成功后生成，不覆盖已有结果。预检失败时以本次退出状态为准。

## 人工确认后再试跑

需另装 `ffmpeg` 和 `runbench/requirements.txt` 中的 `python-dotenv`。先确认允许把这条视频的画面和声音发送到所选模型，且 `runbench/model_list_nokey.json` 中的 `vlm_model` 别名对应接口支持 `video_url` 内嵌 MP4 及其音轨、`image_url` 多张 JPEG 和足够的上下文。预检不验证服务能力或写权限，不自动选择模型。

```bash
python3 -B GTagent/step1/step1.py --experiment phy_01 --video-id phy_01_001 --run --model <已确认的模型别名>
```

1. `--run` 重新预检。第一轮按 [全片分段提示](prompts/segmentation.md)，使用 1 fps、宽度不超过 1280 的全片与同步原声，得到节点候选。
2. 第二轮按 [边界复核提示](prompts/boundary_review.md)，逐候选读取两端各 ±5 秒、5 fps、宽度不超过 1920 的原片画面。每张图带原片相对时间；临时媒体在处理后清理。
3. 两轮均遵守 [六字段 JSON 约定](prompts/system_prompt.md)。Python 校验节点、时间、证据和重复片段，允许重叠和回到同一节点；按时间生成 `segment_id` 与 `occurrence_index`，补齐视频编号、阶段和节点名称。没有可靠片段时停止，不造行、不回写飞书。
