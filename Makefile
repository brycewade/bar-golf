.PHONY: test build plan deploy deploy-test test-schedule reset admins dev destroy

test:
	cd backend && uv run ruff check . ../scripts && uv run ruff format --check . ../scripts && uv run pytest -q

build:
	scripts/build.sh

plan: build
	terraform -chdir=infra init -input=false
	terraform -chdir=infra plan

deploy: build
	terraform -chdir=infra init -input=false
	terraform -chdir=infra apply

# Rehearsal: test mode with times relative to the start, 5 min per hole.
# To move the course: uv run --project backend python scripts/make_test_schedule.py --address "..."
test-schedule:
	uv run --project backend python scripts/make_test_schedule.py

deploy-test:
	test -f config/holes-test.json || $(MAKE) test-schedule
	SCHEDULE=config/holes-test.json scripts/build.sh
	terraform -chdir=infra apply

# Wipe rehearsal players, scores, messages and locations (admins are kept).
reset:
	uv run --project backend python scripts/reset_event.py

admins:
	uv run --project backend python scripts/add_admins.py Bryce Todd Aiden

dev:
	cd frontend && npm run build
	uv run --project backend python -u scripts/dev_server.py --demo

destroy:
	terraform -chdir=infra destroy
