"""Lambda entry point behind an API Gateway REST API ({proxy+} with Lambda proxy integration).

/api/*   JSON API, authenticated with "Authorization: Bearer <token>"
else     the built React app (static files bundled into the Lambda package)
"""

import html
import json
import math
import os
import re
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

import boto3

from . import scoring
from .scoring import FIELDS, HOLES
from .store import Conflict, Store, now

PKG_DIR = Path(__file__).parent
STATIC_DIR = PKG_DIR / "static"
LOCK_MINUTES = int(os.environ.get("LOCK_MINUTES", "10"))
MAX_NAME = 40
MAX_MESSAGE = 280
MAX_PENDING = 10  # asking to join is open to anyone, so cap the waiting list
# Locations farther than this from every bar are never stored (half a mile).
GEOFENCE_M = 805
LAST_SEEN_EVERY = timedelta(seconds=30)  # don't write last_seen on every 10 s poll


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@cache
def store() -> Store:
    return Store(os.environ["TABLE_NAME"])


@cache
def schedule() -> dict:
    """The planned course, as bundled at build time."""
    path = os.environ.get("HOLES_FILE") or PKG_DIR / "holes.json"
    return json.loads(Path(path).read_text())


SWAP_FIELDS = ("name", "address", "latitude", "longitude", "startTimeLocal")


def course() -> dict:
    """The planned course with any admin swaps (bar and/or start time) applied."""
    base = schedule()
    swaps = store().get_swaps()
    if not swaps:
        return base
    holes = []
    for h in base["holes"]:
        s = swaps.get(h["hole"])
        if s:
            changed = {k: s[k] for k in SWAP_FIELDS if k in s}
            if "name" in changed:
                # The planned bar's notes and links don't describe the substitute.
                h = {k: v for k, v in h.items() if k not in ("note", "sourceUrl", "geocodeMatch")}
                changed["swapped_from"] = h["name"]
            changed["swapped_by"] = s.get("by")
            h = {**h, **changed}
        holes.append(h)
    return {**base, "holes": holes}


def handler(event, _context):
    path = event.get("path") or "/"
    if path.startswith("/api/"):
        return api(event, path)
    return static(path)


# ---- API -------------------------------------------------------------------

ROUTES = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile(f"^{pattern}$"), fn))
        return fn

    return deco


def api(event, path):
    method = event.get("httpMethod", "GET")
    try:
        for m, rx, fn in ROUTES:
            match = rx.match(path)
            if match and m == method:
                return _json(200, fn(Request(event), **match.groupdict()))
        raise HttpError(404, "not found")
    except HttpError as e:
        return _json(e.status, {"error": e.message})
    except Conflict:
        return _json(409, {"error": "That changed underneath you. Refresh and try again."})


class Request:
    def __init__(self, event):
        self.event = event
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        self.host = headers.get("host", "")
        auth = headers.get("authorization", "")
        self.token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
        self._auth = None

    @property
    def body(self) -> dict:
        try:
            data = json.loads(self.event.get("body") or "{}")
        except json.JSONDecodeError as e:
            raise HttpError(400, "invalid JSON") from e
        if not isinstance(data, dict):
            raise HttpError(400, "expected a JSON object")
        return data

    def auth(self) -> dict:
        if self._auth is None:
            self._auth = store().lookup_token(self.token)
            if not self._auth:
                raise HttpError(401, "Sign in with the link or QR code a course official gave you.")
        return self._auth

    def player(self) -> dict:
        a = self.auth()
        if a["kind"] != "player":
            raise HttpError(403, "This link is view-only.")
        if a["player"]["pending"]:
            raise HttpError(403, "A course official still has to let you in.")
        return a["player"]

    def admin(self) -> dict:
        p = self.player()
        if not p["is_admin"]:
            raise HttpError(403, "Course officials only.")
        return p

    def link(self, kind: str, token: str) -> str:
        return f"{os.environ.get('LINK_SCHEME', 'https')}://{self.host}/{kind}/{token}"


