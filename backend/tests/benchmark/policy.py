"""A label-blind stand-in for the model, for architecture tests only.

It prefers kinds of control, never particular screens, names, rules or defects, and it quotes an
outcome from a requirement that names the chosen button. It proves that discovery and the checks work
without a script; it says nothing about how well a real model explores.
"""

import re

PRIORITY = {"submit": 9, "fill": 8, "select": 7, "toggle": 6, "click": 5, "navigate": 4, "inspect": 3,
            "return": 3, "read": 2, "switch": 1}


def choose(data):
    """A short plan: the best choice, and for a form also each other control once, then its submit."""
    if data["task"] == "investigate":
        return {"category": "unknown", "evidence": ""}
    ranked = sorted(data["choices"], key=lambda c: -PRIORITY.get(c["tool"], 0))
    chosen = ranked[:1]
    if chosen[0]["tool"] in ("submit", "fill", "select", "toggle"):
        seen = {chosen[0]["feature"]}
        for c in ranked:
            if c["tool"] in ("fill", "select", "toggle") and c["feature"] not in seen:
                seen.add(c["feature"])
                chosen.append(c)
        chosen += [c for c in ranked if c["tool"] == "submit"][:1]
    return {"steps": [step(data, c) for c in chosen[:6]]}


def step(data, choice):
    words = f"Check {choice['tool']} {choice['feature']} {choice.get('variant', '')}"
    answer = {"id": choice["id"], "tool": choice["tool"], "objective": words.strip()[:160]}
    expect = quoted(data, choice)
    if expect:
        answer["expect"] = expect
    return answer


def quoted(data, choice):
    """The outcome a criterion quotes after naming this button, unless the input is invalid or the
    criterion is about somebody else."""
    if choice["tool"] not in ("click", "submit") or choice.get("variant", "").startswith("invalid"):
        return None
    name = choice["feature"].split(" ", 1)[1].split(" (")[0]
    for reference in data["references"]:
        phrases = re.findall(r'"([^"]+)"', reference["text"])
        somebody_else = data["page"].startswith("super_user") and "project member" in reference["text"]
        if name in phrases and len(phrases) > 1 and not somebody_else:
            outcome = phrases[phrases.index(name) + 1] if phrases.index(name) + 1 < len(phrases) else None
            if outcome:
                return {"ref": reference["ref"], "quote": f'"{outcome}"', "text": outcome}
    return None
