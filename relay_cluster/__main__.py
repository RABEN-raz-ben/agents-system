"""Opt-in administration of the shared Relay namespace."""

import argparse
import json
import os
from pathlib import Path
import sys

from .backup import backup, restore, retention
from .db import ClusterError, Database


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="Initialize the schema with its owner role")
    commands.add_parser("probe", help="Check the connection without applying migrations")
    commands.add_parser("ready", help="Check schema, storage and configured expiry")
    save = commands.add_parser("backup", help="Write a signed, encrypted archive")
    save.add_argument("archive", type=Path)
    save.add_argument("--recipient", required=True)
    recover = commands.add_parser("restore", help="Authenticate an archive for a fresh destination")
    recover.add_argument("archive", type=Path)
    recover.add_argument("--apply", action="store_true", help="Restore into the empty destination")
    for command in (save, recover):
        command.add_argument("--signer", required=True)
        command.add_argument("--gpg-home", type=Path, required=True)
    prune = commands.add_parser("prune", help="Inspect or remove bounded old synthetic data")
    prune.add_argument("--days", type=int, default=30)
    prune.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    db = None
    try:
        db = Database.from_env(os.environ)
        if db is None:
            raise ClusterError("disabled")
        if args.command == "migrate":
            result = db.migrate()
        elif args.command == "probe":
            result = db.probe()
        elif args.command == "ready":
            result = db.ready()
        elif args.command == "prune":
            result = retention(db, days=args.days, apply=args.apply)
        else:
            dsn = os.environ.get("DATABASE_URL")
            common = {"signer": args.signer, "gpg_home": args.gpg_home}
            if args.command == "backup":
                result = backup(db, dsn, os.environ, args.archive, recipient=args.recipient, **common)
            else:
                result = restore(db, dsn, os.environ, args.archive, apply=args.apply, **common)
        print(json.dumps(result, default=str, ensure_ascii=False))
    except ClusterError as error:
        print(error.code, file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
