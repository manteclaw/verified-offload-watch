# verified-offload-watch

Keep a disk above a free-space floor **without ever deleting the only copy
of anything** — and without needing credentials on the happy path.

## The three rules

1. **Check first, credentials last.** While free space is at or above the
   floor (default 30%), a run needs no credentials at all and exits 0.
   Storage keys are fetched only when an offload is actually required.
2. **Verify before delete.** A local file is removed only after its remote
   copy verifies (`rclone check` in the example). A failed verification
   leaves the local file exactly where it was.
3. **Failure-file handoff.** Unattended processes often *cannot* fetch
   credentials — secret stores are commonly bound to an interactive or
   agent session, so a systemd timer gets nothing. Instead of failing
   silently, the watcher writes `space-watch.failure.json` with
   `needs_agent_offload: true` and the largest directories, so a
   privileged backstop (an agent run, a human, a different scheduler)
   can perform the offload and report what happened.

## How it works

```
timer (every 3h) ──► space_watch.py
                       ├─ free ≥ floor → last-run.json, exit 0 (no creds touched)
                       └─ free < floor → fetch creds (env / SECRETS_CMD)
                             ├─ fetch fails → failure.json (needs_agent_offload)
                             └─ run OFFLOAD_CMD → verify-before-delete offload
                                   ├─ ok → last-run.json (+ notice.json if files moved)
                                   └─ still below floor → failure.json + largest dirs
```

State lives in `STATE_DIR`:

| file | meaning |
|---|---|
| `space-watch.last-run.json` | every run: status + free % before/after |
| `space-watch.notice.json` | files were offloaded; backstop reports + clears |
| `space-watch.failure.json` | unfixable failure or handoff request |

## Setup

```bash
cp offload.example.sh offload.sh   # adapt: remote, bucket, candidates
export WATCH_PATH=/home/you
export FREE_FLOOR_PCT=30
export STATE_DIR=$PWD/state
export OFFLOAD_CMD=$PWD/offload.sh
# Option A: credentials already in the environment — nothing more to do.
# Option B: a secrets command that prints JSON:
export SECRETS_CMD="my-secrets-tool export --format json"
export SECRET_FIELDS="ACCESS_KEY,SECRET_KEY"
export SECRET_ENV_MAP="ACCESS_KEY=RCLONE_S3_ACCESS_KEY_ID,SECRET_KEY=RCLONE_S3_SECRET_ACCESS_KEY"

python3 space_watch.py
```

Credential values pass only through the child process environment. They
are never printed, logged, or written to any state file.

For unattended runs, adapt the units in `systemd/` (paths are
placeholders) and install with `systemctl enable --now space-watch.timer`.
Pair it with a low-frequency backstop that reads the state directory: it
reports notices, acts on `needs_agent_offload` failures, and otherwise
stays silent.

## The offload contract

Your `OFFLOAD_CMD` must:

- copy each candidate to remote storage and **verify before removing** the
  local copy;
- print one final JSON line:
  `{"free_pct_before": N, "free_pct_after": M, "offloaded": ["path", ...]}`;
- exit 0 on success, **2** if still below the floor after exhausting
  candidates, anything else = failure.

`offload.example.sh` implements this with rclone.

## Limits

- The watcher measures one filesystem (the one containing `WATCH_PATH`).
- Candidate selection is your policy, not the watcher's — pick paths that
  are safe to move (build artifacts, archives, caches), never live data
  you cannot reconstruct.
- Verification strength is whatever your offload command does; the
  example's `rclone check` compares sizes and hashes where available.

## License

MIT — see `LICENSE`.

---
<!-- manteclaw-funnel -->
**More from Manteclaw:** free MCP server with 100 tools (no API key) — add `https://manteclaw-mcp-lite.fly.dev/mcp` to your MCP client. Paid per-call x402 APIs (signed receipts, five chains): https://manteclaw-x402.fly.dev/ · Offline dev-tool bundles: [Protocol Dev Toolkit](https://payhip.com/b/ek1vQ) and more at https://payhip.com/Manteclaw
