#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PORT="${PORT:-9000}"
FRONTEND_PORT="${FRONTEND_PORT:-5273}"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo
  echo "Stopping services ..."
  if [[ -n "${FRONTEND_PID}" ]] && kill -0 "${FRONTEND_PID}" 2>/dev/null; then
    kill "${FRONTEND_PID}" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "${BACKEND_PID}" 2>/dev/null; then
    kill "${BACKEND_PID}" 2>/dev/null || true
  fi
}

trap cleanup EXIT INT TERM

cd "${ROOT_DIR}"

if [[ ! -f "data/ledger.db" ]]; then
  echo "Initializing database ..."
  uv run python scripts/init_db.py
fi

if [[ ! -d "frontend/node_modules" ]]; then
  echo "Installing frontend dependencies ..."
  (cd frontend && npm install)
fi

echo "Starting backend on http://127.0.0.1:${BACKEND_PORT} ..."
PORT="${BACKEND_PORT}" uv run python -m app.runserver &
BACKEND_PID=$!

echo "Starting frontend on http://127.0.0.1:${FRONTEND_PORT} ..."
(cd frontend && npm run dev -- --host 127.0.0.1 --port "${FRONTEND_PORT}") &
FRONTEND_PID=$!

echo
echo "Backend:  http://127.0.0.1:${BACKEND_PORT}"
echo "Frontend: http://127.0.0.1:${FRONTEND_PORT}"
echo "Press Ctrl+C to stop."
echo

wait
