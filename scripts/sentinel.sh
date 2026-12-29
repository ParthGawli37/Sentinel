#!/usr/bin/env sh
# Starts Sentinel on macOS/Linux. Updates first unless --no-update is given.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
# The update result goes to Sentinel in SENTINEL_UPDATE, so it is written in sentinel.log.
SENTINEL_UPDATE="skipped (--no-update)"
case " $* " in *" --no-update "*) ;; *)
  echo "[sentinel] Checking for updates..."
  if git -C "$REPO" diff --quiet HEAD 2>/dev/null; then
    BEFORE="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null)"
    if git -C "$REPO" pull --ff-only -q >/dev/null 2>&1; then
      AFTER="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null)"
      if [ "$BEFORE" = "$AFTER" ]; then SENTINEL_UPDATE="up to date"
      else SENTINEL_UPDATE="updated $BEFORE to $AFTER"; fi
    else
      echo "[sentinel] Could not get updates. Using the current version."
      SENTINEL_UPDATE="failed (could not reach GitHub)"
    fi
  else
    echo "[sentinel] You have local changes, so the update was skipped."
    SENTINEL_UPDATE="skipped (local changes)"
  fi
  (cd "$REPO" && uv sync -q >/dev/null 2>&1) || {
    echo "[sentinel] Could not install updates. Using the current version."
    SENTINEL_UPDATE="$SENTINEL_UPDATE; install failed"
  }
esac
export SENTINEL_UPDATE
exec uv run --project "$REPO" --no-sync sentinel "$@"
