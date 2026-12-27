"""Synthetic media made with FFmpeg (`lavfi`) for the real-cycle tests.

It gathers the ~16 blocks now spread over `test_cli.py`, `test_core.py`,
`test_inspect.py`, `test_guidance.py`, `test_nasa_spaced_urls.py`,
`test_instagram_recovery.py`, `test_social_recovery.py` and `test_workflow.py`.
The three `synth_*` helpers call `subprocess.run(..., check=True)` without capturing
the output, the same form used in every existing block. The `ffmpeg` flags and
their order are the ones already in use, only parameterized.

`skip_unless_ffmpeg` is the same `unittest.skipUnless(shutil.which("ffmpeg"), …)`
repeated on each test method that synthesizes media; import it and apply it as a
decorator.
"""

import shutil
import subprocess
import unittest

skip_unless_ffmpeg = unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")


def synth_video(path, size="160x90", duration=6, rate=10, pattern="testsrc"):
    """Synthetic H.264/yuv420p video from `lavfi` (`testsrc` or `testsrc2`)."""
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"{pattern}=size={size}:duration={duration}:rate={rate}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


def mark_hdr(source, target, transfer="arib-std-b67"):
    """Copy an H.264 video with the BT.2020 and HDR marks of `transfer` (`smpte2084` or `arib-std-b67`)."""
    code = {"smpte2084": 16, "arib-std-b67": 18}[transfer]
    marks = f"h264_metadata=colour_primaries=9:transfer_characteristics={code}:matrix_coefficients=9"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-c", "copy", "-bsf:v", marks, str(target)], check=True)


def synth_image(path, color="red", size="64x64"):
    """Synthetic one-frame image from `lavfi` `color=`."""
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={size}",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
    )


def synth_audio(path, frequency=440, duration=1):
    """Synthetic AAC audio from `lavfi` `sine=`."""
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration={duration}",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
