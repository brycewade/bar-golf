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
