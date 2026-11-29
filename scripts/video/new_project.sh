#!/usr/bin/env bash
# Start a video project:  scripts/video/new_project.sh <slug> <raw-footage-file>
# Projects live in video-projects/ (git-ignored: footage is big). Approved graphics go back into
# docs/marketing/video/graphics-library so the next video reuses them.
set -euo pipefail
slug=${1:?usage: new_project.sh <slug> <raw.mp4>}; raw=${2:?raw footage path}
root="$(git rev-parse --show-toplevel)/video-projects/$slug"
mkdir -p "$root"/{graphics,broll,sfx,music,check,stills,retakes}
[ -e "$root/raw.${raw##*.}" ] || cp "$raw" "$root/raw.${raw##*.}"
cat > "$root/project.json" <<JSON
{"slug": "$slug", "raw": "raw.${raw##*.}", "format": "1080x1920", "av_offset": 0.0,
 "status": {"cut": "todo", "beatmap": "todo", "look": "todo", "motion": "todo", "broll_sound": "todo", "check": "todo"}}
JSON
echo "project ready: $root"
