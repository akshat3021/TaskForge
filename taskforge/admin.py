"""Trusted database operator CLI. No remote project or credential administration."""

import argparse
import sys
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from taskforge.core.api_keys import create_project, issue_key, revoke_key
from taskforge.core.config import Settings
from taskforge.db.engine import create_database_engine


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    project = commands.add_parser("create-project")
    project.add_argument("--name", required=True)
    issue = commands.add_parser("issue-key")
    issue.add_argument("--project-id", required=True, type=UUID)
    issue.add_argument("--days", type=int, default=90)
    revoke = commands.add_parser("revoke-key")
    revoke.add_argument("--key-id", required=True)
    args = parser.parse_args()

    try:
        engine = create_database_engine(Settings())
    except ValueError:
        print("Invalid database configuration", file=sys.stderr)
        return 1
    try:
        sessions = sessionmaker(engine)
        if args.command == "create-project":
            print(create_project(sessions, args.name))
        elif args.command == "issue-key":
            print(issue_key(sessions, args.project_id, args.days))
        else:
            print("Revoked" if revoke_key(sessions, args.key_id) else "No change")
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    except SQLAlchemyError:
        # A failed commit can be ambiguous; never print a token from an unacknowledged write.
        print("Database operation failed; verify the outcome before repeating", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