@route("GET", "/api/state")
def get_state(req: Request):
    auth = req.auth()
    if auth["kind"] == "watcher":
        # Asked to watch, not approved yet: nothing to see but the waiting note.
        return {"now": _iso(now()), "waiting_to_watch": auth["watcher"]["name"]}
    me = auth.get("player")
    if me:
        t = now()
        last = me["last_seen"] and datetime.fromisoformat(me["last_seen"])
        if not last or t - last >= LAST_SEEN_EVERY:
            store().touch(me["id"], t)
    return build_state(me)


def build_state(me: dict | None) -> dict:
    event, players, records, messages = store().scan_all()
    players = [p for p in players if not p["pending"]]
    rows = scoring.leaderboard(players, records, event)
    admins = {p["id"] for p in players if p["is_admin"]}
    for r in rows:
        recs = records.get(r["player_id"], {})
        r["is_admin"] = r["player_id"] in admins
        r["holes"] = {
            h: {**rec, "score": scoring.hole_score(rec)} for h, rec in sorted(recs.items())
        }
    locks = {}
    for h in range(1, event.current_hole + 1):
        closed = scoring.closed_at(h, event)
        if closed:
            locks[h] = _iso(closed + timedelta(minutes=LOCK_MINUTES))
    return {
        "me": (
            {k: me[k] for k in ("id", "name", "is_admin", "share_location", "looked_up", "pending")}
            if me
            else None
        ),
        # Group messages are for players only, not the public spectator link or people waiting
        # to be let in. Join requests go to admins only.
        "messages": [
            m
            for m in messages
            if me and not me["pending"] and (me["is_admin"] or not m["admins_only"])
        ][:10],
        "now": _iso(now()),
        "lock_minutes": LOCK_MINUTES,
        "event": {
            "current_hole": event.current_hole,
            "started": {h: _iso(t) for h, t in event.started.items()},
            "finished_at": _iso(event.finished_at) if event.finished_at else None,
            "locks": locks,
        },
        "schedule": course(),
        "players": rows,
    }


@route("POST", "/api/scores")
def post_score(req: Request):
    """Body: {player_id?, hole, field?, delta?}. No field = check in (record the hole as played).
    field "lost" is a lost ball: the hole goes back to +1."""
    me = req.player()
    body = req.body
    player_id = body.get("player_id") or me["id"]
    hole = _int(body.get("hole"), "hole")
    field = body.get("field")
    delta = _int(body.get("delta", 0), "delta")
    if field is not None and field not in (*FIELDS, scoring.LOST):
        raise HttpError(400, f"field must be one of {', '.join((*FIELDS, scoring.LOST))}")
    if field and delta not in (-1, 1):
        raise HttpError(400, "delta must be 1 or -1")

    acting_for_other = player_id != me["id"]
    if acting_for_other and not me["is_admin"]:
        msg = "You can only enter your own score. Ask a course official to fix others."
        raise HttpError(403, msg)
    if acting_for_other and not store().get_player(player_id):
        raise HttpError(404, "no such player")
    event = store().get_event()
    if not scoring.can_edit(hole, event, now(), LOCK_MINUTES, me["is_admin"]):
        raise HttpError(423, f"Hole {hole} is locked. Ask a course official to change it.")
    if (
        field in scoring.MEAL_FREE
        and delta > 0
        and course()["holes"][hole - 1].get("mealDurationMinutes")
    ):
        raise HttpError(400, "No water or food penalty at a meal stop.")

    try:
        store().adjust(player_id, hole, field, delta, by=me["id"], admin_edit=acting_for_other)
    except Conflict as e:
        raise HttpError(409, "Can't go below zero.") from e
    return build_state(me)


@route("DELETE", r"/api/scores/(?P<player_id>[a-f0-9]+)/(?P<hole>\d+)")
def delete_score(req: Request, player_id: str, hole: str):
    me = req.admin()
    store().clear_hole(player_id, int(hole))
    return build_state(me)


