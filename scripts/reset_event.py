"""Wipe rehearsal data before the real event.

Deletes the round state, every score, every group message, any bar swaps, and every non-admin player
(and their links). Admins keep their links, but their last-seen time and location are
cleared, any "checked on you" note is removed, and sharing is turned off. The spectator
link is kept. --keep NAME keeps a non-admin player (and their link) the same way.

    uv run --project backend python scripts/reset_event.py [--keep NAME ...]
"""

import argparse
import json
import subprocess
from pathlib import Path

import boto3

REPO = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="append", default=[], metavar="NAME")
    keep = {n.casefold() for n in ap.parse_args().keep}
    out = subprocess.run(
        ["terraform", f"-chdir={REPO / 'infra'}", "output", "-raw", "table_name"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    table = (
        boto3.Session(profile_name="cytben", region_name="us-east-1")
        .resource("dynamodb")
        .Table(out)
    )

    items, kwargs = [], {}
    while True:
        page = table.scan(**kwargs)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    profiles = {i["pk"]: i for i in items if i["sk"] == "PROFILE"}
    admin_pks = {pk for pk, p in profiles.items() if p.get("is_admin")}
    kept_players = {
        pk for pk, p in profiles.items() if pk not in admin_pks and p["name"].casefold() in keep
    }
    missing = keep - {profiles[pk]["name"].casefold() for pk in kept_players | admin_pks}
    if missing:
        raise SystemExit(f"No player named {', '.join(sorted(missing))}.")
    kept_pks = admin_pks | kept_players
    kept_ids = {pk.removeprefix("PLAYER#") for pk in kept_pks}

    def is_rehearsal_data(i: dict) -> bool:
        pk, sk = i["pk"], i["sk"]
        if pk in ("EVENT", "MSG", "COURSE") or sk.startswith("HOLE#"):
            return True  # round state, messages, bar swaps, every score
        if sk == "PROFILE":
            return pk not in kept_pks  # non-admin players
        if pk.startswith("TOKEN#") and i.get("kind") == "player":
            return i["player_id"] not in kept_ids  # their sign-in links
        return False

    doomed = [i for i in items if is_rehearsal_data(i)]

    players = sorted(p["name"] for pk, p in profiles.items() if pk not in kept_pks)
    admins = sorted(profiles[pk]["name"] for pk in admin_pks)
    holes = sum(1 for i in doomed if i["sk"].startswith("HOLE#"))
    msgs = sum(1 for i in doomed if i["pk"] == "MSG")
    print(f"Table {out}:")
    print(f"  delete {len(players)} players: {', '.join(players) or '-'}")
    swaps = sum(1 for i in doomed if i["pk"] == "COURSE")
    print(f"  delete {holes} hole scores, {msgs} messages, and the round state")
    if swaps:
        print("  undo bar swaps (back to the planned course)")
    print(f"  keep admins: {', '.join(admins)} (clear last seen and location)")
    if kept_players:
        names = ", ".join(sorted(profiles[pk]["name"] for pk in kept_players))
        print(f"  keep players: {names} (clear last seen and location)")
    if input('Type "reset" to continue: ').strip() != "reset":
        print("Cancelled.")
        return

    with table.batch_writer() as batch:
        for i in doomed:
            batch.delete_item(Key={"pk": i["pk"], "sk": i["sk"]})
    for pk in kept_pks:
        table.update_item(
            Key={"pk": pk, "sk": "PROFILE"},
            UpdateExpression="SET share_location = :f REMOVE #loc, last_seen, looked_up",
            ExpressionAttributeNames={"#loc": "location"},
            ExpressionAttributeValues={":f": False},
        )
    print(json.dumps({"deleted": len(doomed), "kept": len(kept_pks)}))


if __name__ == "__main__":
    main()
