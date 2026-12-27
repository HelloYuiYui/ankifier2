#!/usr/bin/env bash
# Updates Ankifier to the latest main branch, rebuilds it, and starts it.
# Usage: ./scripts/start.sh   (macOS / Linux; Windows uses scripts/start.cmd)
set -euo pipefail

# .env is read from the working directory, so always run from the repo root.
cd "$(dirname "$0")/.."

fail() {
	printf '\n[ankifier] %s\n' "$1" >&2
	exit 1
}
step() {
	printf '\n[ankifier] %s\n' "$1"
}

for tool in git node pnpm poetry; do
	command -v "$tool" >/dev/null 2>&1 || fail "'$tool' is not installed (or not on your PATH). See the README for setup."
done

step "Fetching the latest version..."
git update-index -q --refresh || true
# Switching branches or pulling over local edits would either fail halfway or
# mix them into main, so stop before touching anything.
git diff-index --quiet HEAD -- || fail "You have local changes to tracked files. Commit or discard them, then run this again."
git fetch origin main
git checkout main
git pull --ff-only origin main || fail "Could not fast-forward main to origin/main. Your local main has commits that aren't on GitHub."

step "Installing web dependencies..."
pnpm install --frozen-lockfile

step "Building the web app..."
pnpm build

step "Installing Python dependencies..."
poetry install --only main

[ -f .env ] || printf '\n[ankifier] Warning: no .env file found. Card generation and audio need your API keys in .env.\n'

step "Starting Ankifier. Make sure Anki is open. Press Ctrl+C to stop."
step "Open the http:// address shown below in your browser."
exec poetry run ankifier