@route("POST", "/api/admin/event")
def post_event(req: Request):
    """Body: {action: start|advance|back|finish, from_hole}. from_hole stops double taps from
    moving the round twice."""
    me = req.admin()
    body = req.body
    action = body.get("action")
    from_hole = _int(body.get("from_hole"), "from_hole")
    event = store().get_event()
    if event.current_hole != from_hole:
        raise HttpError(409, f"The round is already on hole {event.current_hole}.")

    t = now()
    match action:
        case "start" if event.current_hole == 0:
            event.current_hole, event.started[1] = 1, t
        case "advance" if 1 <= event.current_hole < HOLES and not event.finished_at:
            event.current_hole += 1
            event.started[event.current_hole] = t
        case "finish" if event.current_hole == HOLES and not event.finished_at:
            event.finished_at = t
        case "back" if event.finished_at:
            event.finished_at = None
        case "back" if event.current_hole >= 1:
            event.started.pop(event.current_hole, None)
            event.current_hole -= 1
        case _:
            raise HttpError(400, f"Can't {action} from here.")
    store().save_event(event)
    return build_state(me)


@route("PUT", "/api/me/sharing")
def put_sharing(req: Request):
    """Body: {enabled}. Opt in or out of sharing location with admins. Opting out deletes the
    stored location."""
    me = req.player()
    enabled = req.body.get("enabled")
    if not isinstance(enabled, bool):
        raise HttpError(400, "enabled must be true or false")
    store().set_sharing(me["id"], enabled)
    return build_state(store().get_player(me["id"]))


@route("POST", "/api/location")
def post_location(req: Request):
    """Body: {latitude, longitude, accuracy}. Stored only if the player opted in and is within
    GEOFENCE_M of a bar; otherwise dropped without saving anything."""
    me = req.player()
    if not me["share_location"]:
        raise HttpError(409, "Location sharing is off.")
    body = req.body
    lat, lon = _num(body.get("latitude"), "latitude"), _num(body.get("longitude"), "longitude")
    accuracy = _num(body.get("accuracy", 0), "accuracy")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and accuracy >= 0):
        raise HttpError(400, "invalid coordinates")
    hole, dist = nearest_bar(lat, lon)
    if dist > GEOFENCE_M:
        return {"stored": False, "reason": "outside the course area"}
    t = now()
    loc = {
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "accuracy": round(accuracy),
        "at": _iso(t),
        "near_hole": hole,
        "dist_m": round(dist),
    }
    try:
        store().save_location(me["id"], loc, t)
    except Conflict as e:
        raise HttpError(409, "Location sharing is off.") from e
    return {"stored": True}


def nearest_bar(lat: float, lon: float) -> tuple[int, float]:
    return min(
        ((h["hole"], _meters(lat, lon, h["latitude"], h["longitude"])) for h in course()["holes"]),
        key=lambda x: x[1],
    )


