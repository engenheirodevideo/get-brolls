#!/usr/bin/env bash
# fetch.sh — download a trimmed 1080p mp4 segment from YouTube.
# Usage: fetch.sh <video_id> <START-END> <outname> [outdir]
#   START-END example: 00:15-00:35  (HH:MM:SS-HH:MM:SS or MM:SS-MM:SS)
# Result: <outdir>/<outname>.mp4
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_runtime.sh"
id="${1:?usage: fetch.sh <video_id> <START-END> <outname> [outdir]}"
span="${2:?span START-END e.g. 00:15-00:35}"
name="${3:?output basename}"
dir="${4:-.}"
mkdir -p "$dir"
# `res` is the short side: up to 1080 for landscape and vertical alike; SDR before HDR (same as the CLI).
FMT="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b"
SORT="lang,res:1080,hdr:SDR"
gb_ytdlp --no-warnings -f "$FMT" -S "$SORT" \
  --download-sections "*${span}" --force-keyframes-at-cuts \
  -o "${dir}/${name}.%(ext)s" \
  "https://www.youtube.com/watch?v=${id}"
echo "saved: ${dir}/${name}.mp4"
