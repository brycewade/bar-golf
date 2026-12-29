"""DynamoDB access. One small table holds everything (an event has ~25 players x 18 holes).

Items:
  pk=EVENT          sk=STATE      current_hole, started {hole: iso}, finished_at
  pk=PLAYER#<id>    sk=PROFILE    name, is_admin, token, created_at, last_seen,
                                  share_location, location {lat, lon, accuracy, at, near_hole,
                                  dist_m}, looked_up {by, at, result},
                                  pending + join_msg (asked to join; waiting for an admin)
  pk=PLAYER#<id>    sk=HOLE#07    beers, shots, waters, food, lost, updated_at, updated_by,
                                  admin_edited
  pk=TOKEN#<token>  sk=TOKEN      kind (player|viewer), player_id | watch_id
  pk=VIEWER         sk=LINK       token
  pk=WATCH#<id>     sk=REQUEST    name, token, created_at, pending, join_msg (asked to watch:
                                  a spectator pass of their own, once an admin approves)
  pk=MSG            sk=<iso>#<id> text, author, created_at, admins_only
  pk=COURSE         sk=SWAPS      swaps {"7": {name, address, latitude, longitude,
                                  startTimeLocal, by, at}} (admin bar swaps during the event)
"""

import secrets
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import ClientError

from .scoring import FIELDS, HOLES, LOST, EventState


class Conflict(Exception):
    """A conditional write failed (stale state, negative count, ...)."""


def now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _new_token() -> str:
    return secrets.token_urlsafe(18)


