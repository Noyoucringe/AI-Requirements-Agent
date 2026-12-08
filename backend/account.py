"""Create or reset the local sign-in account.

    python -m backend.account --email admin@example.com [--name "Display Name"]

The password is read interactively (never from arguments or the environment) and stored in
MongoDB only as a scrypt hash. Existing sessions for that account are signed out.
"""

import argparse
import getpass
import sys
from datetime import UTC, datetime

from pymongo import MongoClient

from .app.auth import hash_password
from .app.config import settings

MIN_LENGTH = 12


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="")
    args = parser.parse_args(argv)
    email = args.email.strip().lower()
    if "@" not in email or len(email) > 254:
        parser.error("Enter a valid email address.")
    password = getpass.getpass("New password: ")
    if not MIN_LENGTH <= len(password) <= 512:
        print(f"Use {MIN_LENGTH} to 512 characters.", file=sys.stderr)
        return 2
    if getpass.getpass("Repeat password: ") != password:
        print("Passwords do not match.", file=sys.stderr)
        return 2
    cfg = settings()
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
        db = client[cfg.mongodb_database]
        org = db.organizations.find_one({"status": "active"}, sort=[("created_at", 1)])
        # Before the first startup there is no organization yet; startup assigns it then.
        owner = {"organization_id": org["organization_id"]} if org else {}
        db.accounts.update_one(
            {"_id": email},
            {
                "$set": {
                    "password_hash": hash_password(password),
                    "name": args.name.strip() or email.split("@")[0],
                    "updated_at": datetime.now(UTC),
                    **owner,
                },
                "$setOnInsert": {"created_at": datetime.now(UTC)},
            },
            upsert=True,
        )
        db.auth_sessions.delete_many({"email": email})
    print(f"Account {email} saved. Existing sessions for it were signed out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
