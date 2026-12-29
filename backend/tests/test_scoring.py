from datetime import UTC, datetime, timedelta

from bargolf.scoring import EventState, can_edit, hole_score, leaderboard

T0 = datetime(2026, 12, 30, 17, 0, tzinfo=UTC)


def rec(beers=0, shots=0, waters=0, food=0):
    return {"beers": beers, "shots": shots, "waters": waters, "food": food}


def event_at(hole, finished=False):
    started = {h: T0 + timedelta(minutes=40 * (h - 1)) for h in range(1, hole + 1)}
    fin = started[hole] + timedelta(minutes=40) if finished else None
    return EventState(current_hole=hole, started=started, finished_at=fin)


def test_hole_score_rules():
    assert hole_score(None) == 1  # unrecorded hole
    assert hole_score(rec()) == 1  # checked in, nothing consumed
    assert hole_score(rec(beers=2, shots=1)) == 1 - 2 - 2
    assert hole_score(rec(waters=1, food=1)) == 3
    assert hole_score(rec(beers=10)) == -9  # no floor


def players(*names):
    return [{"id": n, "name": n} for n in names]


def test_late_starter_gets_plus_one_for_missed_holes():
    ev = event_at(4)
    rows = leaderboard(players("late"), {"late": {3: rec(beers=1), 4: rec(beers=1)}}, ev)
    # holes 1-2 missed (+1 each), holes 3-4 scored 0 each
    assert rows[0]["score"] == 2
    assert rows[0]["status"] == "playing"


def test_pending_dnf_ranked_last_until_they_check_in():
    ev = event_at(5)
    recs = {
        "a": {h: rec(beers=1) for h in range(1, 6)},  # 0
        "gone": {h: rec(beers=3) for h in range(1, 4)},  # stopped after 3
    }
    rows = leaderboard(players("a", "gone"), recs, ev)
    by = {r["player_id"]: r for r in rows}
    assert by["gone"]["status"] == "pending_dnf"
    assert by["gone"]["rank"] is None
    assert rows[-1]["player_id"] == "gone"
    # checking in at the current hole clears the pending flag; the missed hole 4 is +1
    recs["gone"][5] = rec()
    by = {r["player_id"]: r for r in leaderboard(players("a", "gone"), recs, ev)}
    assert by["gone"]["status"] == "playing"
    assert by["gone"]["score"] == 3 * (1 - 3) + 1 + 1


def test_dnf_after_finish_scores_through_last_recorded_hole():
    ev = event_at(18, finished=True)
    recs = {
        "done": {h: rec() for h in range(1, 19)},
        "quit": {h: rec(beers=2) for h in range(1, 14)},
    }
    by = {r["player_id"]: r for r in leaderboard(players("done", "quit"), recs, ev)}
    assert by["done"] == by["done"] | {"status": "finished", "score": 18, "rank": 1}
    assert by["quit"]["status"] == "dnf"
    assert by["quit"]["last_hole"] == 13
    assert by["quit"]["score"] == 13 * -1
    assert by["quit"]["rank"] is None


def test_ties_share_rank():
    ev = event_at(1)
    recs = {"a": {1: rec(beers=1)}, "b": {1: rec(beers=1)}, "c": {1: rec()}}
    ranks = [(r["player_id"], r["rank"]) for r in leaderboard(players("c", "b", "a"), recs, ev)]
    assert ranks == [("a", 1), ("b", 1), ("c", 3)]


def test_locking():
    ev = event_at(3)
    moved_on = ev.started[3]
    assert can_edit(3, ev, moved_on, 10, admin=False)
    assert can_edit(2, ev, moved_on + timedelta(minutes=9), 10, admin=False)
    assert not can_edit(2, ev, moved_on + timedelta(minutes=10), 10, admin=False)
    assert can_edit(2, ev, moved_on + timedelta(hours=5), 10, admin=True)
    assert not can_edit(4, ev, moved_on, 10, admin=True)  # not started yet
    assert not can_edit(1, EventState(), T0, 10, admin=True)


def test_lost_ball_disqualifies_if_still_over_even_when_the_hole_closes():
    lost = {**rec(), "lost": 1}  # back to +1 after losing the ball
    recovered = {**rec(beers=1), "lost": 1}  # then finished a beer: even
    recs = {
        "a": {1: rec(beers=1), 2: rec(beers=1)},
        "sick": {1: rec(beers=1), 2: lost},
        "ok": {1: rec(beers=1), 2: recovered},
    }
    # still on hole 2: a warning, not a DQ yet
    by = {r["player_id"]: r for r in leaderboard(players("a", "sick", "ok"), recs, event_at(2))}
    assert by["sick"]["status"] == "playing"
    # the round moves on: sick is out, ok is fine
    rows = leaderboard(players("a", "sick", "ok"), recs, event_at(3))
    by = {r["player_id"]: r for r in rows}
    assert by["sick"]["status"] == "dq" and by["sick"]["dq_hole"] == 2
    assert by["sick"]["rank"] is None and rows[-1]["player_id"] == "sick"
    assert by["ok"]["status"] == "playing" and by["ok"]["rank"] is not None
    # a lost ball on the last hole counts once the round is finished
    recs["ok"][18] = lost
    assert (
        leaderboard(players("ok"), {"ok": recs["ok"]}, event_at(18, finished=True))[0]["status"]
        == "dq"
    )
