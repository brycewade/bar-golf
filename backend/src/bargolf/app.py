"""Lambda entry point behind an API Gateway REST API ({proxy+} with Lambda proxy integration).

/api/*   JSON API, authenticated with "Authorization: Bearer <token>"
else     the built React app (static files bundled into the Lambda package)
"""

import json
import math
import os
import re
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

from . import scoring
from .scoring import FIELDS, HOLES
from .store import Conflict, Store, now

PKG_DIR = Path(__file__).parent
STATIC_DIR = PKG_DIR / "static"
LOCK_MINUTES = int(os.environ.get("LOCK_MINUTES", "10"))
MAX_NAME = 40
MAX_MESSAGE = 280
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
    path = os.environ.get("HOLES_FILE") or PKG_DIR / "holes.json"
    return json.loads(Path(path).read_text())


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
                raise HttpError(401, "Sign in with the link or QR code an admin gave you.")
        return self._auth

    def player(self) -> dict:
        a = self.auth()
        if a["kind"] != "player":
            raise HttpError(403, "This link is view-only.")
        return a["player"]

    def admin(self) -> dict:
        p = self.player()
        if not p["is_admin"]:
            raise HttpError(403, "Admins only.")
        return p

    def link(self, kind: str, token: str) -> str:
        return f"{os.environ.get('LINK_SCHEME', 'https')}://{self.host}/{kind}/{token}"


@route("GET", "/api/state")
def get_state(req: Request):
    auth = req.auth()
    me = auth.get("player")
    if me:
        t = now()
        last = me["last_seen"] and datetime.fromisoformat(me["last_seen"])
        if not last or t - last >= LAST_SEEN_EVERY:
            store().touch(me["id"], t)
    return build_state(me)


def build_state(me: dict | None) -> dict:
    event, players, records, messages = store().scan_all()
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
            {k: me[k] for k in ("id", "name", "is_admin", "share_location", "looked_up")}
            if me
            else None
        ),
        # Group messages are for players only, not the public spectator link.
        "messages": messages[:10] if me else [],
        "now": _iso(now()),
        "lock_minutes": LOCK_MINUTES,
        "event": {
            "current_hole": event.current_hole,
            "started": {h: _iso(t) for h, t in event.started.items()},
            "finished_at": _iso(event.finished_at) if event.finished_at else None,
            "locks": locks,
        },
        "schedule": schedule(),
        "players": rows,
    }


@route("POST", "/api/scores")
def post_score(req: Request):
    """Body: {player_id?, hole, field?, delta?}. No field = check in (record the hole as played)."""
    me = req.player()
    body = req.body
    player_id = body.get("player_id") or me["id"]
    hole = _int(body.get("hole"), "hole")
    field = body.get("field")
    delta = _int(body.get("delta", 0), "delta")
    if field is not None and field not in FIELDS:
        raise HttpError(400, f"field must be one of {', '.join(FIELDS)}")
    if field and delta not in (-1, 1):
        raise HttpError(400, "delta must be 1 or -1")

    acting_for_other = player_id != me["id"]
    if acting_for_other and not me["is_admin"]:
        raise HttpError(403, "You can only enter your own score. Ask an admin to fix others.")
    if acting_for_other and not store().get_player(player_id):
        raise HttpError(404, "no such player")
    event = store().get_event()
    if not scoring.can_edit(hole, event, now(), LOCK_MINUTES, me["is_admin"]):
        raise HttpError(423, f"Hole {hole} is locked. Ask an admin to change it.")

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
        (
            (h["hole"], _meters(lat, lon, h["latitude"], h["longitude"]))
            for h in schedule()["holes"]
        ),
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
                "link": req.link("join", p["token"]),
            }
            for p in players
        ],
        "viewer_link": req.link("view", store().viewer_token()),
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
        names = {h["hole"]: h["name"] for h in schedule()["holes"]}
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


@route("POST", r"/api/admin/players/(?P<player_id>[a-f0-9]+)/reset-link")
def admin_reset_link(req: Request, player_id: str):
    req.admin()
    return {"link": req.link("join", store().reset_player_link(player_id))}


@route("POST", "/api/admin/viewer-link/reset")
def admin_reset_viewer(req: Request):
    req.admin()
    return {"viewer_link": req.link("view", store().viewer_token(reset=True))}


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
