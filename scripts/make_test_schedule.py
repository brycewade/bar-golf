"""Write config/holes-test.json (git-ignored) for a rehearsal.

Hole times become relative to when an admin starts the round (minutes per hole). With
--address or --center, the 18 bars are moved, keeping their layout but shrunk by --scale,
so GPS, walk times and "Find me" can be tested wherever you are.

    uv run --project backend python scripts/make_test_schedule.py --minutes 5
    uv run --project backend python scripts/make_test_schedule.py --address "123 Main St, Town, IA"
"""

import argparse
import json
import math
from pathlib import Path

import boto3

REPO = Path(__file__).resolve().parents[1]


def geocode(address: str) -> tuple[float, float]:
    geo = boto3.Session(profile_name="cytben", region_name="us-east-1").client("geo-places")
    item = geo.geocode(QueryText=address, MaxResults=1)["ResultItems"][0]
    lon, lat = item["Position"]
    print(f"Geocoded to {item['Title']}")
    return lat, lon


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=5, help="minutes per hole")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--address", help="move the course here (geocoded with Amazon Location)")
    where.add_argument("--center", help="move the course here: LAT,LON")
    ap.add_argument("--scale", type=float, default=0.25, help="shrink the course layout")
    args = ap.parse_args()

    sched = json.loads((REPO / "config" / "holes.json").read_text())
    sched["test"] = {"minutesPerHole": args.minutes}
    sched["name"] = f"TEST: {sched['name']}"

    center = None
    if args.address:
        center = geocode(args.address)
    elif args.center:
        center = tuple(float(x) for x in args.center.split(","))
    if center:
        holes = sched["holes"]
        clat = sum(h["latitude"] for h in holes) / len(holes)
        clon = sum(h["longitude"] for h in holes) / len(holes)
        # longitude degrees shrink with latitude; rescale so distances stay proportional
        k = math.cos(math.radians(clat)) / math.cos(math.radians(center[0]))
        for h in holes:
            h["latitude"] = round(center[0] + (h["latitude"] - clat) * args.scale, 6)
            h["longitude"] = round(center[1] + (h["longitude"] - clon) * args.scale * k, 6)
            h["address"] = f"(test location) {h['address']}"

    out = REPO / "config" / "holes-test.json"
    out.write_text(json.dumps(sched, indent=2) + "\n")
    print(f"Wrote {out} ({args.minutes:g} min per hole{', moved' if center else ''})")


if __name__ == "__main__":
    main()
