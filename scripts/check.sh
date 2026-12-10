#!/usr/bin/env bash
# Per-increment gate: format check, lint, typecheck, fast tests, UI build check.
# Run as: scripts/check.sh  (installs nothing; requires .venv — see AGENTS.md)
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"

if [ -f .venv/bin/activate ]; then
    . .venv/bin/activate
else
    echo "gate: no .venv - create it: python3 -m venv .venv && .venv/bin/pip install -r requirements.lock" >&2
    exit 1
fi

git submodule update --init >/dev/null

status=0
run() {
    echo "== $*"
    if ! "$@"; then
        status=1
    fi
}

run ruff format --diff
run ruff check
run pyright
run env QT_QPA_PLATFORM=offscreen python -m pytest tests --ci -q
run env QT_QPA_PLATFORM=offscreen python scripts/design.py --exit

if [ $status -ne 0 ]; then
    echo "gate FAILED - fix the cause; do not bypass" >&2
fi
exit $status
