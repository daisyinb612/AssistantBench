"""Resolve client-side video tool calls against one preselected recording."""

import base64
import math
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path


def data_url(mime, path):
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def dimensions(rect):
    width, height = rect["width"], rect["height"]
    if not all(type(value) is int and value > 0 for value in (width, height)):
        raise ValueError("Invalid dimensions")
    return width, height


def sample_frames(command, folder, start, length, source, options):
    fps = options["fps"]
    if type(fps) not in (int, float) or not 0 < fps <= source["source_fps"]:
        raise ValueError("Invalid sampling rate")
    count = math.ceil(round(length * fps, 9))
    width, height = dimensions(source)
    filters = [f"fps={fps}:start_time=0:round=up:eof_action=pass"]
    crop = options.get("crop")
    if crop:
        left, top = crop["x"], crop["y"]
        if not all(type(value) is int and value >= 0 for value in (left, top)):
            raise ValueError("Invalid crop origin")
        width, height = dimensions(crop)
        if left + width > source["width"] or top + height > source["height"]:
            raise ValueError("Crop exceeds source")
        filters.append(f"crop={width}:{height}:{left}:{top}:exact=1")
    if options.get("size"):
        width, height = dimensions(options["size"])
        filters.append(f"scale={width}:{height}")
    if not 1 <= count <= 400 or max(width, height) > 4096 or count * width * height > 200_000_000:
        raise ValueError("Frame budget exceeded")
    subprocess.run([*command, "-map", "0:v:0", "-vf", ",".join(filters), "-frames:v", str(count),
                    "-q:v", "3", str(folder / "%04d.jpg")], check=True, capture_output=True, timeout=300)
    files = sorted(folder.glob("*.jpg"))
    if not files or len(files) < count - 1 or sum(path.stat().st_size for path in files) > 64 * 1024**2:
        raise ValueError("Incomplete or oversized read")
    return [{"timestamp_seconds": start + index / fps, "image_url": data_url("image/jpeg", path)}
            for index, path in enumerate(files) if index / fps < length]


class VideoReader:
    def __init__(self, path, media):
        self.path = path
        self.video_id = media["video_id"]
        stream = media["video"]
        self.metadata = {"duration_seconds": media["duration_s"], "width": stream["width"],
                         "height": stream["height"], "source_fps": float(Fraction(stream["r_frame_rate"])),
                         "has_audio": media["audio"]}

    def read(self, call):
        start, end = call["start_seconds"], call["end_seconds"]
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)):
            raise ValueError("Invalid time")
        end = min(end, self.metadata["duration_seconds"])
        modalities = set(call["modalities"])
        if not 0 <= start < end or not modalities or not modalities <= {"frames", "audio"}:
            raise ValueError("Invalid read")
        command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(self.path), "-map_metadata", "-1"]
        length = end - start
        output = {}
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            if "frames" in modalities:
                output["frames"] = sample_frames(command, folder, start, length, self.metadata, call["frames"])
            if "audio" in modalities:
                if not 0.0125 <= length <= 600 or not self.metadata["has_audio"]:
                    raise ValueError("Invalid audio interval")
                audio = folder / "clip.wav"
                subprocess.run([*command, "-map", "0:a:0", "-t", str(length), "-ac", "1", "-ar", "24000",
                                "-c:a", "pcm_s16le", str(audio)], capture_output=True, check=True, timeout=90)
                if audio.stat().st_size < 644:
                    raise ValueError("Audio unavailable")
                output["audio"] = {"start_seconds": start, "audio_url": data_url("audio/wav", audio)}
        return output

    def respond(self, call):
        if (call.get("execution") != "client" or call.get("video_id") != self.video_id
                or call.get("status", "completed") != "completed"):
            raise ValueError("拒绝未知视频或非客户端工具调用")
        result = {"type": call["type"] + "_output", "execution": "client", "call_id": call["call_id"]}
        if call["type"] == "video_metadata_call":
            return {**result, "output": self.metadata}
        if call["type"] != "video_read_call":
            raise ValueError("不支持该工具")
        try:
            output = self.read(call)
        except (KeyError, ValueError, TypeError, OverflowError, subprocess.SubprocessError):
            output = "Read unavailable. Check source bounds, use a shorter interval or smaller frame size."
        return {**result, "status": "completed", "output": output}
