"""The clock of a source: what FFmpeg has to be asked for to give a range of it, and the picture on screen at a time."""

import itertools
import math
import re
from typing import NamedTuple

# The times of `frame_times` have three decimals: a frame that begins less than this after one is the one of that time.
LABEL_ROUNDING_S = 0.0005
# Two times closer than this are the same frame: the containers round them.
SAME_FRAME_S = 0.001
# A frame that stays longer than this on screen (screen recordings, slides) is held: without that, the clip starts
# without a picture until the next frame, or ends before the range does.
HELD_FRAME_S = 0.1
# A picture that starts up to this much after the sound is normal; more than that is a piece of the video missing.
LATE_PICTURE_S = 0.5
END_SLACK_S = 0.25
_HOLD_RATES = (10, 60)
_HOLD_RATE = 30


class Packets(NamedTuple):
    """What a file has from a seek on, in seconds of the file: `pictures` are (time, keyframe) in time order, and
    `origin` is the first time written in a file of `media._MOVING_ZERO`."""

    pictures: list[tuple[float, bool]]
    data_end: float
    rate: str
    origin: float | None
    tick: float

    def on_tick(self, seek):
        """`seek`, or a little before it. FFmpeg counts from the seek in the clock of the file: in an AVI or in a slow
        MP4, which count whole frames, what is left over of a tick would move every picture."""
        return seek if self.tick <= SAME_FRAME_S else round(math.floor(seek / self.tick + 1e-6) * self.tick, 9)


class Window(NamedTuple):
    """How FFmpeg gives a range: `seek` at the input, `skip` to decode and drop, and `hold`, the filters that keep a
    still frame on screen. `late` is how much the picture of the source itself starts after the range, and `longest` is
    the longest time that one frame of it stays on screen, when it is known. With an `origin` (see
    `media._MOVING_ZERO`), FFmpeg uses the times written in the file."""

    seek: float
    skip: float
    span: float
    hold: str = ""
    late: float = 0.0
    longest: float | None = None
    origin: float | None = None

    def clock(self):
        """(options for the input, when the range starts in the times that they give)."""
        seek = ["-ss", ffmpeg_time(self.seek)] if self.seek else []
        if self.origin is None:
            return seek, self.skip
        return ["-copyts", *seek], self.origin + self.seek + self.skip


def ffmpeg_time(value):
    """A time for FFmpeg, which does not read the `1e-07` that Python writes for a very small number."""
    text = str(value)
    return f"{value:.9f}" if "e" in text else text


def hold_filters(rate, length, begins=0.0):
    """Filters that repeat the frame on screen at a constant rate, for `length` seconds after the last frame. What the
    seek gives begins at `begins`: the first picture is there from then on, also when it comes a little later."""
    try:
        above, below = (int(part) for part in rate.split("/"))
        known = _HOLD_RATES[0] <= above / below <= _HOLD_RATES[1]
    except (ValueError, ZeroDivisionError):
        known = False
    if not known:
        above, below = _HOLD_RATE, 1
    # On a frame of the output: `fps` counts from there, and a part of a frame would move every picture.
    begins = math.floor(begins * above / below) * below / above
    # `round=up` gives each output frame what the source shows at its time: by default `fps` may show the next picture
    # half a frame early, after the end of the range. With `settb` the range begins and ends at its exact times, also in
    # a file that counts time in whole frames, where the small step back of `setpts` would be a whole frame.
    return (
        f"settb=AVTB,setpts=PTS-{LABEL_ROUNDING_S}/TB,"
        f"fps={above}/{below}:round=up:start_time={ffmpeg_time(begins)},"
        f"tpad=stop_mode=clone:stop_duration={ffmpeg_time(length)},settb=AVTB,"
    )


def range_input(window, src):
    """(input arguments, first video filters) that give a picture filter exactly the range of `window`."""
    seek, starts = window.clock()
    # Not `PTS-STARTPTS`: a picture that starts a little after the range keeps that time, and the labels are right.
    begins = ffmpeg_time(starts)
    trim = f"trim=start={begins}:duration={ffmpeg_time(window.span)},setpts=round(PTS-{begins}/TB),"
    return (
        [*seek, "-t", ffmpeg_time(window.skip + window.span), "-i", str(src)],
        window.hold + (trim if starts or window.hold else ""),
    )


# What `metadata=mode=print` says about each frame that it prints.
_PICTURE_TIME = re.compile(r"pts_time:(-?[\d.]+(?:e-?\d+)?)")


def sample_input(window, src, n):
    """(input arguments, video filters) that take `n` frames evenly spread in `window`, each one the frame on screen at
    its time in `frame_times`. The run prints when the first picture begins, for `first_picture`."""
    seek, starts = window.clock()
    covered = ffmpeg_time(window.skip + window.span)
    filters = (
        # The last frame stays on screen when the picture ends before the range does.
        f"tpad=stop_mode=clone:stop_duration={covered}",
        # AVI counts time in frames: too coarse to say what is on screen between two of them.
        "settb=AVTB",
        # With `hold`, the frame on screen at the start begins before it. In the other files the clip opens with the
        # next one, so the sheet does too, and the first label is the time of that frame.
        *([f"trim=start={ffmpeg_time(starts)}"] if starts and not window.hold else ()),
        f"setpts=round(PTS-({ffmpeg_time(starts)}+{LABEL_ROUNDING_S})/TB)",
        "metadata=mode=add:key=first:value=1:enable='eq(n,0)'",
        "metadata=mode=print:file=-:enable='eq(n,0)'",
        # `round=up`: by default `fps` takes the frame nearest to the middle of the step, half a step after the label.
        f"fps={n / window.span}:start_time=0:round=up",
        f"trim=end_frame={n}",
    )
    return [*seek, "-t", covered, "-i", str(src)], ",".join(filters)


def first_picture(printed):
    """From the start of the range to its first picture, in seconds, as the run of `sample_input` printed it."""
    found = _PICTURE_TIME.search(printed or "")
    return max(0.0, float(found[1]) + LABEL_ROUNDING_S) if found else 0.0


def each_picture(window):
    """The filters that print the time, in the range of `window`, of each picture that FFmpeg can read, for `hole`."""
    _seek, starts = window.clock()
    marked = "metadata=mode=add:key=shown:value=1,metadata=mode=print:file=-"
    return f"settb=AVTB,setpts=PTS-{ffmpeg_time(starts)}/TB,{marked}"


def hole(printed, window):
    """For how long, in seconds, the picture of the range stops where the file has more of it: all the range when its
    start cannot be read, and zero when nothing is missing."""
    times = sorted(float(at) for at in _PICTURE_TIME.findall(printed or ""))
    longest = window.longest
    accepted = LATE_PICTURE_S if longest is None else max(HELD_FRAME_S, 2 * longest)
    if not times or times[0] >= window.span or times[0] > window.late + accepted:
        return window.span
    if longest is None:
        return 0.0  # the picture of this file stays on screen for long: there is no telling what is missing
    marks = [min(max(at, 0.0), window.span) for at in times]
    middle = max((after - before for before, after in itertools.pairwise(marks)), default=0.0)
    end = window.span - max(at for at in times if at < window.span)
    return max(middle if middle > longest + LATE_PICTURE_S else 0.0, end if end > longest + END_SLACK_S else 0.0)
