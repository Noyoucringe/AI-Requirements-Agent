"""Measure the autonomous explorer on generated applications with hidden planted defects.

Mock policy (free, checks the machinery):
    python -m backend.tests.benchmark.run --policy mock --out benchmark-results

Live model (paid; only with the owner's approval of the budget):
    python -m backend.tests.benchmark.run --policy live --env-file <path to .env> --approved-usd 0.50 --out benchmark-results

The management application and every generated application use throwaway databases on the loopback
MongoDB and are removed afterwards. The live model sees only the planning payloads of the generated
pages. Nothing about which section is defective is ever sent to it.
"""

import argparse
import json
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app.config import Settings
from backend.app.main import make_app
from backend.functional_testing import environment
from backend.functional_testing.exploration import execution

from ..rbac_world import World, populate, seed_accounts, settings
from ..support import endpoint
from ..test_functional_sessions import forget, start, wait_for_session
from ..test_functional_testing import BASE, drop
from .app import KINDS, generate
from .policy import choose

#: Each entry is one generated application: the planted defects, then the features that work.
APPS = (
    (("persist", "consistency", "phantom", "deny"), ("invalid", "state")),
    (("duplicate", "scope", "state", "runtime"), ("persist", "phantom")),
    (("invalid", "rejected", "server", "permission"), ("consistency", "scope")),
    ((), ("persist", "invalid", "consistency", "phantom", "state", "deny")),
)
LIVE_CAP = 2.00


def attribute(finding, test, sections):
    """The one section a finding is about, judged from what it says, its feature or its page."""
    for text in (finding["actual"], finding["feature"], test.get("page", "")):
        hits = [s for s in sections if re.search(rf"\b{s['noun']}s?\b", text.lower())]
        if len(hits) == 1:
            return hits[0]
    return None


def score(spec, exploration):
    sections = spec["sections"]
    tests = {t["id"]: t for t in exploration["tests"]}
    planted = {s["noun"]: s for s in sections if s["defect"]}
    found, confirmed, false = {}, set(), []
    for finding in exploration["defects"]:
        section = attribute(finding, tests.get(finding["test"], {}), sections)
        row = {k: finding[k] for k in ("rule", "status", "feature", "actual")}
        if section and section["noun"] in planted and finding["rule"] in KINDS[section["kind"]][1]:
            found.setdefault(section["noun"], []).append(row)
            if finding["status"] == "confirmed":
                confirmed.add(section["noun"])
        else:
            false.append(row)
    reports = sum(map(len, found.values())) + len(false)
    confirmed_false = [row for row in false if row["status"] == "confirmed"]
    return {
        "planted": {s["noun"]: s["kind"] for s in planted.values()},
        "detected": sorted(planted[noun]["kind"] for noun in found),
        "confirmed": sorted(planted[noun]["kind"] for noun in confirmed),
        "missed": sorted(s["kind"] for noun, s in planted.items() if noun not in found),
        "false_positives": false,
        "precision": round((reports - len(false)) / reports, 3) if reports else None,
        "recall": round(len(found) / len(planted), 3) if planted else None,
        "confirmed_recall": round(len(confirmed) / len(planted), 3) if planted else None,
        "confirmed_false_positives": len(confirmed_false),
    }


def measure(spec, exploration, seconds):
    usage = exploration["usage"]
    return {
        "seed": spec["seed"],
        "sections": [{k: s[k] for k in ("noun", "kind", "defect")} for s in spec["sections"]],
        "features_discovered": len(exploration["inventory"]),
        "pages_reached": len(exploration["pages"]),
        "tests_generated": len(exploration["tests"]),
        "actions": len(exploration["history"]),
        "counts": exploration["counts"],
        "stopped_because": exploration["reason"],
        "model_requests": usage["attempts"] if usage["requests"] else 0,
        "tokens": usage["total_tokens"],
        "estimated_cost_usd": usage["estimated_cost_usd"],
        "seconds": round(seconds, 1),
        **score(spec, exploration),
    }


@contextmanager
def management(cfg):
    """The application the Super User signs in to, on a throwaway database."""
    seed_accounts(cfg)
    try:
        with TestClient(make_app(cfg), base_url="http://localhost") as client:
            yield populate(World(cfg, client))
    finally:
        drop(cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database, cfg.functional_results_database)


def live_settings(env_file, approved, apps, extra):
    """The provider and key of the given .env, everything else throwaway. Only DeepSeek is accepted."""
    private = Settings(_env_file=env_file)
    target = private.resolve(private.legacy_provider)
    if not re.fullmatch(r"https://api\.deepseek\.com(/.*)?", target.base_url):
        raise SystemExit("The .env provider is not DeepSeek. Nothing was run.")
    return Settings(
        _env_file=None,  # MONGODB_URI from the environment, or the local default
        mongodb_database="requirements_studio_test_bench_" + uuid4().hex[:16],
        llm_provider=private.legacy_provider,
        llm_base_url=target.base_url,
        llm_model=target.model,
        llm_api_key=SecretStr(private.provider_key(private.legacy_provider)),
        llm_thinking="disabled",
        auth_required=True,
        auth_max_attempts=50,
        llm_spend_allowance_usd=approved,
        functional_tests_plan_allowance_usd=approved,
        functional_tests_agent_cost_usd=round(min(2.0, approved / apps), 4),
        **extra,
    )


