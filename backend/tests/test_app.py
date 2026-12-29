import json
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("TABLE_NAME", "bar-golf-test")
    monkeypatch.setenv("HOLES_FILE", str(REPO / "config" / "holes.json"))
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="bar-golf-test",
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        from bargolf import app

        app.store.cache_clear()
        yield app


def call(app, method, path, token=None, body=None):
    headers = {"Host": "bargolf.example.test"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = app.handler(
        {
            "httpMethod": method,
            "path": path,
            "headers": headers,
            "body": json.dumps(body) if body else None,
        },
        None,
    )
    return resp["statusCode"], json.loads(resp["body"])


def token_of(link):
    return link.rsplit("/", 1)[1]


@pytest.fixture
def admin(env):
    p = env.store().add_player("Bryce", is_admin=True)
    return p["token"]


def test_requires_sign_in(env):
    assert call(env, "GET", "/api/state")[0] == 401
    assert call(env, "GET", "/api/state", token="nope")[0] == 401


def test_full_flow(env, admin):
    app = env
    status, new = call(app, "POST", "/api/admin/players", admin, {"name": "  Todd  "})
    assert status == 200 and new["name"] == "Todd"
    assert new["link"].startswith("https://bargolf.example.test/join/")
    todd = token_of(new["link"])

    # players can't score before the round starts, or act as admins
    assert call(app, "POST", "/api/scores", todd, {"hole": 1})[0] == 423
    assert (
        call(app, "POST", "/api/admin/event", todd, {"action": "start", "from_hole": 0})[0] == 403
    )

    assert (
        call(app, "POST", "/api/admin/event", admin, {"action": "start", "from_hole": 0})[0] == 200
    )
    # a double tap of "start" is rejected instead of skipping ahead
    assert (
        call(app, "POST", "/api/admin/event", admin, {"action": "start", "from_hole": 0})[0] == 409
    )

    for body in (
        {"hole": 1},
        {"hole": 1, "field": "beers", "delta": 1},
        {"hole": 1, "field": "shots", "delta": 1},
    ):
        assert call(app, "POST", "/api/scores", todd, body)[0] == 200
    status, state = call(app, "GET", "/api/state", todd)
    row = next(r for r in state["players"] if r["name"] == "Todd")
    assert row["score"] == 1 - 1 - 2
    assert row["holes"]["1"]["score"] == -2
    assert state["me"]["is_admin"] is False

    # can't go below zero; can't edit someone else
    assert (
        call(app, "POST", "/api/scores", todd, {"hole": 1, "field": "food", "delta": -1})[0] == 409
    )
    bryce_id = next(r["player_id"] for r in state["players"] if r["name"] == "Bryce")
    assert call(app, "POST", "/api/scores", todd, {"player_id": bryce_id, "hole": 1})[0] == 403

    # admin correction is flagged
    todd_id = row["player_id"]
    body = {"player_id": todd_id, "hole": 1, "field": "beers", "delta": -1}
    status, state = call(app, "POST", "/api/scores", admin, body)
    row = next(r for r in state["players"] if r["name"] == "Todd")
    assert row["holes"]["1"]["admin_edited"] is True and row["score"] == -1


def test_viewer_is_read_only(env, admin):
    status, data = call(env, "GET", "/api/admin/players", admin)
    viewer = token_of(data["viewer_link"])
    assert data["viewer_link"] == call(env, "GET", "/api/admin/players", admin)[1]["viewer_link"]
    status, state = call(env, "GET", "/api/state", viewer)
    assert status == 200 and state["me"] is None
    assert call(env, "POST", "/api/scores", viewer, {"hole": 1})[0] == 403

    new = call(env, "POST", "/api/admin/viewer-link/reset", admin)[1]["viewer_link"]
    assert new != data["viewer_link"]
    assert call(env, "GET", "/api/state", viewer)[0] == 401


def test_reset_link_revokes_old(env, admin):
    p = call(env, "POST", "/api/admin/players", admin, {"name": "Aiden"})[1]
    old = token_of(p["link"])
    new = token_of(call(env, "POST", f"/api/admin/players/{p['id']}/reset-link", admin)[1]["link"])
    assert call(env, "GET", "/api/state", old)[0] == 401
    assert call(env, "GET", "/api/state", new)[0] == 200


def test_round_progression_and_back(env, admin):
    def act(action, frm):
        return call(env, "POST", "/api/admin/event", admin, {"action": action, "from_hole": frm})

    act("start", 0)
    for h in range(1, 18):
        assert act("advance", h)[0] == 200
    assert act("advance", 18)[0] == 400
    status, state = act("finish", 18)
    assert state["event"]["finished_at"]
    assert act("back", 18)[1]["event"]["finished_at"] is None
    assert act("back", 18)[1]["event"]["current_hole"] == 17


def test_static_fallback_and_traversal(env):
    resp = env.handler({"httpMethod": "GET", "path": "/../../etc/passwd.txt"}, None)
    assert resp["statusCode"] == 404
    resp = env.handler({"httpMethod": "GET", "path": "/missing.js"}, None)
    assert resp["statusCode"] == 404
    assert resp["headers"]["Referrer-Policy"] == "no-referrer"


def test_last_seen_and_opt_in_location(env, admin):
    p = call(env, "POST", "/api/admin/players", admin, {"name": "Sally"})[1]
    sally = token_of(p["link"])

    def roster_entry():
        return call(env, "POST", f"/api/admin/players/{p['id']}/find", admin)[1]

    roster = call(env, "GET", "/api/admin/players", admin)[1]["players"]
    assert all("location" not in x and "last_seen" not in x for x in roster)

    assert roster_entry()["last_seen"] is None
    call(env, "GET", "/api/state", sally)
    assert roster_entry()["last_seen"]

    near_joes = {"latitude": 41.66100, "longitude": -91.53380, "accuracy": 12}
    # not opted in: refused, nothing stored
    assert call(env, "POST", "/api/location", sally, near_joes)[0] == 409
    status, state = call(env, "PUT", "/api/me/sharing", sally, {"enabled": True})
    assert state["me"]["share_location"] is True

    def lookup_result():
        return call(env, "GET", "/api/state", sally)[1]["me"]["looked_up"]["result"]

    roster_entry()
    assert lookup_result() == "out_of_bounds"  # opted in, nothing sent yet
    assert call(env, "POST", "/api/location", sally, near_joes)[1] == {"stored": True}
    roster_entry()
    assert lookup_result() == "shared"
    loc = roster_entry()["location"]
    assert loc["near_hole"] == 12 and loc["near_name"] == "Joe's Place" and loc["dist_m"] < 30

    # outside the half-mile course area: dropped, previous point kept untouched
    far = {"latitude": 41.70, "longitude": -91.60, "accuracy": 10}
    assert call(env, "POST", "/api/location", sally, far)[1]["stored"] is False
    assert roster_entry()["location"]["near_hole"] == 12

    # opting out deletes the stored location
    call(env, "PUT", "/api/me/sharing", sally, {"enabled": False})
    assert roster_entry()["location"] is None
    assert roster_entry()["share_location"] is False

    # players can't look anyone up; the looked-up player is told who checked
    assert call(env, "POST", f"/api/admin/players/{p['id']}/find", sally)[0] == 403
    assert call(env, "GET", "/api/state", sally)[1]["me"]["looked_up"]["by"] == "Bryce"
    assert lookup_result() == "sharing_off"


def test_group_messages(env, admin):
    p = call(env, "POST", "/api/admin/players", admin, {"name": "Todd"})[1]
    todd = token_of(p["link"])
    assert call(env, "POST", "/api/admin/messages", todd, {"text": "hi"})[0] == 403
    assert call(env, "POST", "/api/admin/messages", admin, {"text": "  "})[0] == 400

    call(env, "POST", "/api/admin/messages", admin, {"text": "Has anyone seen Sally?"})
    msgs = call(env, "GET", "/api/state", todd)[1]["messages"]
    assert [(m["text"], m["author"]) for m in msgs] == [("Has anyone seen Sally?", "Bryce")]

    viewer = token_of(call(env, "GET", "/api/admin/players", admin)[1]["viewer_link"])
    assert call(env, "GET", "/api/state", viewer)[1]["messages"] == []

    call(env, "POST", "/api/admin/messages/delete", admin, {"id": msgs[0]["id"]})
    assert call(env, "GET", "/api/state", todd)[1]["messages"] == []


def test_swap_a_bar(env, admin, monkeypatch):
    p = call(env, "POST", "/api/admin/players", admin, {"name": "Todd"})[1]
    todd = token_of(p["link"])

    def hole(n):
        return call(env, "GET", "/api/state", todd)[1]["schedule"]["holes"][n - 1]

    planned = hole(7)
    assert planned["name"] == "Vue Rooftop" and planned["startTimeLocal"] == "16:30"
    swap = "/api/admin/holes/7/swap"
    assert call(env, "POST", swap, todd, {"alternate": "Deadwood Tavern"})[0] == 403
    assert call(env, "POST", swap, admin, {"alternate": "Nope"})[0] == 400
    assert call(env, "POST", swap, admin, {})[0] == 400

    # a backup bar: everyone sees the new bar and gets a message
    status, state = call(env, "POST", swap, admin, {"alternate": "Deadwood Tavern"})
    assert status == 200
    h = state["schedule"]["holes"][6]
    assert h["name"] == "Deadwood Tavern" and h["swapped_from"] == "Vue Rooftop"
    assert h["startTimeLocal"] == "16:30" and "note" not in h
    moved = "Hole 7 moved: Vue Rooftop → Deadwood Tavern (6 S Dubuque St)."
    assert state["messages"][0]["text"] == moved
    assert call(env, "POST", swap, admin, {"alternate": "Deadwood Tavern"})[0] == 400  # no-op

    # new times have to stay in order: after hole 6 (16:00), before hole 8 (17:05)
    bad = call(env, "POST", swap, admin, {"startTimeLocal": "17:30"})
    assert bad[0] == 400 and "after hole 6 (4:00 PM) and before hole 8 (5:05 PM)" in bad[1]["error"]
    assert call(env, "POST", swap, admin, {"startTimeLocal": "4:40"})[0] == 400
    status, state = call(env, "POST", swap, admin, {"startTimeLocal": "16:40"})
    assert hole(7)["startTimeLocal"] == "16:40" and hole(7)["name"] == "Deadwood Tavern"
    assert state["messages"][0]["text"] == "Hole 7 (Deadwood Tavern) now starts at 4:40 PM."
    # hole 18 can move but must stay before the 01:15 finish
    last = "/api/admin/holes/18/swap"
    assert call(env, "POST", last, admin, {"startTimeLocal": "01:00"})[0] == 200
    assert call(env, "POST", last, admin, {"startTimeLocal": "01:30"})[0] == 400

    # somewhere else: look the bar up by name, then swap with what was found
    pop_up = {"name": "Pop-up Bar", "address": "1 Main St, Iowa City, IA"}
    monkeypatch.setattr(
        env, "find_place", lambda q: {**pop_up, "latitude": 41.66, "longitude": -91.53}
    )
    found = call(env, "POST", "/api/admin/lookup", admin, {"query": "pop up"})[1]
    assert found["name"] == "Pop-up Bar" and found["near"]["dist_m"] < 1000
    body = {k: found[k] for k in ("name", "address", "latitude", "longitude")}
    state = call(env, "POST", swap, admin, body)[1]
    assert state["messages"][0]["text"] == "Hole 7 moved: Deadwood Tavern → Pop-up Bar (1 Main St)."
    assert hole(7)["swapped_from"] == "Vue Rooftop" and hole(7)["startTimeLocal"] == "16:40"
    far = {**body, "latitude": 41.9}
    assert call(env, "POST", swap, admin, far)[0] == 400
    monkeypatch.setattr(env, "find_place", lambda q: {**found, "latitude": 42.5})
    assert call(env, "POST", "/api/admin/lookup", admin, {"query": "x"})[0] == 400

    # Find me uses the swapped bar
    call(env, "PUT", "/api/me/sharing", todd, {"enabled": True})
    here = {"latitude": 41.66, "longitude": -91.53, "accuracy": 5}
    call(env, "POST", "/api/location", todd, here)
    loc = call(env, "POST", f"/api/admin/players/{p['id']}/find", admin)[1]["location"]
    assert loc["near_name"] == "Pop-up Bar"

    # undo puts the planned bar and time back
    state = call(env, "DELETE", swap, admin)[1]
    assert hole(7) == planned
    back = "Hole 7 is back at Vue Rooftop (328 S Clinton St), 4:30 PM."
    assert state["messages"][0]["text"] == back
    assert call(env, "DELETE", swap, admin)[0] == 400


def test_promote_to_admin(env, admin):
    p = call(env, "POST", "/api/admin/players", admin, {"name": "Sally"})[1]
    sally = token_of(p["link"])
    promote = f"/api/admin/players/{p['id']}/admin"
    assert call(env, "POST", promote, sally, {"is_admin": True})[0] == 403
    assert call(env, "POST", promote, admin, {"is_admin": "yes"})[0] == 400
    assert call(env, "POST", promote, admin, {"is_admin": True})[1] == {"ok": True}
    assert call(env, "GET", "/api/state", sally)[1]["me"]["is_admin"] is True
    assert call(env, "GET", "/api/admin/players", sally)[0] == 200  # admin pages work for her

    # she can step the original admin down, but nobody can demote themselves
    bryce = env.store().lookup_token(admin)["player"]
    assert (
        call(env, "POST", f"/api/admin/players/{bryce['id']}/admin", admin, {"is_admin": False})[0]
        == 400
    )
    assert (
        call(env, "POST", f"/api/admin/players/{bryce['id']}/admin", sally, {"is_admin": False})[0]
        == 200
    )
    assert call(env, "GET", "/api/admin/players", admin)[0] == 403
    assert call(env, "POST", "/api/admin/players/abc123/admin", sally, {"is_admin": True})[0] == 404


def test_ask_to_join_and_remove(env, admin):
    sally = token_of(call(env, "POST", "/api/admin/players", admin, {"name": "Sally"})[1]["link"])
    call(env, "POST", "/api/admin/messages", admin, {"text": "Meet at Big Grove"})

    # anyone can ask, with no sign-in; names already in use are refused
    assert call(env, "POST", "/api/join", None, {"name": "sally"})[0] == 409
    assert call(env, "POST", "/api/join", None, {"name": " "})[0] == 400
    status, body = call(env, "POST", "/api/join", None, {"name": "Bob"})
    assert status == 200
    bob = body["token"]

    # Bob waits: he can watch, but not score, see messages or show up on the board
    state = call(env, "GET", "/api/state", bob)[1]
    assert state["me"]["pending"] is True and state["messages"] == []
    assert "Bob" not in [r["name"] for r in state["players"]]
    assert call(env, "POST", "/api/scores", bob, {"hole": 1})[0] == 403
    assert call(env, "PUT", "/api/me/sharing", bob, {"enabled": True})[0] == 403

    # only course officials hear about it
    asked = "Bob has asked to join. Approve or deny on the Admin tab."
    assert call(env, "GET", "/api/state", admin)[1]["messages"][0]["text"] == asked
    assert [m["text"] for m in call(env, "GET", "/api/state", sally)[1]["messages"]] == [
        "Meet at Big Grove"
    ]
    roster = call(env, "GET", "/api/admin/players", admin)[1]["players"]
    bob_id = next(p["id"] for p in roster if p["name"] == "Bob" and p["pending"])

    approve = f"/api/admin/players/{bob_id}/approve"
    assert call(env, "POST", approve, sally)[0] == 403
    assert call(env, "POST", approve, admin)[1] == {"ok": True}
    assert call(env, "POST", approve, admin)[0] == 404  # not waiting any more
    state = call(env, "GET", "/api/state", bob)[1]
    assert state["me"]["pending"] is False and "Bob" in [r["name"] for r in state["players"]]
    assert asked not in [m["text"] for m in state["messages"]]  # request message cleaned up

    # remove Bob: his scores and link go too
    call(env, "POST", "/api/admin/event", admin, {"action": "start", "from_hole": 0})
    assert call(env, "POST", "/api/scores", bob, {"hole": 1})[0] == 200
    bryce = env.store().lookup_token(admin)["player"]
    assert call(env, "DELETE", f"/api/admin/players/{bryce['id']}", admin)[0] == 400  # not yourself
    assert call(env, "DELETE", f"/api/admin/players/{bob_id}", sally)[0] == 403
    assert call(env, "DELETE", f"/api/admin/players/{bob_id}", admin)[1] == {"ok": True}
    assert call(env, "GET", "/api/state", bob)[0] == 401
    assert call(env, "DELETE", f"/api/admin/players/{bob_id}", admin)[0] == 404
    _, _, records, _ = env.store().scan_all()
    assert bob_id not in records

    # denying a request is the same removal, and clears the request message
    eve = call(env, "POST", "/api/join", None, {"name": "Eve"})[1]["token"]
    eve_id = env.store().lookup_token(eve)["player"]["id"]
    assert call(env, "DELETE", f"/api/admin/players/{eve_id}", admin)[1] == {"ok": True}
    assert not any("Eve" in m["text"] for m in call(env, "GET", "/api/state", admin)[1]["messages"])

    # the waiting list is capped
    for i in range(env.MAX_PENDING):
        assert call(env, "POST", "/api/join", None, {"name": f"Guest {i}"})[0] == 200
    assert call(env, "POST", "/api/join", None, {"name": "One more"})[0] == 429


def test_lost_ball(env, admin):
    todd = token_of(call(env, "POST", "/api/admin/players", admin, {"name": "Todd"})[1]["link"])
    call(env, "POST", "/api/admin/event", admin, {"action": "start", "from_hole": 0})

    def score(field=None, delta=1, token=todd):
        body = {"hole": 1, **({"field": field, "delta": delta} if field else {})}
        return call(env, "POST", "/api/scores", token, body)

    def hole1():
        rows = call(env, "GET", "/api/state", admin)[1]["players"]
        return next(r for r in rows if r["name"] == "Todd")["holes"]["1"]

    score()
    score("beers")
    score("shots")
    assert hole1()["score"] == -2
    assert score("lost")[0] == 200
    h = hole1()
    assert h["score"] == 1 and h["lost"] == 1 and h["beers"] == h["shots"] == 0  # back to +1
    score("beers")
    assert hole1()["score"] == 0

    # undoing the lost ball clears the flag but doesn't bring the wiped drinks back
    assert score("lost", -1)[0] == 200
    assert hole1()["lost"] == 0 and hole1()["score"] == 0
    assert score("lost", -1)[0] == 409

    # leave the hole over even after losing the ball: DQ once the round moves on
    score("beers", -1)
    score("lost")
    call(env, "POST", "/api/admin/event", admin, {"action": "advance", "from_hole": 1})
    todd_row = next(
        r for r in call(env, "GET", "/api/state", admin)[1]["players"] if r["name"] == "Todd"
    )
    assert todd_row["status"] == "dq" and todd_row["dq_hole"] == 1 and todd_row["rank"] is None


def test_no_water_or_food_penalty_at_meal_stops(env, admin):
    call(env, "POST", "/api/admin/event", admin, {"action": "start", "from_hole": 0})

    def add(hole, field):
        return call(env, "POST", "/api/scores", admin, {"hole": hole, "field": field, "delta": 1})

    assert add(1, "waters")[0] == 400  # hole 1 is a meal stop
    assert add(1, "food")[0] == 400
    assert add(1, "beers")[0] == 200
    call(env, "POST", "/api/admin/event", admin, {"action": "advance", "from_hole": 1})
    assert add(2, "waters")[0] == 200  # not a meal stop


def test_ask_to_watch(env, admin):
    sally = token_of(call(env, "POST", "/api/admin/players", admin, {"name": "Sally"})[1]["link"])
    assert call(env, "POST", "/api/watch", None, {"name": ""})[0] == 400
    mom = call(env, "POST", "/api/watch", None, {"name": "Mom"})[1]["token"]

    # waiting: only a note, no leaderboard
    assert call(env, "GET", "/api/state", mom)[1].keys() == {"now", "waiting_to_watch"}
    assert call(env, "POST", "/api/scores", mom, {"hole": 1})[0] == 403
    asked = "Mom wants to follow the scores. Approve or deny on the Admin tab."
    assert call(env, "GET", "/api/state", admin)[1]["messages"][0]["text"] == asked
    assert call(env, "GET", "/api/state", sally)[1]["messages"] == []  # officials only
    reqs = call(env, "GET", "/api/admin/players", admin)[1]["watch_requests"]
    assert [r["name"] for r in reqs] == ["Mom"]

    approve = f"/api/admin/watchers/{reqs[0]['id']}/approve"
    assert call(env, "POST", approve, sally)[0] == 403
    assert call(env, "POST", approve, admin)[1] == {"ok": True}
    state = call(env, "GET", "/api/state", mom)[1]
    assert state["me"] is None and state["messages"] == [] and "players" in state  # spectator
    assert call(env, "GET", "/api/state", admin)[1]["messages"] == []  # request cleaned up
    assert call(env, "GET", "/api/admin/players", admin)[1]["watch_requests"] == []

    # resetting the spectator link revokes approved passes too
    call(env, "POST", "/api/admin/viewer-link/reset", admin)
    assert call(env, "GET", "/api/state", mom)[0] == 401

    # deny: the request and its message go away, and the phone is signed out
    eve = call(env, "POST", "/api/watch", None, {"name": "Eve"})[1]["token"]
    eve_id = call(env, "GET", "/api/admin/players", admin)[1]["watch_requests"][0]["id"]
    assert call(env, "DELETE", f"/api/admin/watchers/{eve_id}", admin)[1] == {"ok": True}
    assert call(env, "GET", "/api/state", eve)[0] == 401
    assert call(env, "GET", "/api/state", admin)[1]["messages"] == []
