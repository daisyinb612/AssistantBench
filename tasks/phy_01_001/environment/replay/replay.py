"""Replay the recording's video frames and original audio on one media clock."""

import base64
import heapq
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve


def prepare(video, directory):
    duration = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", str(video),
    ], text=True).strip())
    # Round source timestamps up to a 2 fps tick so a frame never appears early.
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(video),
        "-map", "0:v:0", "-vf", "fps=2:start_time=0:round=up",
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


def replay(connection, directory, duration):
    try:
        connection.send(json.dumps({"type": "start", "video_id": "phy_01_001"}))
        start = time.monotonic()
        events = heapq.merge(frames(directory), audio_packets(directory), key=lambda e: e[0])
        for timestamp, kind, payload in events:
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
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        duration = prepare(Path(sys.argv[1]), directory)
        with serve(lambda ws: replay(ws, directory, duration), "0.0.0.0", 8765,
                   compression=None) as server:
            server.serve_forever()
