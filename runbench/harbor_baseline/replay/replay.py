"""Replay the recording's video frames and original audio on one media clock."""

import argparse
import base64
import heapq
import json
import subprocess
import tempfile
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve


def prepare(video, directory, max_width=None):
    duration = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", str(video),
    ], text=True).strip())
    # Round source timestamps up to a 2 fps tick so a frame never appears early.
    video_filter = "fps=2:start_time=0:round=up"
    if max_width is not None:
        video_filter += f",scale='min(iw,{max_width})':-2"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(video),
        "-map", "0:v:0", "-vf", video_filter,
        "-q:v", "3", "-threads:v", "1", "-start_number", "0", str(directory / "%06d.jpg"),
        "-map", "0:a:0", "-af", "aresample=16000:async=1:first_pts=0",
        "-ac", "1", "-c:a", "pcm_s16le", "-t", str(duration),
        "-f", "s16le", str(directory / "audio.pcm"),
    ], check=True)
    return duration


def frames(directory):
    for index, path in enumerate(sorted(directory.glob("*.jpg"))):
        yield index / 2, "frame", path.read_bytes()


def audio_packets(directory):
    with (directory / "audio.pcm").open("rb") as audio:
        total_bytes = 0
        while packet := audio.read(3200):
            total_bytes += len(packet)
            # An audio packet becomes available at the end of its capture interval.
            yield total_bytes / 32000, "audio", packet


def replay(connection, directory, duration, video_id="phy_01_001", *, start_s=0):
    try:
        message = {"type": "start", "video_id": video_id}
        if start_s:
            message["start_s"] = start_s
        connection.send(json.dumps(message))
        start = time.monotonic() - start_s
        events = heapq.merge(audio_packets(directory), frames(directory), key=lambda event: event[0])
        for timestamp, kind, payload in events:
            if timestamp < start_s or (kind == "audio" and timestamp == start_s):
                continue
            time.sleep(max(0, start + timestamp - time.monotonic()))
            connection.send(json.dumps({
                "type": kind, "t_s": timestamp,
                "data": base64.b64encode(payload).decode("ascii"),
            }))
        time.sleep(max(0, start + duration - time.monotonic()))
        connection.send(json.dumps({"type": "end", "t_s": duration}))
    except ConnectionClosed:
        return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按视频时间回放画面与实验原声")
    parser.add_argument("video", type=Path)
    parser.add_argument("--video-id", default="phy_01_001", help="回放的实际视频编号")
    parser.add_argument("--max-width", type=int, help="等比缩小超过此宽度的画面（像素）")
    args = parser.parse_args()
    if args.max_width is not None and args.max_width < 1:
        parser.error("--max-width 必须为正整数")
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        duration = prepare(args.video, directory, args.max_width)
        with serve(lambda ws: replay(ws, directory, duration, args.video_id), "0.0.0.0", 8765,
                   compression=None) as server:
            server.serve_forever()