def run(args):
    apps = APPS[: args.apps]
    # Generous limits on actions, so a run ends because it has explored rather than run out.
    extra = dict(functional_tests_enabled=True, functional_tests_autonomous=True, functional_tests_slow_mo_ms=0,
                 functional_tests_max_actions=args.max_actions, functional_tests_timeout_seconds=900,
                 functional_tests_agent_requests=min(150, args.max_actions + 20),
                 functional_tests_agent_tokens=500000)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results, original = [], execution.Target
    with endpoint() as (url, state):
        state.update(explore=choose, usage=True)
        if args.policy == "live":
            cfg = live_settings(args.env_file, args.approved_usd, len(apps), extra)
        else:
            cfg = settings(url, **extra)
        with management(cfg) as world:
            su, store = world.user("su"), world.client.app.state.functional.runs
            try:
                for number, (planted, healthy) in enumerate(apps, 1):
                    spec = generate(args.seed * 100 + number, planted, healthy)
                    execution.Target = lambda *a, spec=spec, **k: environment.Target(*a, **k,
                                                                                     options={"benchmark": spec})
                    started = time.monotonic()
                    sid = start(su, strategy="autonomous", mode="headless")
                    try:
                        view = wait_for_session(su, sid, seconds=960)
                        exploration = view["exploration"]
                        if not exploration:
                            raise SystemExit(f"Application {number} could not be explored: {view['summary']}")
                        result = measure(spec, exploration, time.monotonic() - started)
                        (out / f"app{number}.json").write_text(json.dumps(
                            {"spec": spec, "result": result, "exploration": exploration}, indent=1), "utf-8")
                        (out / f"app{number}.pdf").write_bytes(su.get(f"{BASE}/sessions/{sid}/report.pdf").content)
                        results.append(result)
                        print(f"app {number}: detected {len(result['detected'])}/{len(result['planted'])}, "
                              f"false positives {len(result['false_positives'])}, "
                              f"{result['model_requests']} requests, {result['seconds']} s", flush=True)
                    finally:
                        forget(store, sid)
            finally:
                execution.Target = original
    summary = summarize(args, results)
    (out / "summary.json").write_text(json.dumps(summary, indent=1), "utf-8")
    print(json.dumps(summary, indent=1))
    return summary


def summarize(args, results):
    planted = sum(len(r["planted"]) for r in results)
    detected = sum(len(r["detected"]) for r in results)
    confirmed = sum(len(r["confirmed"]) for r in results)
    false = sum(len(r["false_positives"]) for r in results)
    true_reports = detected  # one per planted defect; further reports of the same one are not counted
    costs = [r["estimated_cost_usd"] for r in results]
    return {
        "policy": args.policy, "applications": len(results),
        "features_discovered": sum(r["features_discovered"] for r in results),
        "tests_generated": sum(r["tests_generated"] for r in results),
        "planted": planted, "detected": detected, "confirmed": confirmed,
        "missed": [f"app{i}: {kind}" for i, r in enumerate(results, 1) for kind in r["missed"]],
        "false_positives": false,
        "confirmed_false_positives": sum(r["confirmed_false_positives"] for r in results),
        "precision": round(true_reports / (true_reports + false), 3) if true_reports + false else None,
        "recall": round(detected / planted, 3) if planted else None,
        "confirmed_recall": round(confirmed / planted, 3) if planted else None,
        "model_requests": sum(r["model_requests"] for r in results),
        "tokens": sum(r["tokens"] or 0 for r in results),
        # A total with an unpriced part is unknown, not smaller.
        "estimated_cost_usd": None if None in costs else round(sum(costs), 6),
        "seconds": round(sum(r["seconds"] for r in results), 1),
    }


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--policy", choices=("mock", "live"), required=True)
    parser.add_argument("--apps", type=int, default=len(APPS), choices=range(1, len(APPS) + 1))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--max-actions", type=int, default=80)
    parser.add_argument("--out", required=True)
    parser.add_argument("--env-file")
    parser.add_argument("--approved-usd", type=float)
    args = parser.parse_args(argv)
    if args.policy == "live":
        if not args.env_file or not args.approved_usd:
            parser.error("A live benchmark needs --env-file and --approved-usd (the budget you approved).")
        if not 0 < args.approved_usd <= LIVE_CAP:
            parser.error(f"The approved budget must be at most ${LIVE_CAP:.2f}.")
    return args


if __name__ == "__main__":
    run(arguments(sys.argv[1:]))
