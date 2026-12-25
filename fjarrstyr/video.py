"""Compresses pictures of the screen: H.264 video, or JPEG when either side can't do video."""
import io
from fractions import Fraction

from PIL import Image

try:
    import av
    import numpy
except ImportError:
    av = None


def size_for(width, height, max_width):
    """Scaled size in whole 16-pixel blocks, which the phone's decoder needs."""
    w = max(16, min(max_width, width) // 16 * 16)
    return w, max(16, round(height * w / width / 16) * 16)


class Encoder:
    def __init__(self, width, height, max_width, bitrate, fps):
        self.key = (width, height, max_width, bitrate, fps)
        self.source = (width, height)
        self.width, self.height = size_for(width, height, max_width)
        self.count = 0
        codec = av.CodecContext.create("libx264", "w")
        codec.width, codec.height, codec.pix_fmt = self.width, self.height, "yuv420p"
        codec.time_base, codec.framerate = Fraction(1, fps), Fraction(fps, 1)
        codec.gop_size = 10 ** 6  # nothing gets lost on the way, so one key frame is enough
        codec.max_b_frames = 0
        codec.options = {
            "preset": "superfast", "tune": "zerolatency", "profile": "baseline", "crf": "23",
            "maxrate": str(bitrate), "bufsize": str(bitrate // 3),
        }
        self.codec = codec

    def encode(self, bgra):
        width, height = self.source
        frame = av.VideoFrame.from_ndarray(
            numpy.frombuffer(bgra, numpy.uint8).reshape(height, width, 4), format="bgra")
        frame = frame.reformat(self.width, self.height, "yuv420p", interpolation="BILINEAR")
        frame.pts = self.count
        self.count += 1
        return b"".join(bytes(p) for p in self.codec.encode(frame))


def jpeg(bgra, width, height, max_width, quality):
    image = Image.frombytes("RGB", (width, height), bgra, "raw", "BGRX")
    if width > max_width:
        image = image.resize((max_width, round(height * max_width / width)),
                             Image.Resampling.BILINEAR, reducing_gap=1.5)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()
