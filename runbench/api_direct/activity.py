"""Optional, causal activity cues for videos with little or no speech."""

import base64
import io
import struct

from PIL import Image, ImageChops


class ActivityDetector:
    def __init__(self):
        self.previous_frame = None
        self.moving = False
        self.last_sound = None

    def frame(self, encoded):
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
            image.draft("L", (64, 36))
            current = image.convert("L").resize((64, 36))
        previous = self.previous_frame
        self.previous_frame = current
        if previous is None:
            return None
        histogram = ImageChops.difference(previous, current).histogram()
        changed = sum(histogram[24:]) / (64 * 36)
        if not self.moving and changed >= 0.06:
            self.moving = True
            return "visual_change"
        if self.moving and changed <= 0.02:
            self.moving = False
            return "visual_settled"
        return None

    def audio(self, encoded, timestamp):
        pcm = base64.b64decode(encoded)
        energy = sum(sample * sample for sample, in struct.iter_unpack("<h", pcm))
        if energy > (len(pcm) // 2) * 600 ** 2:
            self.last_sound = timestamp
        elif self.last_sound is not None and timestamp - self.last_sound >= 0.4:
            self.last_sound = None
            return "audio_pause"
        return None
