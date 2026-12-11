"""Manual DA-13 child benchmark. Run once per measurement from a fresh process.

    python -m tests.p1_gif_benchmark 30
    python -m tests.p1_gif_benchmark 120

Real renderer/encoder, two players, 960x540, one distinct date per frame.
A third argument may select WEBP (the codec is unchanged).
Peak is the OS process high-water mark before decoding, not Python allocations.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

from services.race_animation import AnimationOptions, RaceSnapshot, _encode


class _Progress:
    def send(self, value):
        if value[0] == "error":
            raise RuntimeError(value[1])

    def close(self):
        pass


def _peak_bytes():
    if sys.platform != "win32":
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in
            ("peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged",
             "nonpaged", "pagefile", "peak_pagefile")
        ]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    query = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_ws


def main(total, kind='GIF'):
    seconds, fps = {30: (6, 5), 120: (12, 10)}[total]
    opts = AnimationOptions(format=kind, seconds=seconds, fps=fps, width=960, loop=True)
    dates = tuple((date(2025, 4, 1) + timedelta(days=i)).isoformat() for i in range(total))
    a = tuple(.7 + ((i * 3) % 29) / 100 for i in range(total))
    b = tuple(None if i % 13 == 0 else .75 + ((i * 7) % 35) / 100 for i in range(total))
    shot = RaceSnapshot(dates, (a, b), ("Player A", "Player B"), "OPS", 2025, (.6, 1.2))
    with tempfile.TemporaryDirectory(prefix="dugout-da13-") as directory:
        out = Path(directory) / f"sample.{kind.lower()}"
        base = _peak_bytes()
        start = time.perf_counter()
        _encode(shot, opts, str(out), _Progress())
        elapsed, peak = time.perf_counter() - start, _peak_bytes()
        digest = hashlib.sha256()
        with Image.open(out) as im:
            count, size, loop = im.n_frames, im.size, im.info.get("loop")
            timing = []
            for i in range(count):
                im.seek(i)
                im.load()  # WebP exposes the frame duration only after loading its pixels.
                with im.convert("RGB") as rgb:
                    digest.update(rgb.tobytes())
                timing.append(im.info["duration"])
        print(json.dumps(dict(kind=kind, frames=count, size=size, loop=loop, delays=sorted(set(timing)),
                              total_ms=sum(timing), pixel_sha256=digest.hexdigest(),
                              baseline_mib=round(base/2**20, 2), peak_mib=round(peak/2**20, 2),
                              seconds=round(elapsed, 3), bytes=out.stat().st_size)))


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2].upper() if len(sys.argv) > 2 else 'GIF')
