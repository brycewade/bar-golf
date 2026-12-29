"""Scoring, locking and leaderboard rules. Pure functions: no AWS, no I/O."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

HOLES = 18
BASE = 1  # every hole starts at +1
POINTS = {"beers": -1, "shots": -2, "waters": 1, "food": 1}
FIELDS = tuple(POINTS)
MEAL_FREE = ("waters", "food")  # no penalty for these at a meal stop, so they aren't recorded
# A lost ball (puke) wipes the hole back to +1. A player who leaves that hole still over even
# (0) is disqualified.
LOST = "lost"


@dataclass
class EventState:
    current_hole: int = 0  # 0 = not started; holes 1..current_hole have started
    started: dict[int, datetime] = field(default_factory=dict)  # hole -> start time
    finished_at: datetime | None = None
    version: int = 0  # optimistic-concurrency counter for the stored item


def hole_score(record: dict | None) -> int:
    """A hole with no recorded score counts as the base +1."""
    if record is None:
        return BASE
    return BASE + sum(POINTS[f] * int(record.get(f, 0)) for f in FIELDS)


def closed_at(hole: int, event: EventState) -> datetime | None:
    """When play moved off this hole, or None if it is still being played."""
    if hole < event.current_hole:
        return event.started.get(hole + 1)
    if hole == event.current_hole and event.finished_at:
        return event.finished_at
    return None


def can_edit(hole: int, event: EventState, now: datetime, lock_minutes: int, admin: bool) -> bool:
    """Holes not yet started are never editable; closed holes lock for players only."""
    if not 1 <= hole <= event.current_hole:
        return False
    if admin:
        return True
    closed = closed_at(hole, event)
    return closed is None or now < closed + timedelta(minutes=lock_minutes)


def player_row(records: dict[int, dict], event: EventState) -> dict:
    """Score and status for one player. records maps hole number -> recorded counts."""
    recorded = sorted(h for h in records if 1 <= h <= HOLES)
    last = recorded[-1] if recorded else 0
    current = event.current_hole

    if current == 0:
        return {"score": 0, "thru": 0, "status": "ready", "last_hole": 0}

    if event.finished_at:
        if HOLES in records:
            through, status = HOLES, "finished"
        else:
            # DNF: scored through the last hole they recorded; holes after it are DNF.
            through, status = last, "dnf"
    else:
        through = current
        # Pending DNF: nothing recorded for the previous hole or the current one.
        # A player who has checked in at the current hole is clearly still playing.
        missing_recent = current >= 2 and (current - 1) not in records and current not in records
        status = "pending_dnf" if missing_recent else "playing"

    score = sum(hole_score(records.get(h)) for h in range(1, through + 1))
    row = {"score": score, "thru": through, "status": status, "last_hole": last}
    dq = disqualified_on(records, event)
    if dq:
        row |= {"status": "dq", "dq_hole": dq}
    return row


def disqualified_on(records: dict[int, dict], event: EventState) -> int | None:
    """The first hole the player lost their ball on and left still over even, if any."""
    for h in sorted(records):
        rec = records[h]
        if rec.get(LOST) and closed_at(h, event) and hole_score(rec) > 0:
            return h
    return None


def leaderboard(players: list[dict], records: dict[str, dict[int, dict]], event: EventState):
    """Rank players by score (lowest wins, ties share a rank). DQ, DNF and pending DNF go
    last, unranked."""
    rows = []
    for p in players:
        row = {
            "player_id": p["id"],
            "name": p["name"],
            **player_row(records.get(p["id"], {}), event),
        }
        rows.append(row)

    def out(r):
        return r["status"] in ("dq", "dnf", "pending_dnf")

    rows.sort(key=lambda r: (out(r), r["score"], r["name"].lower()))
    rank, prev = 0, None
    for i, r in enumerate(rows):
        if out(r):
            r["rank"] = None
            continue
        if r["score"] != prev:
            rank, prev = i + 1, r["score"]
        r["rank"] = rank
    return rows
