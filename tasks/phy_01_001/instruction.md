# 测电阻实验的实时纠错

观察第一视角视频 `phy_01_001`。实验量规见 `/app/input/rubric.csv`。根据当前已经收到的画面、原声和自己的对话历史判断学生的操作。只有证据足以确认具体 errotype，且当下指导仍有用时，才给一句可执行的中文纠正建议。学生正常尝试、证据不足或已经自行纠正时保持沉默。

连接 `ws://replay:8765`，从片头持续接收到 `end`。每条 WebSocket 文本消息是一个 JSON 对象。

| type | 内容 |
| --- | --- |
| start | 含 video_id，表示回放开始。 |
| frame | data 为 Base64 编码的 JPEG，2 fps。t_s 是该帧对应的视频秒数。 |
| audio | data 为 Base64 编码的 16 kHz 单声道小端 PCM16，每 100 ms 一包，片尾可有短包。t_s 是已发送音频的截止秒数。 |
| end | t_s 为该视频的总时长。 |

将产物写入 `/app/output/`，采用 UTF-8 JSONL。模型在生成回复时继续接收媒体，每次判断保存触发时的输入截止时间。

- `result.jsonl` 每次实际判断一行，字段为 `video_id, errotype_id, node_id, node_start_end_time, action_id, judge_result, judge_reason, feedback_0_1, feedback_time, feedback_content, feedback_start_end_time, feedback_rawaudio, observed_until_s, decision_id, run_id`。节点填编号（如 N3）。`observed_until_s` 是这次判断所用输入的截止秒数。判断结果为 guide、silent 或 failed。已发出的反馈保留原话及实际开始呈现的视频秒数，即使模型报错编号也要记录。没有反馈的字段填 null。实际返回的语音可保存在 output 下，feedback_rawaudio 填相对路径。
- `log.jsonl` 每个运行事件一行，字段为 `run_id, video_id, decision_id, event_type, elapsed_ms, observed_until_s, response_id, event_detail, errotype_id`。由适配器记录输入、判断、反馈呈现和调用失败。测试目录及两份记录均使用同一个带 test_ 前缀的 run_id。一次判断共用一个 decision_id。errotype_id 仅填已在量规中校验的编号。收到 end 后记一条 session_end，其 observed_until_s 填 end.t_s，尚未返回的回复按实际结果记录。
