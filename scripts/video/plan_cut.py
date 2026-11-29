#!/usr/bin/env python3
"""Job 1 helper: turn words.json into an editable cut plan.

  python scripts/video/plan_cut.py project/words.json --out project/cutplan.json

Rules (from docs/marketing/video/RULES.md, "The cut"):
  * a pause longer than --max-pause (0.5 s) ends a phrase; the silence is removed
  * filler words (um, uh, erm, emm, ah...) are dropped
  * a retake = a phrase whose opening words are repeated by a later phrase soon after;
    the EARLIER take is dropped and the LAST clean take is kept
  * low-confidence phrases are flagged for a human listen, never auto-dropped

The plan is a proposal. Read cutplan.txt, flip "keep" where it is wrong, then run apply_cut.py.
"""
import argparse
import difflib
import re
from pathlib import Path

from vlib import load, save, ts

FILLERS = {"um", "umm", "uh", "uhh", "erm", "emm", "em", "hmm", "ah", "aa", "aaa", "eh", "er"}


def norm(w):
    return re.sub(r"[^\w]", "", w.lower())


def phrases(words, max_pause):
    out, cur = [], []
    for w in words:
        if cur and w["start"] - cur[-1]["end"] > max_pause:
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def similar_start(a, b, n=4):
    """Same opening two words, or a close match over the first n words = probably a retake."""
    ta = [norm(w["w"]) for w in a][:n]
    tb = [norm(w["w"]) for w in b][:n]
    k = min(len(ta), len(tb))
    if k < 2:
        return False
    return ta[:2] == tb[:2] or difflib.SequenceMatcher(None, ta[:k], tb[:k]).ratio() >= 0.75


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("words")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-pause", type=float, default=0.5)
    ap.add_argument("--pad", type=float, default=0.12, help="seconds kept before/after speech")
    ap.add_argument("--lookahead", type=int, default=4, help="phrases ahead to search for a retake")
    a = ap.parse_args()

    data = load(a.words)
    words = [w for w in data["words"] if norm(w["w"]) not in FILLERS]
    dropped_fillers = len(data["words"]) - len(words)
    ph = phrases(words, a.max_pause)

    segs = []
    for i, p in enumerate(ph):
        text = " ".join(w["w"] for w in p)
        seg = {"id": i, "start": round(max(p[0]["start"] - a.pad, 0), 3), "end": round(p[-1]["end"] + a.pad, 3),
               "words": f"w{p[0]['i']}-w{p[-1]['i']}", "text": text, "keep": True, "reason": ""}
        for j in range(i + 1, min(i + 1 + a.lookahead, len(ph))):
            if similar_start(p, ph[j]):
                seg.update(keep=False, reason=f"retake: later take is segment {j}")
                break
        if seg["keep"] and min(w["p"] for w in p) < 0.5:
            seg["reason"] = "CHECK BY EAR: low-confidence word"
        # stutter inside a phrase: "saya nak saya nak" -> flag
        toks = [norm(w["w"]) for w in p]
        if seg["keep"] and any(toks[k:k + 2] == toks[k + 2:k + 4] and toks[k] for k in range(len(toks) - 3)):
            seg["reason"] = (seg["reason"] + "; " if seg["reason"] else "") + "CHECK: repeated words inside phrase"
        segs.append(seg)
    # clamp overlaps created by padding
    for x, y in zip(segs, segs[1:]):
        if x["end"] > y["start"]:
            mid = round((x["end"] + y["start"]) / 2, 3)
            x["end"], y["start"] = mid, mid

    plan = {"source": data["source"], "max_pause": a.max_pause, "segments": segs}
    save(a.out, plan)
    kept = [s for s in segs if s["keep"]]
    lines = [f"{'KEEP' if s['keep'] else 'DROP'}  #{s['id']:<3} [{ts(s['start'])}-{ts(s['end'])}] {s['text']}"
             + (f"   <-- {s['reason']}" if s["reason"] else "") for s in segs]
    Path(a.out).with_suffix(".txt").write_text("\n".join(lines) + "\n")
    raw = data["words"][-1]["end"] if data["words"] else 0
    print(f"{len(segs)} phrases, {len(segs) - len(kept)} dropped as retakes, {dropped_fillers} fillers removed")
    print(f"speech kept: {sum(s['end'] - s['start'] for s in kept):.1f}s of {raw:.1f}s raw")
    print(f"review: {Path(a.out).with_suffix('.txt')}")


if __name__ == "__main__":
    main()
