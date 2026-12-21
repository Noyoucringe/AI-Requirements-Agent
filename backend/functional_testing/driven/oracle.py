"""The verdict of a case: what the page did with a value, compared with what the requirement says.

A pass needs the page to have shown what the rule requires. A click that completed, or a response with a
success status, is not that: a value that must be refused and was not is a failure however smoothly the
page behaved. Where the page gave no signal either way, the result is unverified and says why.
"""

from ..exploration.rules import FAILURE, SUCCESS, describe, identity, succeeded

REFUSALS = (400, 409, 422)


def norm(text):
    return " ".join(str(text or "").split()).casefold()


def shown(value, limit=40):
    """A value as it is told to a reader: short ones as they are, long ones by their length."""
    value = str(value)
    return f"\"{value}\"" if len(value) <= limit else f"{len(value)} characters"


def fresh(before, after):
    return [m for m in after.get("messages", []) if m not in before.get("messages", [])]


def progressed(case, before, after):
    """The form moved on: another page or step, or the field that was filled is no longer there."""
    return identity(before) != identity(after) or case["feature"] not in describe(after)


def about_another_field(text, case, page):
    """Whether a refusal names another field of the form and not the one that was tried: then it is not known to be
    this value that was refused."""
    from ..grounding import overlap
    from .cases import feature_of, label_words, subject_words

    words = subject_words(text)
    mine, theirs = set(), []
    for control in page.get("controls", []):
        labelled = label_words(control["name"])
        if not labelled:
            continue
        if feature_of(control) == case["feature"]:
            mine = labelled
        else:
            theirs.append(labelled)
    if mine and overlap(mine, words) == mine:
        return False
    return any(overlap(other, words) == other for other in theirs)


def refused_text(trial, messages):
    """What the page says in refusing a value: the field's own message, else a new alert or status."""
    return trial.get("error") or next((m for m in messages if FAILURE.search(m)), "")


def judge(case, trial, before, after, facts):
    """(status, rule, actual, reason) for one case. ``trial`` is what the browser saw in the field itself."""
    if case["expect"]["outcome"] == "derive":
        return derived(case, trial, before, after)
    if case["expect"].get("fills") is not None or case["expect"].get("stale") is not None:
        return filled(case, trial)
    outcome, typed, name = case["expect"]["outcome"], case["value"], case["control"]
    kept = trial.get("kept")
    writes = facts.get("writes", [])
    # A classic form answers a post with a redirect to a newly built page: whatever that page says is new, even
    # when it repeats what the page said after an earlier value.
    rebuilt = any(300 <= w["status"] < 400 for w in writes)
    messages = list(after.get("messages", [])) if rebuilt else fresh(before, after)
    done = [w for w in writes if succeeded(w)]
    attempted, blocked = bool(trial.get("attempted")), bool(trial.get("blocked"))
    held_back = kept is not None and typed != "" and kept != typed  # the field would not hold what was typed
    inline = bool(trial.get("error") or trial.get("invalid"))
    refused = [w for w in writes if w["status"] in REFUSALS]
    said = refused_text(trial, messages)
    moved = attempted and not blocked and progressed(case, before, after)
    # A redirect is how a classic form answers whether it took the value or not: it counts as taken only when the
    # page moved on or said so. A success status from an interface call is an answer by itself.
    said_so = any(SUCCESS.search(m) and not FAILURE.search(m) for m in messages)
    accepted = any(not 300 <= w["status"] < 400 for w in done) or moved or (bool(done) and said_so)
    source = f"{case['source']['requirement_id']} {case['source']['ref']} v{case['source']['version']}".strip() \
        if case["source"].get("requirement_id") else "the page's own constraint"

    if outcome == "reject":
        if accepted and not (inline or said):
            return ("failed", "input", f"{name}: {shown(typed)} was accepted, but {source} says it must be refused. "
                    + ("The form moved on." if moved else f"HTTP {done[0]['status']} for {done[0]['path']}."), "")
        if held_back or inline or said or refused or (attempted and not blocked and not accepted):
            wanted = case["expect"]["message"]
            if said and not inline and not wanted and about_another_field(said, case, before):
                return ("unverified", "input", f"{name}: {shown(typed)} was refused, but the page said \"{said}\", which "
                        f"is about another field of the form.", "other_field")
            if wanted and (inline or said) and not any(norm(wanted) in norm(t) for t in (trial.get("error"), said, *messages)):
                return ("failed", "requirement", f"{name}: {shown(typed)} was refused with \"{said or trial.get('error')}\", "
                        f"but {source} documents \"{wanted}\".", "")
            how = (f"the field kept {len(kept)} of {len(typed)} characters" if held_back and not (inline or said)
                   else f"\"{said}\"" if said else "the form did not move on")
            return "passed", "input", f"{name}: {shown(typed)} was refused ({how}), as {source} requires.", ""
        return ("unverified", "input", f"{name}: nothing showed whether {shown(typed)} was accepted or refused.",
                "blocked" if blocked else "no_signal")

    # The value must be accepted.
    if held_back:
        return ("failed", "input", f"{name}: the field kept {len(kept)} of the {len(typed)} characters of a value "
                f"{source} allows.", "")
    if inline or said or refused:
        return "failed", "input", f"{name}: {shown(typed)} is allowed by {source} but was refused ({said or 'HTTP ' + str(refused[0]['status'])}).", ""
    if accepted:
        return "passed", "input", f"{name}: {shown(typed)} was accepted, as {source} requires.", ""
    if kept == typed and not (attempted and not blocked):
        return ("passed", "input", f"{name}: {shown(typed)} was kept and no error was shown, as {source} requires "
                "(field level only: the form was not submitted).", "")
    return "unverified", "input", f"{name}: the form was submitted but neither moved on nor reported a result.", "no_signal"


