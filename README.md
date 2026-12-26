# Bar Golf

A throwaway scorekeeping web app for one day of bar golf in Iowa City: Wednesday, Dec. 30, 2026, starting at 11:00 AM.

There are 18 holes (bars). Each hole starts at +1. A beer is −1 and a shot is −2. A water or other non-alcoholic drink is +1, and so is food (a "sandwich trap"). Lowest score wins. The full rules are in [frontend/src/rules.md](frontend/src/rules.md) and appear on the app's Rules tab.

## How it works

- **Architecture:** `bargolf.hawkeyes.org` → Route 53 → API Gateway REST API (regional, with WAF) → one Python Lambda → DynamoDB. The Lambda serves both `/api/*` and the built React app.
- **Sign-in:** there are no accounts or passwords. An admin adds a player by name and gets a QR code and link for them. Opening it signs that phone in as that player. A separate read-only spectator link shows the leaderboard.
- **The round:** admins move everyone to the next hole. A hole locks for players 10 minutes after the round moves on, but admins can always correct scores.
- **Schedule:** bars, addresses, start times and coordinates are in [config/holes.json](config/holes.json). Coordinates came from Amazon Location Service geocoding. Location is used only in the browser, for walk-time warnings, and is never sent to the server.

## Prerequisites

- Python 3.14 and [uv](https://docs.astral.sh/uv/)
- Node 24
- Terraform 1.10+
- The `cytben` AWS CLI profile

## Develop

```sh
make test   # ruff + pytest
make dev    # local server on http://127.0.0.1:8787 with demo data; prints sign-in links
```

`make dev` runs the real Lambda handler against an in-memory DynamoDB (moto). Nothing touches AWS.

## Deploy

Deploys are manual, to prod only, in `us-east-1`, using the `cytben` profile. Terraform state is local in `infra/` and git-ignored. Don't lose it before teardown.

```sh
make plan     # build + terraform plan
make deploy   # build + terraform apply
make admins   # creates Bryce, Todd and Aiden as admins; links go to links/admins.txt (git-ignored)
```

Changing the schedule or rules means editing the file and running `make deploy` again.

## Rehearsal (test mode)

Test mode makes hole times relative to when an admin taps **Start the round** (5 minutes per hole by default), and shows a red TEST MODE strip on every screen.

```sh
make test-schedule   # or, to move the course to where you are, shrunk to walking size:
uv run --project backend python scripts/make_test_schedule.py --address "123 Main St, Town, IA"
make deploy-test
```

`config/holes-test.json` is git-ignored because it may contain a home address. To run another rehearsal, tap **Undo** back to hole 0 or run `make reset`.

**Before Dec 30, switch back:**

```sh
make reset    # wipes rehearsal players, scores, messages and locations; admins and their links stay
make deploy   # real schedule; the TEST MODE strip should be gone
```

## On the day

1. Each admin opens their link from `links/admins.txt` on their phone.
2. On the **Admin** tab, add each player by name and let them scan the QR code.
3. Tap **Start the round** at Big Grove, then **Move to hole N** at each bar. **Undo** fixes a mis-tap.
4. Use **Show spectator QR** for anyone following along at home.
5. At the end of hole 18, tap **Finish the round**. Anyone without a hole 18 score becomes DNF.

## Teardown (around Jan. 1)

```sh
make destroy
```

The WAF web ACL bills hourly (about $5/month plus $1 per rule, prorated), so don't leave it running.
