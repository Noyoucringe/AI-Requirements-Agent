"""How an exploration spends its actions and model requests, on the product's own test copy.

Free. A loopback provider answers every request with a reply that follows the offered order, so this shows
what the worker does with a model that exercises no judgement: which pages it reaches, how many requests it
makes and how much of the run checks something. It says nothing about how well a real model explores.
It needs Edge, as the functional tests do.

    python -m backend.tests.benchmark.efficiency --out .studio\\efficiency --max-actions 100 --plan 6

``--plan`` is the number of steps in each reply. Run it on an older commit to compare two versions.
Input tokens are estimated from the request text at the rate recorded for one real request.
"""

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

from backend.app.ai import provider_schema, tight
from backend.app.prompt_registry import prompt
from backend.functional_testing.exploration import rules

from ..rbac_world import settings
from ..support import endpoint
from ..test_functional_sessions import forget, start, wait_for_session
from .run import management

CHARS_PER_TOKEN = 4.05  # a recorded request of 8,116 characters used 2,005 input tokens
SCHEMA = getattr(rules, "Plan", None) or rules.Choice  # a version before plans asked for one choice a request


def stand_in(plan, payloads):
    """Reply with the first offered controls, one step for each, and keep what the model was sent."""

    def explore(data):
        payloads.append(data)
        if data["task"] == "investigate":
            return {"category": "unknown", "evidence": ""}
        steps, seen = [], set()
        for c in data["choices"]:
            if (c["tool"], c["feature"]) in seen:  # one step for a control, whatever its variants
                continue
            seen.add((c["tool"], c["feature"]))
            words = f"Check {c['tool']} {c['feature']} {c.get('variant', '')}"
            steps.append({"id": c["id"], "tool": c["tool"], "objective": words.strip()[:160]})
            if len(steps) == plan:
                break
        if SCHEMA is rules.Choice:
            return steps[0] if steps else {"id": 0, "tool": "click", "objective": "nothing"}
        return {"steps": steps}

    return explore


def report(view, payloads, seconds):
    ex = view["exploration"]
    history, tests = ex["history"], {t["id"]: t for t in ex["tests"]}
    sizes = [len(json.dumps(p, ensure_ascii=False)) for p in payloads]
    schema_sentence = " Return JSON matching this schema: " + tight(provider_schema(SCHEMA))
    system = len(prompt("explore")) + len(schema_sentence)
    tokens = [round((system + n) / CHARS_PER_TOKEN) for n in sizes]
    print("summary:", view["summary"])
    print("seconds:", round(seconds, 1), "| stopped:", ex["reason"])
    print("actions:", len(history), dict(Counter(h["tool"] for h in history)))
    print(f"model requests: {len(payloads)} {dict(Counter(p['task'] for p in payloads))} | request chars "
          f"avg/total: {sum(sizes) // max(1, len(sizes))} {sum(sizes)} | system prompt chars {system}")
    print(f"estimated input tokens: {sum(tokens)} ({sum(tokens) // max(1, len(tokens))} per request)")
    print("pages:", len(ex["pages"]), sorted({p["page"] for p in ex["pages"]}))
    print("checked rules:", dict(Counter(t.get("checked") for t in ex["tests"])))
    print("behaviour counts:", ex["counts"])
    print("defects:", [(d["rule"], d["status"], d["feature"]) for d in ex["defects"]])
    for h in history:
        t = tests.get(h["test"], {})
        print(f"  {h['step']:>4} {h.get('by', 'model'):<6} {h['tool']:<8} {h['action'][:72]} -> "
              f"{t.get('checked', '')} {t.get('status', '')}")
    print("by:", dict(Counter(h.get("by", "model") for h in history)))


def run(args):
    out, payloads = Path(args.out), []
    out.mkdir(parents=True, exist_ok=True)
    extra = dict(
        functional_tests_enabled=True, functional_tests_autonomous=True, functional_tests_slow_mo_ms=0,
        functional_tests_max_actions=args.max_actions, functional_tests_timeout_seconds=900,
        functional_tests_agent_requests=120, functional_tests_agent_tokens=500000)
    with endpoint() as (url, state):
        state.update(explore=stand_in(args.plan, payloads), usage=True)
        with management(settings(url, **extra)) as world:
            su, store = world.user("su"), world.client.app.state.functional.runs
            started = time.monotonic()
            sid = start(su, strategy="autonomous", mode="headless")
            try:
                view = wait_for_session(su, sid, seconds=960)
            finally:
                forget(store, sid)
    if not view["exploration"]:
        raise SystemExit("The run produced no exploration: " + str(view.get("summary")))
    report(view, payloads, time.monotonic() - started)
    (out / "session.json").write_text(json.dumps(view, indent=1, default=str), "utf-8")
    (out / "requests.json").write_text(json.dumps(payloads, indent=1, ensure_ascii=False), "utf-8")


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-actions", type=int, default=100)
    parser.add_argument("--plan", type=int, default=1, choices=range(1, 7))
    return parser.parse_args(argv)


if __name__ == "__main__":
    run(arguments(sys.argv[1:]))
