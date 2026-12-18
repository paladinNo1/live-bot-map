#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export BOT_MAP_TZ="${BOT_MAP_TZ:-Asia/Shanghai}"
export BOT_MAP_TZ_ABBR="${BOT_MAP_TZ_ABBR:-UTC+8}"
export DISPLAY_TZ="${DISPLAY_TZ:-Asia/Shanghai}"
export BOT_MAP_OUT="${BOT_MAP_OUT:-$ROOT/state/status.json}"

mkdir -p "$ROOT/state"

python3 "$ROOT/scripts/generate.py"

NEW_HASH="$(python3 - "$BOT_MAP_OUT" <<'PY'
import hashlib, json, sys
with open(sys.argv[1], "r", encoding="utf-8") as f:
    data = json.load(f)
data.pop("generated_at", None)
data.pop("generated_at_ms", None)
canon = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
print(hashlib.sha256(canon).hexdigest())
PY
)"

META_FILE="$ROOT/state/.last_publish.json"
NOW_SEC="$(date +%s)"
FORCE_PUBLISH="${FORCE_PUBLISH:-0}"

if [ "$FORCE_PUBLISH" != "1" ] && [ -f "$META_FILE" ]; then
  SHOULD_SKIP="$(python3 - "$META_FILE" "$NEW_HASH" "$NOW_SEC" <<'PY'
import json, sys
try:
    meta = json.load(open(sys.argv[1], "r", encoding="utf-8"))
except Exception:
    print("0")
    raise SystemExit(0)
last_hash = meta.get("hash", "")
last_ts = int(meta.get("ts", 0))
now_ts = int(sys.argv[3])
print("1" if (last_hash == sys.argv[2] and (now_ts - last_ts) < 600) else "0")
PY
)"
  if [ "$SHOULD_SKIP" = "1" ]; then
    echo "SKIP_PUBLISH: payload unchanged and last publish < 10m ago (hash=${NEW_HASH:0:12})"
    exit 0
  fi
fi

if [ -n "${BLOB_UPLOAD_URL:-}" ] && [ -n "${BLOB_READ_WRITE_TOKEN:-}" ]; then
  curl -fsS -X PUT "$BLOB_UPLOAD_URL" \
    -H "Authorization: Bearer $BLOB_READ_WRITE_TOKEN" \
    -H "Content-Type: application/json; charset=utf-8" \
    --data-binary "@$BOT_MAP_OUT" >/dev/null
  printf '{"hash":"%s","ts":%s,"target":"blob"}\n' "$NEW_HASH" "$NOW_SEC" > "$META_FILE"
  echo "PUBLISHED_BLOB: hash=${NEW_HASH:0:12}"
  exit 0
fi

if [ "${SYNC_PUBLIC:-0}" = "1" ]; then
  cp "$BOT_MAP_OUT" "$ROOT/public/status.json"
fi

echo "NEEDS_PUBLISH: $BOT_MAP_OUT hash=${NEW_HASH:0:12} ts=$NOW_SEC"
