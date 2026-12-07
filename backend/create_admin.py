#!/usr/bin/env python3
"""
Create (or promote) an administrator account from the command line.

This is how you get your FIRST real admin on a deployed instance, where the
demo accounts from seed.py must not exist and admins can't self-register:

    python create_admin.py --email you@college.edu --name "Your Name"

The password is prompted for (not echoed). For scripted setups use the
COGNIQ_ADMIN_PASSWORD environment variable instead of a command-line flag, so
it doesn't end up in shell history or the process list.
"""
import argparse
import getpass
import os
import sys

import config
from database import Base, SessionLocal, engine
import models
import auth


def create_admin(db, email: str, name: str, password: str) -> str:
    """Returns 'created' or 'promoted'. Raises ValueError on a bad password."""
    if len(password) < config.MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {config.MIN_PASSWORD_LENGTH} characters.")
    email = email.strip().lower()
    user = db.query(models.User).filter(models.User.email == email).first()
    if user:
        user.role = models.Role.admin
        user.hashed_password = auth.hash_password(password)
        user.is_active = True
        db.commit()
        return "promoted"
    db.add(models.User(name=name.strip(), email=email,
                       hashed_password=auth.hash_password(password), role=models.Role.admin))
    db.commit()
    return "created"


def main() -> int:
    ap = argparse.ArgumentParser(description="Create or promote a COGNIQ administrator.")
    ap.add_argument("--email", required=True)
    ap.add_argument("--name", default="Administrator")
    args = ap.parse_args()

    password = os.environ.get("COGNIQ_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            print("Passwords do not match.", file=sys.stderr)
            return 1

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        result = create_admin(db, args.email, args.name, password)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"Admin account {result}: {args.email.strip().lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
