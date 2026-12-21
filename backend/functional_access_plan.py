"""Show what the functional testing access workflow adds to a MongoDB server, without changing anything.

    python -m backend.functional_access_plan              dry run: read-only, writes nothing
    python -m backend.functional_access_plan --apply      create the two collections and their indexes

Both collections live in the functional testing results database (``<application database>_ft`` unless
FUNCTIONAL_TESTS_DATABASE says otherwise), never in the application's own database. Nothing existing is altered or
removed. Starting the server with FUNCTIONAL_TESTS_ENABLED=true creates the same collections, so this command exists to
show the change beforehand and to make it separately when the server should not.
"""

import sys

from pymongo import MongoClient

from .app.config import Settings
from .functional_testing.access_requests import AccessStore

COLLECTIONS = ("functional_access_requests", "functional_access_notices")


def plan(db):
    """(collection, exists, document count) for each collection the workflow uses. Reads only."""
    present = set(db.list_collection_names())
    return [(name, name in present, db[name].estimated_document_count() if name in present else 0) for name in COLLECTIONS]


def main(argv):
    cfg = Settings()
    client = MongoClient(cfg.mongodb_uri.get_secret_value(), serverSelectionTimeoutMS=3000)
    db = client[cfg.functional_results_database]
    print(f"Database: {cfg.functional_results_database} (the application database is not touched)")
    for name, exists, count in plan(db):
        print(f"  {name}: {'exists, ' + str(count) + ' documents' if exists else 'would be created'}")
    print("  indexes: unique request_id; one open request per person and project; lookups by requester and by status;")
    print("           unique notification_id and dedup_key; notices by recipient and by request")
    if "--apply" not in argv:
        print("Dry run: nothing was written. Run again with --apply to create them.")
        return 0
    AccessStore(db).setup()
    print("Created. Existing data was not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
