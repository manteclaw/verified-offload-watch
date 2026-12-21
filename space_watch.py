#!/usr/bin/env python3
"""Verified offload watch — keep a disk above a free-space floor, safely.

Design rules:
  1. CHECK FIRST, CREDENTIALS LAST. While free space is at/above the floor
     (default 30%), the run needs no credentials at all and exits 0. Only
     below the floor does it fetch storage credentials — and only from the
     environment or a secrets command you configure.
  2. VERIFY BEFORE DELETE. The offload step may remove a local file only
     after its remote copy verifies. That logic lives in your offload
     command (see offload.example.sh); this watcher never deletes anything
     itself.
  3. FAILURE-FILE HANDOFF. An unattended process (cron/systemd) often
     cannot fetch credentials — secret stores are frequently bound to an
     interactive/agent session. When the watcher cannot proceed on its
     own, it writes a failure file describing exactly what a privileged
     backstop (an agent, a human) must do, instead of failing silently.

Configuration (environment only — no credentials or site-specific values
are ever hardcoded):
  WATCH_PATH            Directory whose filesystem is watched (default: $HOME)
  FREE_FLOOR_PCT        Free-space floor in percent (default: 30)
  STATE_DIR             State files directory (default: ./state)
  OFFLOAD_CMD           Command to run when below the floor (required then)
  SECRETS_CMD           Optional command printing JSON with the credential
                        fields named in SECRET_FIELDS; its values are passed
                        to OFFLOAD_CMD's environment under ENV names from
                        SECRET_ENV_MAP. Never printed or logged.
  SECRET_FIELDS         Comma-separated field names to read from SECRETS_CMD
  SECRET_ENV_MAP        Comma-separated FIELD=ENV pairs

State files (in STATE_DIR):
  space-watch.last-run.json — written every run.
  space-watch.notice.json   — written when files were offloaded; the
                              backstop reports it, then clears it.
  space-watch.failure.json  — written on an unfixable failure (including
                              needs_agent_offload=true when credentials
                              could not be fetched unattended).

Exit 0 on success (including "nothing to do"); exit 1 on failure.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

WATCH_PATH = os.environ.get("WATCH_PATH", os.path.expanduser("~"))
try:
    FLOOR = int(os.environ.get("FREE_FLOOR_PCT", "30"))
except ValueError:
    FLOOR = 30
STATE_DIR = os.environ.get("STATE_DIR", os.path.join(os.getcwd(), "state"))
LASTRUN = os.path.join(STATE_DIR, "space-watch.last-run.json")
NOTICE = os.path.join(STATE_DIR, "space-watch.notice.json")
FAILURE = os.path.join(STATE_DIR, "space-watch.failure.json")
OFFLOAD_CMD = os.environ.get("OFFLOAD_CMD", "")
SECRETS_CMD = os.environ.get("SECRETS_CMD", "")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path, obj):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")


def fail(detail, **extra):
    rec = {"job": "space-watch", "failed_at_utc": now_iso(), "detail": detail}
    rec.update(extra)
    write(FAILURE, rec)
    write(LASTRUN, {"job": "space-watch", "last_run_utc": now_iso(),
                    "status": "failed", "detail": detail})
    sys.exit(1)


def largest_dirs():
    """Largest first-level directories under WATCH_PATH, for the handoff."""
    rows = []
    try:
        du = subprocess.run(["du", "-x", "-B1", "--max-depth=1", WATCH_PATH],
                            capture_output=True, text=True, timeout=600)
        parsed = []
        for line in du.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                parsed.append((int(parts[0]), parts[1]))
        parsed.sort(reverse=True)
        rows = [{"path": p, "gib": round(n / 1073741824, 2)}
                for n, p in parsed[1:11]]
    except Exception:
        pass
    return rows


def free_pct():
    out = subprocess.run(["df", "-B1", "--output=pcent", WATCH_PATH],
                         capture_output=True, text=True)
    used = int(out.stdout.strip().splitlines()[-1].strip().rstrip("%"))
    return 100 - used


def fetch_secret_env():
    """Run SECRETS_CMD, map its JSON fields to env vars. Values are never
    printed or written anywhere. Returns an env dict, or exits via fail()
    with a needs_agent_offload handoff when the fetch cannot succeed."""
    fields = [s.strip() for s in os.environ.get("SECRET_FIELDS", "").split(",") if s.strip()]
    env_map = {}
    for pair in os.environ.get("SECRET_ENV_MAP", "").split(","):
        pair = pair.strip()
        if "=" in pair:
            k, v = pair.split("=", 1)
            env_map[k.strip()] = v.strip()
    if not SECRETS_CMD:
        return dict(os.environ)
    out = subprocess.run(SECRETS_CMD, shell=True, capture_output=True, text=True)
    if out.returncode != 0:
        fail("Below the free-space floor and the unattended watcher could "
             "not fetch storage credentials (secret stores are often bound "
             "to an interactive session) — the backstop must run the "
             "offload itself", needs_agent_offload=True)
    try:
        data = json.loads(out.stdout)
    except Exception:
        fail("Secrets command response was not JSON")
    env = dict(os.environ)
    for name in fields:
        v = data.get(name)
        if isinstance(v, dict):
            v = v.get("computed") or v.get("raw")
        if not v:
            fail(f"Credential field {name} not present in secrets response")
        env[env_map.get(name, name)] = v
    return env


def main():
    pct = free_pct()
    if pct >= FLOOR:
        if os.path.exists(FAILURE):
            os.remove(FAILURE)
        write(LASTRUN, {"job": "space-watch", "last_run_utc": now_iso(),
                        "status": "ok", "free_pct_before": pct,
                        "free_pct_after": pct, "offloaded_count": 0})
        sys.exit(0)

    if not OFFLOAD_CMD:
        fail("Below the free-space floor but OFFLOAD_CMD is not configured",
             free_pct=pct, largest_dirs=largest_dirs(),
             needs_agent_offload=True)

    env = fetch_secret_env()
    run = subprocess.run(OFFLOAD_CMD, shell=True, env=env,
                         capture_output=True, text=True)

    # The offload command reports its result as a final JSON line:
    # {"free_pct_before": N, "free_pct_after": M, "offloaded": [...]}
    summary = None
    for line in reversed(run.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                summary = json.loads(line)
                break
            except Exception:
                continue

    if run.returncode == 0 and summary is not None:
        if os.path.exists(FAILURE):
            os.remove(FAILURE)
        offloaded = summary.get("offloaded") or []
        write(LASTRUN, {"job": "space-watch", "last_run_utc": now_iso(),
                        "status": "ok",
                        "free_pct_before": summary.get("free_pct_before"),
                        "free_pct_after": summary.get("free_pct_after"),
                        "offloaded_count": len(offloaded)})
        if offloaded:
            write(NOTICE, {"job": "space-watch", "at_utc": now_iso(),
                           "offloaded": offloaded,
                           "free_pct_before": summary.get("free_pct_before"),
                           "free_pct_after": summary.get("free_pct_after")})
        sys.exit(0)

    if run.returncode == 2:
        # Offload command's convention: still below the floor after
        # exhausting candidates — hand the options to the backstop.
        fail("Still below the free-space floor after exhausting offload "
             "candidates", free_pct_after=(summary or {}).get("free_pct_after"),
             largest_dirs=largest_dirs())

    tail = (run.stdout + "\n" + run.stderr).strip().splitlines()
    fail("Offload command exited %d" % run.returncode, output_tail=tail[-10:])


if __name__ == "__main__":
    main()
