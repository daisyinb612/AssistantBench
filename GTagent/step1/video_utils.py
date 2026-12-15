import json
import math
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path


def resolve_video(root, config, video_id):
    task = root / "tasks" / config["experiment_id"] / video_id / "task.toml"
    metadata = tomllib.loads(task.read_text(encoding="utf-8"))["metadata"]
    recording = config["output"]["videos"][video_id]["source_recording"]
    if (metadata["experiment_id"] != config["experiment_id"] or metadata["video_id"] != video_id
            or not re.fullmatch(r"[0-9]{14}", recording)):
        raise ValueError("视频任务元数据不匹配")
    matches = list((root / config["media_dir"]).glob(f"{recording}_*.mp4"))
    if len(matches) != 1:
        raise ValueError(f"{video_id} 匹配到 {len(matches)} 个原片，预期 1 个")
    video = matches[0]
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=start_time,duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", str(video),
    ], capture_output=True, timeout=30)
    if probe.returncode:
        raise ValueError(f"无法读取 {video_id} 的媒体元数据")
    info = json.loads(probe.stdout)
    duration = float(info["format"]["duration"])
    streams = {stream["codec_type"]: stream for stream in info["streams"]}
    if not math.isfinite(duration) or duration <= 0 or not {"video", "audio"} <= streams.keys():
        raise ValueError("原片应有有效时长、视频和音轨")
    return video, {"video_id": video_id, "task": str(task.relative_to(root)), "source_recording": recording,
                   "duration_s": duration, "audio": True, "video": streams["video"]}


def transcode(video, destination, options, seek=0):
    result = subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", str(seek), "-i", str(video),
        "-map_metadata", "-1", "-map", "0:v:0", *options, str(destination),
    ], capture_output=True, timeout=600)
    if result.returncode:
        raise ValueError("ffmpeg 转换失败，请检查原片和编码器")


def overview(video):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "overview.mp4"
        transcode(video, path, [
            "-map", "0:a:0", "-vf", "fps=1,scale='min(iw,1280)':-2", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-crf", "25", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart",
        ])
        return path.read_bytes()


def boundary_frames(video, segment, duration):
    windows = []
    for boundary in (segment["start_s"], segment["end_s"]):
        start, end = max(0, boundary - 5), min(duration, boundary + 5)
        if windows and windows[-1][1] >= start:
            windows[-1] = (windows[-1][0], end)
        else:
            windows.append((start, end))
    for start, end in windows:
        with tempfile.TemporaryDirectory() as temp:
            transcode(video, Path(temp) / "%04d.jpg", [
                "-t", str(end - start), "-vf", "fps=5,scale='min(iw,1920)':-2", "-q:v", "4",
            ], seek=start)
            frames = sorted(Path(temp).glob("*.jpg"))
            if not frames:
                raise ValueError(f"{start}–{end} 秒复核窗口未获取到画面")
            for index, frame in enumerate(frames):
                yield round(start + index / 5, 3), frame.read_bytes()
