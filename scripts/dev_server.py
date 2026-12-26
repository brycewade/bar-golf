"""Run the Lambda handler locally against an in-memory (moto) DynamoDB, serving the built app.

    cd frontend && npm run build && cd ..
    uv run --project backend python scripts/dev_server.py [--demo]

--demo seeds players, starts the round and moves to hole 8 with some scores.
Sign-in links are printed on startup. Nothing here touches AWS.
"""

import argparse
import os
import random
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
os.environ.update(
    AWS_DEFAULT_REGION="us-east-1",
    AWS_ACCESS_KEY_ID="local",
    AWS_SECRET_ACCESS_KEY="local",
    TABLE_NAME="bar-golf-local",
    LINK_SCHEME="http",
    HOLES_FILE=str(REPO / "config" / ("holes-test.json" if "--test" in sys.argv else "holes.json")),
)
os.environ.pop("AWS_PROFILE", None)

from moto import mock_aws  # noqa: E402

mock = mock_aws()
mock.start()

import boto3  # noqa: E402

from bargolf import app  # noqa: E402

app.STATIC_DIR = REPO / "frontend" / "dist"


def create_table():
    boto3.client("dynamodb").create_table(
        TableName="bar-golf-local",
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


def seed(demo: bool):
    s = app.store()
    people = [s.add_player(n, is_admin=True) for n in ("Bryce", "Todd", "Aiden")]
    if not demo:
        return people
    people += [s.add_player(n) for n in ("Jordan", "Riley", "Sam", "Casey", "Morgan")]
    ev = s.get_event()
    ev.current_hole, ev.started = 1, {1: app.now()}
    s.save_event(ev)
    rnd = random.Random(7)
    for hole in range(1, 9):
        if hole > 1:
            ev = s.get_event()
            ev.current_hole += 1
            ev.started[ev.current_hole] = app.now()
            s.save_event(ev)
        for i, p in enumerate(people):
            if p["name"] == "Morgan" and hole > 5:  # bowed out: Pending DNF
                continue
            if p["name"] == "Casey" and hole < 3:  # started late
                continue
            if hole == 8 and i % 2:
                continue  # not checked in yet at the current hole
            s.adjust(p["id"], hole, None, 0, by="seed", admin_edit=False)
            for field, n in (("beers", rnd.randint(0, 2)), ("shots", rnd.randint(0, 1))):
                for _ in range(n):
                    s.adjust(p["id"], hole, field, 1, by="seed", admin_edit=False)
            if rnd.random() < 0.15:
                s.adjust(p["id"], hole, "waters", 1, by="seed", admin_edit=False)
    return people


class Handler(BaseHTTPRequestHandler):
    def _go(self):
        length = int(self.headers.get("Content-Length") or 0)
        path = self.path.split("?", 1)[0]
        resp = app.handler(
            {
                "httpMethod": self.command,
                "path": path,
                "headers": dict(self.headers),
                "body": self.rfile.read(length).decode() if length else None,
            },
            None,
        )
        body = resp["body"].encode()
        self.send_response(resp["statusCode"])
        for k, v in resp.get("headers", {}).items():
            if k != "Strict-Transport-Security":
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _go

    def log_message(self, fmt, *args):  # keep tokens out of the console
        sys.stderr.write(f"{self.command} {self.path.split('/')[1] if '/' in self.path else ''}\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--test", action="store_true", help="use config/holes-test.json")
    args = ap.parse_args()
    create_table()
    for p in seed(args.demo):
        print(f"{p['name']:8} http://127.0.0.1:{args.port}/join/{p['token']}")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
