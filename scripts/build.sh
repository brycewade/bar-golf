#!/usr/bin/env bash
# Assemble the Lambda package: Python code + bar schedule + built React app.
# SCHEDULE=config/holes-test.json scripts/build.sh  builds the rehearsal (test mode) version.
set -euo pipefail
cd "$(dirname "$0")/.."

(cd frontend && npm ci --no-audit --no-fund && npm run build)

rm -rf build/lambda
mkdir -p build/lambda
cp -R backend/src/bargolf build/lambda/
find build/lambda -name __pycache__ -type d -prune -exec rm -rf {} +
SCHEDULE="${SCHEDULE:-config/holes.json}"
cp "$SCHEDULE" build/lambda/bargolf/holes.json
cp -R frontend/dist build/lambda/bargolf/static
echo "Built build/lambda with $SCHEDULE"
