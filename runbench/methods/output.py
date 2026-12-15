"""各方法写入 result.jsonl 和 log.jsonl 的共用字段，对应飞书结果表和日志表。"""

from typing import Literal, NotRequired, TypedDict


class DecisionRecord(TypedDict):
    video_id: str
    errotype_id: str | None
    node_id: str | None
    node_start_end_time: tuple[float, float | None] | None
    action_id: str | None
    judge_result: Literal["guide", "silent", "failed"]
    judge_reason: str | None
    feedback_0_1: Literal[0, 1] | None
    feedback_delivered: NotRequired[Literal[0, 1]]
    feedback_time: float | None
    feedback_content: str | None
    feedback_start_end_time: tuple[float, float | None] | None
    feedback_rawaudio: str | None
    # 本次判断可用输入的截止时间，单位为距片头的秒数。
    observed_until_s: float
    decision_id: str
    run_id: NotRequired[str]


class LogRecord(TypedDict):
    run_id: str
    video_id: str
    decision_id: str | None
    event_type: str
    elapsed_ms: int
    observed_until_s: float | None
    response_id: str | None
    event_detail: dict | None
    errotype_id: str | None
