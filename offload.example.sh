#!/usr/bin/env bash
# Example offload command for space_watch.py.
#
# Contract:
#   - Copy candidate files/directories to remote storage.
#   - VERIFY each remote copy (e.g. `rclone check`) BEFORE removing the
#     local original. Never delete the only copy of anything.
#   - Print ONE final JSON line:
#       {"free_pct_before": N, "free_pct_after": M, "offloaded": ["path", ...]}
#   - Exit 0 on success; exit 2 if still below the floor after exhausting
#     candidates; any other non-zero exit is treated as a failure.
#
# Credentials arrive in the environment (space_watch.py maps them from
# your secrets command). Configure the remote via environment too:
#   OFFLOAD_REMOTE   rclone remote name, e.g. "s3remote"
#   OFFLOAD_BUCKET   bucket/prefix, e.g. "my-offload-bucket"
#   OFFLOAD_CANDIDATES  space-separated local paths eligible for offload
set -u

REMOTE="${OFFLOAD_REMOTE:?set OFFLOAD_REMOTE}"
BUCKET="${OFFLOAD_BUCKET:?set OFFLOAD_BUCKET}"
CANDIDATES="${OFFLOAD_CANDIDATES:?set OFFLOAD_CANDIDATES}"
FLOOR="${FREE_FLOOR_PCT:-30}"
WATCH="${WATCH_PATH:-$HOME}"

free_pct() { df -B1 --output=pcent "$WATCH" | tail -1 | tr -dc '0-9'; }
before=$((100 - $(free_pct)))
offloaded=()

for path in $CANDIDATES; do
  [ -e "$path" ] || continue
  name="$(echo "$path" | sed 's#^/##; s#/#_#g')"
  # Copy, then verify, then — and only then — remove the local copy.
  if rclone copy "$path" "$REMOTE:$BUCKET/$name" \
     && rclone check "$path" "$REMOTE:$BUCKET/$name"; then
    rm -rf "$path"
    offloaded+=("$path")
  fi
  now=$((100 - $(free_pct)))
  [ "$now" -ge "$FLOOR" ] && break
done

after=$((100 - $(free_pct)))
printf '{"free_pct_before": %s, "free_pct_after": %s, "offloaded": [%s]}\n' \
  "$before" "$after" \
  "$(printf '"%s",' "${offloaded[@]}" | sed 's/,$//')"
[ "$after" -ge "$FLOOR" ] && exit 0 || exit 2
