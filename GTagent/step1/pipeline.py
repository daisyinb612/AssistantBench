import base64
import json
from pathlib import Path
from urllib.request import Request, urlopen

from .validator import validate_segments
from .video_utils import boundary_frames, overview


PROMPTS = Path(__file__).parent / "prompts"


def media_part(kind, mime, data):
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": kind, kind: {"url": f"data:{mime};base64,{encoded}"}}


def ask(config, task, inputs, media):
    instructions = (PROMPTS / "system_prompt.md").read_text(encoding="utf-8")
    prompt = (PROMPTS / f"{task}.md").read_text(encoding="utf-8")
    text = prompt + "\n" + json.dumps(inputs, ensure_ascii=False)
    messages = [
        {"role": "system", "content": instructions},
        {"role": "user", "content": [{"type": "text", "text": text}, *media]},
    ]
    payload = {"model": config["model_name"], "messages": messages}
    if "response_format" in config:
        payload["response_format"] = config["response_format"]
    header = config.get("api_key_header", "Authorization")
    key = config["api_key"]
    request = Request(
        config["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 header: f"Bearer {key}" if header.lower() == "authorization" else key},
    )
    with urlopen(request, timeout=600) as response:
        choice = json.load(response)["choices"][0]
    if choice.get("finish_reason") not in (None, "stop"):
        raise ValueError(f"{task} 返回不完整，停止导出")
    result = json.loads(choice["message"]["content"])
    return validate_segments(result, inputs["knowledge"]["nodes"], inputs["duration_s"])


def analyze(model, video, duration, context):
    from runbench.model_config import load_model

    config = load_model("vlm_model", model)
    inputs = {"knowledge": context, "duration_s": duration}
    coarse = ask(config, "segmentation", inputs, [media_part("video_url", "video/mp4", overview(video))])
    reviewed = []
    for index, candidate in enumerate(coarse):
        media = []
        for timestamp, frame in boundary_frames(video, candidate, duration):
            media.append({"type": "text", "text": f"原片 {timestamp:.3f} 秒"})
            media.append(media_part("image_url", "image/jpeg", frame))
        review = {**inputs, "candidate": candidate, "previous": coarse[index - 1:index] if index else [],
                  "next": coarse[index + 1:index + 2]}
        for segment in ask(config, "boundary_review", review, media):
            if segment["start_s"] < candidate["start_s"] - 5 or segment["end_s"] > candidate["end_s"] + 5:
                raise ValueError("复核片段超出候选及其边界窗口，请人工核查")
            reviewed.append(segment)
    return {"segments": reviewed}
