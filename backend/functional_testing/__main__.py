"""``python -m backend.functional_testing``: run a scenario from the command line.

The command line is an operator tool: it needs no application account, and keeps its records in the
configured results database. Nothing of the product database is read or written.
"""

import argparse
import sys

from filelock import FileLock, Timeout

from ..app.config import STATE, settings
from .runner import EVIDENCE_ROOT, execute, purge_evidence
from .scenarios import SCENARIOS
from .service import recover
from .storage import PASSED, Busy, RunStore


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m backend.functional_testing")
    parser.add_argument("scenario", choices=sorted(SCENARIOS))
    parser.add_argument("--timeout", type=int, default=None, help="seconds for the whole run")
    parser.add_argument("--mode", choices=("headless", "visible"), default="headless",
                        help="visible opens a browser window on this machine, in slow motion")
    args = parser.parse_args(argv)
    cfg = settings()
    uri = cfg.mongodb_uri.get_secret_value()
    STATE.mkdir(exist_ok=True)
    lock = FileLock(STATE / "functional-tests-cli.lock")
    try:
        lock.acquire(timeout=0)
    except Timeout:
        print("Another command-line functional test is running.")
        return 2
    store = RunStore(uri, cfg.functional_results_database)
    try:
        store.setup()
        recover(store, uri, "command-line")  # anything still open was left by a stopped run
        purge_evidence(
            store, "command-line", cfg.functional_tests_evidence_days, cfg.functional_tests_evidence_runs,
            cfg.functional_tests_failed_evidence_days,
        )
        run = store.create(
            "command-line", args.scenario, {"account_id": None, "name": "command line"}, mode=args.mode
        )
        result = execute(
            store, run["run_id"], uri, args.timeout or cfg.functional_tests_timeout_seconds,
            slow_mo_ms=cfg.functional_tests_slow_mo_ms,
        )
        for row in store.steps_of(run["run_id"]):
            print(f"  {row['status']:7} {row['title']}" + (f": {row['error']}" if row.get("error") else ""))
        for row in result["checks"]:
            print(f"  {'passed' if row['passed'] else 'failed':7} database: {row['check']}")
        print(f"{result['status'].upper()} {result['summary']}")
        print(f"Run {result['run_id']}; evidence in {EVIDENCE_ROOT / result['run_id']}")
        return 0 if result["status"] == PASSED else 1
    except Busy as exc:
        print(exc)
        return 2
    finally:
        store.close()
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
