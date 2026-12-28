"""Shared vocabulary of getbrolls, in a leaf module.

Formats, kinds of match and of media, states of the candidate, of the approval and of the
rights, delivery methods, analysis states and roles, and marker colors live here only
once. Brief, RULES, CLI, SDK and the published schemas repeat these values, and
`tests/test_vocab.py` checks each repetition against the tuples below. The module
imports nothing from getbrolls, so that any other one (including the leaf modules of the
script and of the SDK) can read it without opening a cycle.
"""

# Target format of the delivery (`video.delivery.format` of the brief, `video_format` of RULES).
FORMATS = ("native", "reels", "horizontal")
# How the candidate matches the beat: `intent` of the brief and `match.kind` of the candidate.
MATCH_KINDS = ("literal", "illustrative")
MEDIA_KINDS = ("video", "image")
CANDIDATE_STATES = (
    "candidate",
    "preview_ready",
    "awaiting_approval",
    "approved",
    "acquired",
    "verified",
    "rejected",
    "reference_only",
    "blocked",
    "failed",
)
APPROVAL_STATUSES = ("pending", "approved", "rejected")
RIGHTS_STATUSES = ("unknown", "permitted", "restricted")
# `delivery.method` of the candidate; the schema also accepts `null` (not delivered yet).
DELIVERY_METHODS = ("hardlink", "symlink", "copy", "planned")
# State of each media analysis component (`analysis/media/<id>/<name>.json`).
ANALYSIS_STATUSES = (
    "done",
    "done_partial",
    "unavailable",
    "failed",
    "blocked",
    "not_run_by_this_script",
    "no_speech",
)
# Analysis states that require `reason` to be filled in.
ANALYSIS_STATUSES_WITH_REASON = ("unavailable", "failed", "blocked", "not_run_by_this_script")
# Role of a project media file in the edit (`role` of the analysis), with the same names as the
# editing contract that consumes the analysis.
MEDIA_ROLES = ("aroll", "broll", "footage", "music", "sfx", "narration", "title", "animation", "unknown")
# Media extensions that the project recognizes: components of `assets/` (by type) and
# `analysis --action register` (which only registers media).
VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v")
AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".ogg")
IMAGE_EXTENSIONS = (".png", ".svg", ".webp", ".jpg", ".jpeg")
# Marker colors: the `MarkerColor` enum of OpenTimelineIO, same names.
MARKER_COLORS = (
    "PINK",
    "RED",
    "ORANGE",
    "YELLOW",
    "GREEN",
    "CYAN",
    "BLUE",
    "PURPLE",
    "MAGENTA",
    "BLACK",
    "WHITE",
)