def derived(case, trial, before, after):
    """A value that must produce a labelled result, such as an age giving a customer type."""
    wanted = case["expect"]["derived"]
    seen = trial.get("watched", {}).get(wanted.get("output"))
    name, label = case["control"], wanted["label"]
    source = f"{case['source']['requirement_id']} {case['source']['ref']} v{case['source']['version']}"
    if trial.get("kept") is not None and trial["kept"] != case["value"]:
        return "unverified", "input", f"{name}: the field would not hold {shown(case['value'])}.", "input_not_kept"
    if seen:
        if norm(seen) == norm(label):
            return "passed", "input", f"{name}: {shown(case['value'])} gave \"{label}\", as {source} states.", ""
        return "failed", "input", f"{name}: {shown(case['value'])} gave \"{seen}\", but {source} states \"{label}\".", ""
    text = lambda page: norm(" ".join([page.get("text", ""), *page.get("messages", [])]))  # noqa: E731
    if norm(label) in text(after) and norm(label) not in text(before):
        return "passed", "input", f"{name}: {shown(case['value'])} gave \"{label}\", as {source} states.", ""
    return "unverified", "input", f"{name}: no result was shown for {shown(case['value'])}.", "no_signal"


def filled(case, trial):
    """A value that must fill other fields, or must not leave the previous fill behind."""
    expect, name = case["expect"], case["control"]
    seen = trial.get("watched", {})
    source = f"{case['source']['requirement_id']} {case['source']['ref']} v{case['source']['version']}"
    if trial.get("kept") is not None and trial["kept"] != case["value"]:
        return "unverified", "input", f"{name}: the field would not hold {shown(case['value'])}.", "input_not_kept"
    if expect.get("fills") is not None:
        wrong = {f: (seen.get(f), v) for f, v in expect["fills"].items() if norm(seen.get(f)) != norm(v)}
        if wrong:
            return ("failed", "input", f"{name}: {shown(case['value'])} should fill "
                    + "; ".join(f"{f.split(' ', 1)[-1]} with \"{v}\" but it shows \"{got or ''}\"" for f, (got, v) in wrong.items())
                    + f" ({source}).", "")
        return "passed", "input", f"{name}: {shown(case['value'])} filled " + ", ".join(
            f"{f.split(' ', 1)[-1]} \"{v}\"" for f, v in expect["fills"].items()) + f", as {source} states.", ""
    before = trial.get("watched_before", {})
    if not all(norm(before.get(f)) == norm(v) for f, v in expect["stale"].items()):
        return ("unverified", "input", f"{name}: the earlier valid value did not fill the fields first, so a stale fill "
                "cannot be told.", "no_signal")
    left = [f.split(" ", 1)[-1] for f, v in expect["stale"].items() if norm(seen.get(f)) == norm(v)]
    if left:
        return ("failed", "input", f"{name}: after {shown(case['value'])}, which {source} gives no fill, "
                f"{', '.join(left)} still show the earlier value.", "")
    return "passed", "input", f"{name}: {shown(case['value'])} left no earlier fill behind, as {source} requires.", ""
