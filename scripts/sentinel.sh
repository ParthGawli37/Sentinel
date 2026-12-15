#!/usr/bin/env sh
# Starts Sentinel on macOS/Linux. Updates first unless --no-update is given.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
case " $* " in *" --no-update "*) ;; *)
  echo "[sentinel] Checking for updates..."
  if git -C "$REPO" diff --quiet HEAD 2>/dev/null; then
    git -C "$REPO" pull --ff-only -q >/dev/null 2>&1 || echo "[sentinel] Could not get updates. Using the current version."
  else
    echo "[sentinel] You have local changes, so the update was skipped."
  fi
  (cd "$REPO" && uv sync -q >/dev/null 2>&1) || echo "[sentinel] Could not install updates. Using the current version."
esac
exec uv run --project "$REPO" --no-sync sentinel "$@"
