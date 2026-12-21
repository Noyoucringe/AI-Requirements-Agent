"""Choosing a replacement when a recorded control is no longer found.

A recorded step names a control by role and visible label. When the page no longer has it, a candidate is accepted
only if it is plainly the same control (same role, nearly the same words), is the only such candidate, and a
person has not forbidden healing. An acceptance is a repair for this run: it never changes the recorded step. A
candidate that is merely similar, or one of several, is refused and reported, never picked silently, and a
permanent change to the step needs a person's approval.
"""

import re
from difflib import SequenceMatcher

THRESHOLD = 0.82
MARGIN = 0.12


def words(text):
    found = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split()
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in found]


def likeness(a, b):
    left, right = words(a), words(b)
    if not left or not right:
        return 0.0
    ratio = SequenceMatcher(None, " ".join(left), " ".join(right)).ratio()
    shared = len(set(left) & set(right)) / max(len(set(left)), len(set(right)))
    return round(min(ratio, 0.5 + shared / 2) if ratio < 1 else 1.0, 3)


def heal(step, controls):
    """('found', control) when still there; ('healed', control, note) when plainly the same control moved or
    renamed slightly; ('refused', None, why) when nothing may be chosen without a person."""
    label, role = step.get("label", ""), step.get("role")
    same = [c for c in controls if (not role or c["role"] == role)]
    exact = [c for c in same if words(c["name"]) == words(label)]
    if len(exact) == 1:
        return "found", exact[0], ""
    if len(exact) > 1:
        return "refused", None, f'More than one control is called "{label}".'
    ranked = sorted(((likeness(label, c["name"]), c) for c in same), key=lambda t: -t[0])
    if not ranked or ranked[0][0] < THRESHOLD:
        best = f' The closest was "{ranked[0][1]["name"]}".' if ranked else ""
        return "refused", None, f'"{label}" was not found.{best} A person must decide whether it is the same control.'
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < MARGIN:
        return "refused", None, f'More than one control looks like "{label}".'
    chosen = ranked[0][1]
    return "healed", chosen, f'"{label}" was not found; used "{chosen["name"]}" for this run only.'