class Store:
    def __init__(self, table_name: str, session=None):
        self.table = (session or boto3).resource("dynamodb").Table(table_name)
        self.client = self.table.meta.client
        self.name = table_name

    # ---- reads -------------------------------------------------------------

    def scan_all(self) -> tuple[EventState, list[dict], dict[str, dict[int, dict]], list[dict]]:
        """Everything: event, players, records by player and hole, messages (newest first)."""
        items, kwargs = [], {}
        while True:
            page = self.table.scan(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

        event, players, records, messages = EventState(), [], {}, []
        for it in items:
            pk, sk = it["pk"], it["sk"]
            if pk == "MSG":
                messages.append(_message_from_item(it))
            elif pk == "EVENT":
                event = _event_from_item(it)
            elif pk.startswith("PLAYER#"):
                pid = pk.removeprefix("PLAYER#")
                if sk == "PROFILE":
                    players.append(_player_from_item(it))
                elif sk.startswith("HOLE#"):
                    rec = {f: int(it.get(f, 0)) for f in (*FIELDS, LOST)}
                    rec["admin_edited"] = bool(it.get("admin_edited", False))
                    records.setdefault(pid, {})[int(sk.removeprefix("HOLE#"))] = rec
        players.sort(key=lambda p: p["name"].lower())
        messages.sort(key=lambda m: m["id"], reverse=True)
        return event, players, records, messages

    def get_event(self) -> EventState:
        it = self.table.get_item(Key={"pk": "EVENT", "sk": "STATE"}).get("Item")
        return _event_from_item(it) if it else EventState()

    def lookup_token(self, token: str) -> dict | None:
        if not token:
            return None
        it = self.table.get_item(Key={"pk": f"TOKEN#{token}", "sk": "TOKEN"}).get("Item")
        if not it:
            return None
        if it["kind"] == "viewer":
            if "watch_id" in it:
                w = self.get_watcher(it["watch_id"])
                if not w:
                    return None
                if w["pending"]:
                    return {"kind": "watcher", "watcher": w}
            return {"kind": "viewer"}
        player = self.get_player(it["player_id"])
        return {"kind": "player", "player": player} if player else None

    def get_player(self, player_id: str) -> dict | None:
        it = self.table.get_item(Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"}).get("Item")
        return _player_from_item(it) if it else None

    # ---- players & links ---------------------------------------------------

    def add_player(self, name: str, is_admin: bool = False, join_msg: str | None = None) -> dict:
        """join_msg marks a self-registered player as pending until an admin approves them."""
        pid, token = uuid.uuid4().hex[:12], _new_token()
        profile = {
            "pk": f"PLAYER#{pid}",
            "sk": "PROFILE",
            "name": name,
            "is_admin": is_admin,
            "token": token,
            "created_at": _iso(now()),
        }
        if join_msg:
            profile |= {"pending": True, "join_msg": join_msg}
        self.client.transact_write_items(
            TransactItems=[
                {"Put": {"TableName": self.name, "Item": profile}},
                {"Put": {"TableName": self.name, "Item": _token_item(token, pid)}},
            ]
        )
        return _player_from_item(profile)

    def approve_player(self, player_id: str) -> None:
        try:
            self.table.update_item(
                Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
                UpdateExpression="REMOVE pending, join_msg",
                ConditionExpression="attribute_exists(pk)",
            )
        except ClientError as e:
            _raise_conflict(e)

    def remove_player(self, player: dict) -> None:
        """The profile, every hole record and the sign-in link, in one go."""
        pk = f"PLAYER#{player['id']}"
        keys = [_token_key(player["token"]), {"pk": pk, "sk": "PROFILE"}]
        keys += [{"pk": pk, "sk": f"HOLE#{h:02d}"} for h in range(1, HOLES + 1)]
        self.client.transact_write_items(
            TransactItems=[{"Delete": {"TableName": self.name, "Key": k}} for k in keys]
        )

    def set_admin(self, player_id: str, is_admin: bool) -> None:
        try:
            self.table.update_item(
                Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
                UpdateExpression="SET is_admin = :a",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues={":a": is_admin},
            )
        except ClientError as e:
            _raise_conflict(e)

    def rename_player(self, player_id: str, name: str) -> None:
        try:
            self.table.update_item(
                Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
                UpdateExpression="SET #n = :n",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeNames={"#n": "name"},
                ExpressionAttributeValues={":n": name},
            )
        except ClientError as e:
            _raise_conflict(e)

    def reset_player_link(self, player_id: str) -> str:
        player = self.get_player(player_id)
        if not player:
            raise Conflict("no such player")
        token = _new_token()
        self.client.transact_write_items(
            TransactItems=[
                {"Delete": {"TableName": self.name, "Key": _token_key(player["token"])}},
                {"Put": {"TableName": self.name, "Item": _token_item(token, player_id)}},
                {
                    "Update": {
                        "TableName": self.name,
                        "Key": {"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
                        "UpdateExpression": "SET #t = :t",
                        "ExpressionAttributeNames": {"#t": "token"},
                        "ExpressionAttributeValues": ({":t": token}),
                    }
                },
            ]
        )
        return token

    # ---- people who asked to watch ------------------------------------------

    def add_watcher(self, name: str, join_msg: str) -> dict:
        wid, token = uuid.uuid4().hex[:12], _new_token()
        item = {
            "pk": f"WATCH#{wid}",
            "sk": "REQUEST",
            "name": name,
            "token": token,
            "created_at": _iso(now()),
            "pending": True,
            "join_msg": join_msg,
        }
        token_item = {**_token_key(token), "kind": "viewer", "watch_id": wid}
        self.client.transact_write_items(
            TransactItems=[
                {"Put": {"TableName": self.name, "Item": item}},
                {"Put": {"TableName": self.name, "Item": token_item}},
            ]
        )
        return _watcher_from_item(item)

    def get_watcher(self, watch_id: str) -> dict | None:
        it = self.table.get_item(Key={"pk": f"WATCH#{watch_id}", "sk": "REQUEST"}).get("Item")
        return _watcher_from_item(it) if it else None

    def watchers(self) -> list[dict]:
        items, kwargs = [], {"FilterExpression": Attr("pk").begins_with("WATCH#")}
        while True:
            page = self.table.scan(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return sorted((_watcher_from_item(i) for i in items), key=lambda w: w["created_at"])

    def approve_watcher(self, watch_id: str) -> None:
        try:
            self.table.update_item(
                Key={"pk": f"WATCH#{watch_id}", "sk": "REQUEST"},
                UpdateExpression="SET pending = :f REMOVE join_msg",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues={":f": False},
            )
        except ClientError as e:
            _raise_conflict(e)

    def remove_watcher(self, watcher: dict) -> None:
        self.client.transact_write_items(
            TransactItems=[
                {"Delete": {"TableName": self.name, "Key": _token_key(watcher["token"])}},
                {
                    "Delete": {
                        "TableName": self.name,
                        "Key": {"pk": f"WATCH#{watcher['id']}", "sk": "REQUEST"},
                    }
                },
            ]
        )

    def viewer_token(self, reset: bool = False) -> str:
        """The shared read-only link. Created on first use; reset replaces it and also revokes
        the passes given to people who asked to watch."""
        it = self.table.get_item(Key={"pk": "VIEWER", "sk": "LINK"}).get("Item")
        if it and not reset:
            return it["token"]
        if reset:
            for w in self.watchers():
                if not w["pending"]:
                    self.remove_watcher(w)
        token = _new_token()
        ops = [
            {
                "Put": {
                    "TableName": self.name,
                    "Item": {"pk": "VIEWER", "sk": "LINK", "token": token},
                }
            },
            {"Put": {"TableName": self.name, "Item": _token_item(token, None)}},
        ]
        if it:
            ops.append({"Delete": {"TableName": self.name, "Key": _token_key(it["token"])}})
        self.client.transact_write_items(TransactItems=ops)
        return token

    # ---- last seen & location ---------------------------------------------

    def touch(self, player_id: str, when: datetime) -> None:
        self.table.update_item(
            Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
            UpdateExpression="SET last_seen = :t",
            ExpressionAttributeValues={":t": _iso(when)},
        )

    def record_lookup(self, player_id: str, by: str, when: datetime, result: str) -> None:
        """Remember the latest admin lookup so the player can be told about it.
        result: what the admin saw: shared, out_of_bounds or sharing_off."""
        self.table.update_item(
            Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
            UpdateExpression="SET looked_up = :l",
            ExpressionAttributeValues={":l": {"by": by, "at": _iso(when), "result": result}},
        )

    def set_sharing(self, player_id: str, enabled: bool) -> None:
        """Turning sharing off also deletes the stored location."""
        expr = "SET share_location = :e" + ("" if enabled else " REMOVE #loc")
        kwargs = {}
        if not enabled:
            kwargs["ExpressionAttributeNames"] = {"#loc": "location"}
        self.table.update_item(
            Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
            UpdateExpression=expr,
            ExpressionAttributeValues={":e": enabled},
            **kwargs,
        )

    def save_location(self, player_id: str, loc: dict, when: datetime) -> None:
        """Overwrite the player's single latest location (no history is kept). Only if they
        are still sharing."""
        item = {k: Decimal(str(v)) if isinstance(v, float) else v for k, v in loc.items()}
        try:
            self.table.update_item(
                Key={"pk": f"PLAYER#{player_id}", "sk": "PROFILE"},
                UpdateExpression="SET #loc = :l, last_seen = :t",
                ConditionExpression="share_location = :true",
                ExpressionAttributeNames={"#loc": "location"},
                ExpressionAttributeValues={":l": item, ":t": _iso(when), ":true": True},
            )
        except ClientError as e:
            _raise_conflict(e)

    # ---- course swaps --------------------------------------------------------

    def get_swaps(self) -> dict[int, dict]:
        it = self.table.get_item(Key={"pk": "COURSE", "sk": "SWAPS"}).get("Item")
        return {int(h): _plain(s) for h, s in (it or {}).get("swaps", {}).items()}

    def set_swap(self, hole: int, swap: dict | None) -> None:
        """Replace (or with None, remove) one hole's swap. Read-modify-write is fine here:
        only the three admins ever write it, and rarely."""
        swaps = {
            str(h): {k: Decimal(str(v)) if isinstance(v, float) else v for k, v in s.items()}
            for h, s in self.get_swaps().items()
        }
        if swap is None:
            swaps.pop(str(hole), None)
        else:
            swaps[str(hole)] = {
                k: Decimal(str(v)) if isinstance(v, float) else v for k, v in swap.items()
            }
        self.table.put_item(Item={"pk": "COURSE", "sk": "SWAPS", "swaps": swaps})

    # ---- messages ------------------------------------------------------------

    def add_message(self, text: str, author: str, admins_only: bool = False) -> dict:
        t = now()
        # Microseconds in the key keep messages sent in the same second in order.
        sk = f"{t.isoformat(timespec='microseconds')}#{uuid.uuid4().hex[:8]}"
        item = {"pk": "MSG", "sk": sk, "text": text, "author": author, "created_at": _iso(t)}
        if admins_only:
            item["admins_only"] = True
        self.table.put_item(Item=item)
        return _message_from_item(item)

    def delete_message(self, message_id: str) -> None:
        self.table.delete_item(Key={"pk": "MSG", "sk": message_id})

    # ---- scores ------------------------------------------------------------

    def adjust(
        self, player_id: str, hole: int, field: str | None, delta: int, by: str, admin_edit: bool
    ):
        """Check in (field None) or add delta to one count. Atomic, never below zero.
        Adding a lost ball also zeroes the drink and food counts (the hole goes back to +1);
        taking one away only clears the flag."""
        names = {f"#{f}": f for f in (*FIELDS, LOST)}
        values = {":z": 0, ":t": _iso(now()), ":by": by}
        wipe = field == LOST and delta > 0
        sets = [
            f"#{f} = :z" if wipe and f != LOST else f"#{f} = if_not_exists(#{f}, :z)"
            for f in (*FIELDS, LOST)
            if f != field
        ]
        sets += ["updated_at = :t", "updated_by = :by"]
        condition = None
        if field:
            sets.append(f"#{field} = if_not_exists(#{field}, :z) + :d")
            values[":d"] = delta
            if delta < 0:
                condition = f"#{field} >= :min"
                values[":min"] = -delta
        if admin_edit:
            sets.append("admin_edited = :true")
            values[":true"] = True
        kwargs = {
            "Key": {"pk": f"PLAYER#{player_id}", "sk": f"HOLE#{hole:02d}"},
            "UpdateExpression": "SET " + ", ".join(sets),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
        }
        if condition:
            kwargs["ConditionExpression"] = condition
        try:
            self.table.update_item(**kwargs)
        except ClientError as e:
            _raise_conflict(e)

    def clear_hole(self, player_id: str, hole: int) -> None:
        """Admin undo of a check-in: the hole goes back to 'not recorded'."""
        self.table.delete_item(Key={"pk": f"PLAYER#{player_id}", "sk": f"HOLE#{hole:02d}"})

    # ---- event -------------------------------------------------------------

    def save_event(self, new: EventState) -> None:
        """Write the event state only if nobody else moved it first (double taps, two admins).
        new.version must be the version that was read; it is bumped on write."""
        item = {
            "pk": "EVENT",
            "sk": "STATE",
            "version": new.version + 1,
            "current_hole": new.current_hole,
            "started": {str(h): _iso(t) for h, t in new.started.items()},
            "finished_at": _iso(new.finished_at) if new.finished_at else None,
        }
        try:
            self.table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(pk) OR version = :v",
                ExpressionAttributeValues={":v": new.version},
            )
        except ClientError as e:
            _raise_conflict(e)


def _event_from_item(it: dict) -> EventState:
    return EventState(
        version=int(it.get("version", 0)),
        current_hole=int(it.get("current_hole", 0)),
        started={int(h): datetime.fromisoformat(t) for h, t in (it.get("started") or {}).items()},
        finished_at=datetime.fromisoformat(it["finished_at"]) if it.get("finished_at") else None,
    )


def _player_from_item(it: dict) -> dict:
    return {
        "id": it["pk"].removeprefix("PLAYER#"),
        "name": it["name"],
        "is_admin": bool(it.get("is_admin", False)),
        "token": it["token"],
        "created_at": it["created_at"],
        "last_seen": it.get("last_seen"),
        "share_location": bool(it.get("share_location", False)),
        "location": _plain(it["location"]) if it.get("location") else None,
        "looked_up": it.get("looked_up"),
        "pending": bool(it.get("pending", False)),
        "join_msg": it.get("join_msg"),
    }


def _watcher_from_item(it: dict) -> dict:
    return {
        "id": it["pk"].removeprefix("WATCH#"),
        "name": it["name"],
        "token": it["token"],
        "created_at": it["created_at"],
        "pending": bool(it.get("pending", False)),
        "join_msg": it.get("join_msg"),
    }


def _message_from_item(it: dict) -> dict:
    return {
        "id": it["sk"],
        "text": it["text"],
        "author": it["author"],
        "created_at": it["created_at"],
        "admins_only": bool(it.get("admins_only", False)),
    }


def _plain(d: dict) -> dict:
    """DynamoDB numbers come back as Decimal."""
    return {
        k: (int(v) if k == "near_hole" else float(v)) if isinstance(v, Decimal) else v
        for k, v in d.items()
    }


def _token_key(token: str) -> dict:
    return {"pk": f"TOKEN#{token}", "sk": "TOKEN"}


def _token_item(token: str, player_id: str | None) -> dict:
    item = {**_token_key(token), "kind": "player" if player_id else "viewer"}
    if player_id:
        item["player_id"] = player_id
    return item


def _raise_conflict(e: ClientError):
    code = e.response["Error"]["Code"]
    if code in ("ConditionalCheckFailedException", "TransactionCanceledException"):
        raise Conflict(code) from e
    raise e
