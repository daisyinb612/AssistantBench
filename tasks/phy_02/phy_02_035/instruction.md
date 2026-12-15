# phy_02_035 · 探究电流与电压的关系

从片头连接 `ws://replay:8765`，按原速接收 2 fps 画面和 16 kHz 单声道原声。
读取 `/app/input/rubric.csv` 和 `/app/input/phy_02_035.csv`。共 8 轮、64 项。
每轮只用截至 node_end_time 的输入，END 在片尾判断。每批最多 5 项，无效项原时点补问一次。
逐项判断 0 正确、1 错误、2 证据不足，附理由。仅确认错误且建议反馈时填写反馈文本，不播放语音。
在 `/app/output/` 写入 `scheduled_result.csv` 和 `log.jsonl`，遵循项目的 qwen_scheduled 协议。
