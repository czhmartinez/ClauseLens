#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
for program in redis-server npm; do
  command -v "$program" >/dev/null || { echo "Missing: $program"; exit 1; }
done
py="$root/backend/.venv/bin/python"
[[ -x "$py" ]] || { echo "Set up backend/.venv using the Run locally steps in README.md"; exit 1; }
[[ -x "$root/frontend/node_modules/.bin/vite" ]] || { echo "First run: cd frontend && npm ci"; exit 1; }
for port in 5178 6388 8008; do
  if command -v lsof >/dev/null && lsof -n -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use; this launcher did not stop any existing process."
    exit 1
  fi
done
umask 077
pids=()
cleanup(){ for p in "${pids[@]}"; do kill "$p" 2>/dev/null || :; done; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
redis-server --bind 127.0.0.1 --port 6388 --save '' --appendonly no --protected-mode yes &
pids+=("$!")
( cd "$root/frontend"; exec npm run dev ) &
pids+=("$!")
echo "Open http://127.0.0.1:5178. First start prompts for a new local admin password."
cd "$root/backend"
# Keep the backend in the foreground so the first-run password prompt can read from the terminal.
REDIS_URL=redis://127.0.0.1:6388/0 PYTHONPATH=. "$py" scripts/bootstrap_local.py
