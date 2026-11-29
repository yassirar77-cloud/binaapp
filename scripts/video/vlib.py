"""Shared helpers for the BinaApp video pipeline (ffmpeg/ffprobe wrappers, JSON IO)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path


def need(binary):
    if not shutil.which(binary):
        sys.exit(f"missing dependency: {binary} (install it first)")


def run(cmd, quiet=True):
    """Run a command; on failure print its stderr tail and exit."""
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write("\n".join(r.stderr.splitlines()[-25:]) + "\n")
        sys.exit(f"command failed: {' '.join(map(str, cmd[:6]))} ...")
    if not quiet:
        print(r.stdout)
    return r


def probe(path):
    need("ffprobe")
    r = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    info = json.loads(r.stdout)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    out = {"duration": float(info["format"]["duration"]), "has_audio": a is not None, "has_video": v is not None}
    if v:
        num, den = v.get("r_frame_rate", "30/1").split("/")
        out.update(width=int(v["width"]), height=int(v["height"]), fps=round(float(num) / float(den or 1), 3))
    return out


def load(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return path


def ts(sec):
    m, s = divmod(max(sec, 0), 60)
    return f"{int(m):02d}:{s:06.3f}"
