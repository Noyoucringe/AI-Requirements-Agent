"""Create or reset the local sign-in account.

    python -m backend.account --email admin@example.com [--name "Display Name"] [--super-user]

The password is read interactively (never from arguments or the environment) and stored in
MongoDB only as a scrypt hash. Existing sessions for that account are signed out.

--super-user makes this account an Organization Super User. That role is never assignable through
the web interface; this server-side command (and backend.migrate_rbac) is the only way to grant it.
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
    parser.add_argument("--super-user", action="store_true", help="grant the Organization Super User role")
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
        if args.super_user:
            if not org:
                print("Start the application once so the organization exists, then rerun with --super-user.", file=sys.stderr)
                return 2
            import asyncio

            from pymongo import AsyncMongoClient

            from .app.rbac import migration

            async def grant():
                async with AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True) as mongo:
                    adb = mongo[cfg.mongodb_database]
                    await migration.seed_roles(adb)
                    await adb.accounts.update_one(
                        {"_id": email, "account_id": {"$exists": False}},
                        {"$set": {"account_id": "ACC-" + __import__("uuid").uuid4().hex}},
                    )
                    return await migration.bootstrap_super_user(adb, org["organization_id"], email)

            asyncio.run(grant())
            print(f"{email} is now an Organization Super User.")
    print(f"Account {email} saved. Existing sessions for it were signed out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