def _meters(lat1, lon1, lat2, lon2) -> float:
    r = math.radians
    a = (
        math.sin(r(lat2 - lat1) / 2) ** 2
        + math.cos(r(lat1)) * math.cos(r(lat2)) * math.sin(r(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371000 * math.asin(math.sqrt(a))


@route("POST", "/api/admin/messages")
def admin_post_message(req: Request):
    me = req.admin()
    text = " ".join(str(req.body.get("text") or "").split())
    if not text or len(text) > MAX_MESSAGE:
        raise HttpError(400, f"Message must be 1-{MAX_MESSAGE} characters.")
    store().add_message(text, me["name"])
    return build_state(me)


@route("POST", "/api/admin/messages/delete")
def admin_delete_message(req: Request):
    me = req.admin()
    message_id = req.body.get("id")
    if not isinstance(message_id, str) or not message_id:
        raise HttpError(400, "id required")
    store().delete_message(message_id)
    return build_state(me)


@route("GET", "/api/admin/players")
def admin_players(req: Request):
    req.admin()
    _, players, _, _ = store().scan_all()
    return {
        "players": [
            {
                "id": p["id"],
                "name": p["name"],
                "is_admin": p["is_admin"],
                "pending": p["pending"],
                "link": req.link("join", p["token"]),
            }
            for p in players
        ],
        "viewer_link": req.link("view", store().viewer_token()),
        "watch_requests": [
            {"id": w["id"], "name": w["name"]} for w in store().watchers() if w["pending"]
        ],
    }


@route("POST", "/api/admin/players")
def admin_add_player(req: Request):
    req.admin()
    name = _name(req.body.get("name"))
    p = store().add_player(name)
    return {
        "id": p["id"],
        "name": p["name"],
        "is_admin": False,
        "link": req.link("join", p["token"]),
    }


@route("POST", "/api/join")
def ask_to_join(req: Request):
    """Body: {name}. Anyone can ask; they're a pending player (no scoring, no messages) until an
    admin approves them. The token goes straight to their phone, like a sign-in link."""
    name = _name(req.body.get("name"))
    _, players, _, _ = store().scan_all()
    taken = next((p["name"] for p in players if p["name"].casefold() == name.casefold()), None)
    if taken:
        raise HttpError(409, f"Someone is already playing as {taken}. Try adding a last initial.")
    if sum(p["pending"] for p in players) >= MAX_PENDING:
        raise HttpError(429, "Lots of people are waiting to join. Find a course official.")
    msg = store().add_message(
        f"{name} has asked to join. Approve or deny on the Admin tab.", name, admins_only=True
    )
    p = store().add_player(name, join_msg=msg["id"])
    return {"token": p["token"]}


@route("POST", "/api/watch")
def ask_to_watch(req: Request):
    """Body: {name}. Anyone can ask to follow the leaderboard; once an admin approves, their
    phone works like the spectator link. Until then it shows only a waiting note."""
    name = _name(req.body.get("name"))
    if sum(w["pending"] for w in store().watchers()) >= MAX_PENDING:
        raise HttpError(429, "Lots of people are waiting. Ask someone for the spectator link.")
    msg = store().add_message(
        f"{name} wants to follow the scores. Approve or deny on the Admin tab.",
        name,
        admins_only=True,
    )
    return {"token": store().add_watcher(name, msg["id"])["token"]}


@route("POST", r"/api/admin/watchers/(?P<watch_id>[a-f0-9]+)/approve")
def admin_approve_watcher(req: Request, watch_id: str):
    req.admin()
    w = store().get_watcher(watch_id)
    if not w or not w["pending"]:
        raise HttpError(404, "No one is waiting with that id.")
    store().approve_watcher(watch_id)
    store().delete_message(w["join_msg"])
    return {"ok": True}


@route("DELETE", r"/api/admin/watchers/(?P<watch_id>[a-f0-9]+)")
def admin_deny_watcher(req: Request, watch_id: str):
    req.admin()
    w = store().get_watcher(watch_id)
    if not w:
        raise HttpError(404, "No one is waiting with that id.")
    store().remove_watcher(w)
    if w["join_msg"]:
        store().delete_message(w["join_msg"])
    return {"ok": True}


@route("POST", r"/api/admin/players/(?P<player_id>[a-f0-9]+)/approve")
def admin_approve(req: Request, player_id: str):
    req.admin()
    p = store().get_player(player_id)
    if not p or not p["pending"]:
        raise HttpError(404, "No one is waiting with that id.")
    store().approve_player(player_id)
    store().delete_message(p["join_msg"])
    return {"ok": True}


@route("DELETE", r"/api/admin/players/(?P<player_id>[a-f0-9]+)")
def admin_remove(req: Request, player_id: str):
    """Remove a player (or deny a join request): profile, scores and link all go."""
    me = req.admin()
    if player_id == me["id"]:
        raise HttpError(400, "Another course official has to remove you.")
    p = store().get_player(player_id)
    if not p:
        raise HttpError(404, "no such player")
    store().remove_player(p)
    if p["join_msg"]:
        store().delete_message(p["join_msg"])
    return {"ok": True}


@route("POST", r"/api/admin/players/(?P<player_id>[a-f0-9]+)/find")
def admin_find(req: Request, player_id: str):
    """Last seen and (if they opted in) last location for one player. Never part of the roster:
    an admin has to look someone up on purpose, and the player is told who checked."""
    me = req.admin()
    p = store().get_player(player_id)
    if not p:
        raise HttpError(404, "no such player")
    loc = p["location"]
    if p["id"] != me["id"]:
        if loc:
            result = "shared"
        elif p["share_location"]:
            result = "out_of_bounds"  # opted in, but no spot within the course area
        else:
            result = "sharing_off"
        store().record_lookup(p["id"], me["name"], now(), result)
    if loc:
        names = {h["hole"]: h["name"] for h in course()["holes"]}
        loc = {**loc, "near_name": names.get(loc["near_hole"])}
    return {
        "id": p["id"],
        "name": p["name"],
        "last_seen": p["last_seen"],
        "share_location": p["share_location"],
        "location": loc,
    }


@route("PATCH", r"/api/admin/players/(?P<player_id>[a-f0-9]+)")
def admin_rename(req: Request, player_id: str):
    req.admin()
    store().rename_player(player_id, _name(req.body.get("name")))
    return {"ok": True}


@route("POST", r"/api/admin/players/(?P<player_id>[a-f0-9]+)/admin")
def admin_set_admin(req: Request, player_id: str):
    """Body: {is_admin}. Promote a player (an admin had to head home) or step one down. You
    can't demote yourself, so there's always at least one admin."""
    me = req.admin()
    flag = req.body.get("is_admin")
    if not isinstance(flag, bool):
        raise HttpError(400, "is_admin must be true or false")
    if player_id == me["id"] and not flag:
        raise HttpError(400, "Another course official has to remove you.")
    if not store().get_player(player_id):
        raise HttpError(404, "no such player")
    store().set_admin(player_id, flag)
    return {"ok": True}


@route("POST", r"/api/admin/players/(?P<player_id>[a-f0-9]+)/reset-link")
def admin_reset_link(req: Request, player_id: str):
    req.admin()
    return {"link": req.link("join", store().reset_player_link(player_id))}


@route("POST", "/api/admin/viewer-link/reset")
def admin_reset_viewer(req: Request):
    req.admin()
    return {"viewer_link": req.link("view", store().viewer_token(reset=True))}


# ---- swapping a bar mid-round ---------------------------------------------------

# A substitute has to be near the course; this also catches a geocoder match in the wrong town.
MAX_FROM_COURSE_M = 5000
MAX_ADDRESS = 160
TIME_RX = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@cache
def _geo():
    return boto3.client("geo-places")


def find_place(text: str) -> dict | None:
    """Best match for a bar name (or an address) near the course, or None. The result is
    stored, so IntendedUse=Storage."""
    holes = schedule()["holes"]
    lat = sum(h["latitude"] for h in holes) / len(holes)
    lon = sum(h["longitude"] for h in holes) / len(holes)
    resp = _geo().search_text(
        QueryText=text, MaxResults=1, BiasPosition=[lon, lat], IntendedUse="Storage"
    )
    items = resp.get("ResultItems")
    if not items:
        return None
    it = items[0]
    name = re.sub(r"'S\b", "'s", html.unescape(it.get("Title") or text))  # "Sam&#X27;S Pizza"
    label = re.sub(r"'S\b", "'s", html.unescape(it.get("Address", {}).get("Label") or name))
    address = label.removeprefix(f"{name}, ").removesuffix(", United States")
    return {
        # An address match has the address as its title; name it after the street.
        "name": name[:60] if name != label else _street(address),
        "address": address,
        "latitude": round(it["Position"][1], 5),
        "longitude": round(it["Position"][0], 5),
    }


def _near_course(lat: float, lon: float) -> tuple[dict, float]:
    """Closest planned bar and the distance to it."""
    return min(
        ((h, _meters(lat, lon, h["latitude"], h["longitude"])) for h in schedule()["holes"]),
        key=lambda x: x[1],
    )


@route("POST", "/api/admin/lookup")
def admin_lookup(req: Request):
    """Find a substitute bar by name so the admin can check it before swapping."""
    req.admin()
    text = " ".join(str(req.body.get("query") or "").split())
    if not text or len(text) > MAX_ADDRESS:
        raise HttpError(400, f"Search must be 1-{MAX_ADDRESS} characters.")
    try:
        found = find_place(text)
    except Exception as e:  # any lookup failure: let the admin retry or pick a backup
        raise HttpError(502, "Lookup failed. Try again, or pick a backup bar.") from e
    if not found:
        raise HttpError(404, "Couldn't find that. Try the full name or a street address.")
    near, dist = _near_course(found["latitude"], found["longitude"])
    if dist > MAX_FROM_COURSE_M:
        raise HttpError(400, f"Found {found['name']}, but it's {dist / 1609:.1f} mi away.")
    return {**found, "near": {"hole": near["hole"], "name": near["name"], "dist_m": round(dist)}}


@route("POST", r"/api/admin/holes/(?P<hole>\d+)/swap")
def admin_swap(req: Request, hole: str):
    """Body: {alternate} (a backup bar by name) or {name, address, latitude, longitude}, and/or
    {startTimeLocal: "HH:MM"}. Everyone gets a group message about it."""
    me = req.admin()
    n = _hole(hole)
    body = req.body
    current = course()["holes"][n - 1]
    swap = dict(store().get_swaps().get(n, {}))

    bar = None
    if body.get("alternate"):
        alts = {a["name"]: a for a in schedule().get("alternates", [])}
        a = alts.get(body["alternate"])
        if not a:
            raise HttpError(400, "Unknown backup bar.")
        bar = {k: a[k] for k in ("name", "address", "latitude", "longitude")}
    elif body.get("name"):
        address = " ".join(str(body.get("address") or "").split())
        if not address or len(address) > MAX_ADDRESS:
            raise HttpError(400, f"Address must be 1-{MAX_ADDRESS} characters.")
        lat, lon = _num(body.get("latitude"), "latitude"), _num(body.get("longitude"), "longitude")
        if _near_course(lat, lon)[1] > MAX_FROM_COURSE_M:
            raise HttpError(400, "That spot is too far from the course.")
        bar = {
            "name": _bar_name(body["name"]),
            "address": address,
            "latitude": round(lat, 5),
            "longitude": round(lon, 5),
        }
    new_time = body.get("startTimeLocal")
    time_changed = new_time is not None and new_time != current["startTimeLocal"]
    if bar and bar["name"] == current["name"] and not time_changed:
        raise HttpError(400, f"{bar['name']} is already hole {n}.")
    if not bar and not time_changed:
        raise HttpError(400, "Pick a bar or a new time.")
    if bar:
        if bar["name"] == schedule()["holes"][n - 1]["name"]:
            # Swapping back to the planned bar: drop the bar part of the swap.
            for k in ("name", "address", "latitude", "longitude"):
                swap.pop(k, None)
        else:
            swap.update(bar)

    if time_changed:
        if schedule().get("test"):
            raise HttpError(400, "Test mode sets the times; swap the bar without a time.")
        _check_time(n, new_time)
        swap["startTimeLocal"] = new_time

    if not any(k in swap for k in SWAP_FIELDS):
        store().set_swap(n, None)
    else:
        store().set_swap(n, {**swap, "by": me["name"], "at": _iso(now())})
    after = course()["holes"][n - 1]
    if after["name"] != current["name"]:
        text = f"Hole {n} moved: {current['name']} → {after['name']} ({_street(after['address'])})."
        if after["startTimeLocal"] != current["startTimeLocal"]:
            text += f" Now starts at {_clock(after['startTimeLocal'])}."
    else:
        text = f"Hole {n} ({after['name']}) now starts at {_clock(after['startTimeLocal'])}."
    store().add_message(text, me["name"])
    return build_state(me)


@route("DELETE", r"/api/admin/holes/(?P<hole>\d+)/swap")
def admin_unswap(req: Request, hole: str):
    """Put a hole back to the planned bar and time."""
    me = req.admin()
    n = _hole(hole)
    if n not in store().get_swaps():
        raise HttpError(400, "That hole hasn't been changed.")
    store().set_swap(n, None)
    h = schedule()["holes"][n - 1]
    where = f"{h['name']} ({_street(h['address'])})"
    store().add_message(f"Hole {n} is back at {where}, {_clock(h['startTimeLocal'])}.", me["name"])
    return build_state(me)


def _check_time(n: int, new_time) -> None:
    """A new start time has to keep the holes in order (the app works out which holes fall
    after midnight from that order) and stay before the finish."""
    if not isinstance(new_time, str) or not TIME_RX.match(new_time):
        raise HttpError(400, "Time must be HH:MM.")
    c = course()
    times = [h["startTimeLocal"] for h in c["holes"]]
    times[n - 1] = new_time
    mins = _timeline(times)
    finish_date, finish_time = c["finishLocal"].split("T")
    days = (datetime.fromisoformat(finish_date) - datetime.fromisoformat(c["eventDate"])).days
    finish = days * 1440 + _minutes(finish_time)
    gaps = [b - a for a, b in zip(mins, mins[1:] + [finish], strict=True)]
    if any(not 0 < g <= 360 for g in gaps):
        before = f"hole {n - 1} ({_clock(times[n - 2])})" if n > 1 else "the start"
        after = f"hole {n + 1} ({_clock(times[n])})" if n < HOLES else "the finish"
        raise HttpError(400, f"Hole {n} has to start after {before} and before {after}.")


def _timeline(times: list[str]) -> list[int]:
    """Minutes after midnight of the event date, rolling past midnight the way the app does."""
    out, shift = [], 0
    for t in times:
        m = _minutes(t) + shift
        if out and m < out[-1]:
            shift += 1440
            m += 1440
        out.append(m)
    return out


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _clock(hhmm: str) -> str:
    h, m = divmod(_minutes(hhmm), 60)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _street(address: str) -> str:
    return address.split(",")[0]


def _hole(v: str) -> int:
    n = int(v)
    if not 1 <= n <= HOLES:
        raise HttpError(400, f"hole must be 1-{HOLES}")
    return n


def _bar_name(v) -> str:
    name = " ".join(str(v or "").split())
    if not name or len(name) > 60:
        raise HttpError(400, "Bar name must be 1-60 characters.")
    return name


def _int(v, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise HttpError(400, f"{name} must be an integer")
    return v


def _num(v, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        raise HttpError(400, f"{name} must be a number")
    return float(v)


def _name(v) -> str:
    name = " ".join(str(v or "").split())
    if not name or len(name) > MAX_NAME:
        raise HttpError(400, f"Name must be 1-{MAX_NAME} characters.")
    return name


def _iso(dt) -> str:
    return dt.isoformat(timespec="seconds")


def _json(status: int, data) -> dict:
    return {
        "statusCode": status,
        "headers": {
            **SECURITY_HEADERS,
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(data),
    }


# ---- static files ----------------------------------------------------------

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".txt": "text/plain; charset=utf-8",
}

SECURITY_HEADERS = {
    # Sign-in links carry the token in the path: never leak it to other sites.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Strict-Transport-Security": "max-age=31536000",
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


def static(path: str):
    rel = path.lstrip("/")
    target = (STATIC_DIR / rel).resolve() if rel else None
    inside = target is not None and target.is_relative_to(STATIC_DIR.resolve())
    if inside and target.is_file() and target.suffix in CONTENT_TYPES:
        file, suffix = target, target.suffix
    elif Path(rel).suffix:
        return {"statusCode": 404, "headers": SECURITY_HEADERS, "body": "not found"}
    else:
        file, suffix = STATIC_DIR / "index.html", ".html"  # client-side routes
    if not file.is_file():
        return {"statusCode": 404, "headers": SECURITY_HEADERS, "body": "app not built"}
    hashed = rel.startswith("assets/")
    return {
        "statusCode": 200,
        "headers": {
            **SECURITY_HEADERS,
            "Content-Type": CONTENT_TYPES[suffix],
            "Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache",
        },
        "body": file.read_text(),
    }
