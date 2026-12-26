"""Create the admin players (skipping any that exist) and write everyone's admin links to
links/admins.txt, which git ignores. Links are not printed so they stay out of terminal
scrollback and logs.

    uv run --project backend python scripts/add_admins.py Bryce Todd Aiden
"""

import json
import subprocess
import sys
from pathlib import Path

import boto3

from bargolf.store import Store

REPO = Path(__file__).resolve().parents[1]


def tf_outputs() -> dict:
    out = subprocess.run(
        ["terraform", f"-chdir={REPO / 'infra'}", "output", "-json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {k: v["value"] for k, v in json.loads(out).items()}


def main(names: list[str]):
    if not names:
        sys.exit("usage: add_admins.py NAME [NAME ...]")
    outputs = tf_outputs()
    store = Store(
        outputs["table_name"], boto3.Session(profile_name="cytben", region_name="us-east-1")
    )
    _, players, _, _ = store.scan_all()
    existing = {p["name"].lower(): p for p in players}
    for name in names:
        if name.lower() in existing:
            print(f"{name}: already exists")
            continue
        existing[name.lower()] = store.add_player(name, is_admin=True)
        print(f"{name}: created")

    base = outputs["url"].rstrip("/")
    admins = [p for p in existing.values() if p["is_admin"]]
    links = REPO / "links"
    links.mkdir(exist_ok=True)
    path = links / "admins.txt"
    path.write_text("".join(f"{p['name']}: {base}/join/{p['token']}\n" for p in admins))
    path.chmod(0o600)
    print(f"Admin links written to {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
