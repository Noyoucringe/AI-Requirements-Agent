"""Report database integrity: orphaned references, invalid contexts, schema and index status.

    python -m backend.check_database [--json]

Read-only. Prints counts and identifiers, never document content or credentials.
Run it while no analysis is processing; an analysis that is still saving is reported as
requirements of an analysis that is not completed.
"""

import argparse
import asyncio
import json
import sys

from pymongo import AsyncMongoClient

from .app.config import settings
from .app.integrity import check


async def run(cfg):
    client = AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True, serverSelectionTimeoutMS=3500)
    try:
        return await check(client[cfg.mongodb_database])
    finally:
        await client.close()


def main(argv=None, cfg=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = asyncio.run(run(cfg or settings()))
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(f"Database {report['database']} · schema version {report['schema_version']}")
        for name, n in report["counts"].items():
            print(f"  {name:<24}{n:>10}")
        for item in report["findings"]:
            examples = ", ".join(item["examples"])
            print(f"PROBLEM {item['check']}: {item['count']}" + (f" (e.g. {examples})" if examples else ""))
        for name in report["missing_validators"]:
            print(f"PROBLEM missing validator: {name}")
        for name in report["missing_indexes"]:
            print(f"PROBLEM missing index: {name}")
        print("Integrity check passed." if report["ok"] else "Integrity check found problems.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
