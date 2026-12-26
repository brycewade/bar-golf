.PHONY: test build plan deploy admins dev destroy

test:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest -q

build:
	scripts/build.sh

plan: build
	terraform -chdir=infra init -input=false
	terraform -chdir=infra plan

deploy: build
	terraform -chdir=infra init -input=false
	terraform -chdir=infra apply

admins:
	uv run --project backend python scripts/add_admins.py Bryce Todd Aiden

dev:
	cd frontend && npm run build
	uv run --project backend python -u scripts/dev_server.py --demo

destroy:
	terraform -chdir=infra destroy
