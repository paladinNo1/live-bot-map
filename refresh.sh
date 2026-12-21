#!/usr/bin/env bash
# One-shot: regenerate state/status.json, then publish it to GitHub Pages (gh-pages branch)
# when $GH_PAGES_TOKEN is set. Skips publishing when the payload (excluding timestamps)
# is unchanged and the last successful publish is < 10 minutes old.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export BOT_MAP_TZ="${BOT_MAP_TZ:-Asia/Shanghai}"
export BOT_MAP_TZ_ABBR="${BOT_MAP_TZ_ABBR:-UTC+8}"
export DISPLAY_TZ="${DISPLAY_TZ:-Asia/Shanghai}"
export BOT_MAP_OUT="${BOT_MAP_OUT:-$ROOT/state/status.json}"

GH_REPO="${GH_PAGES_REPO:-paladinNo1/live-bot-map}"
GH_BRANCH="${GH_PAGES_BRANCH:-gh-pages}"
GH_PATH="${GH_PAGES_PATH:-status.json}"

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

if [ -n "${GH_PAGES_TOKEN:-}" ]; then
  # Publish via GitHub Contents API. The token reaches python only via the environment;
  # it is never echoed, logged, or written to disk.
  if ! RESULT="$(python3 - "$BOT_MAP_OUT" "$GH_REPO" "$GH_BRANCH" "$GH_PATH" <<'PY'
import base64, json, os, sys, urllib.error, urllib.request

src, repo, branch, path = sys.argv[1:5]
token = os.environ["GH_PAGES_TOKEN"]
api = f"https://api.github.com/repos/{repo}/contents/{path}"
headers = {
    "Authorization": f"Bearer {token}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "live-bot-map-refresh",
}

def call(method, url, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = dict(headers)
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            payload = {}
        return e.code, payload

with open(src, "rb") as f:
    new_bytes = f.read()

sha = None
st, cur = call("GET", f"{api}?ref={branch}")
if st == 200 and isinstance(cur, dict):
    sha = cur.get("sha")
    try:
        a = json.loads(base64.b64decode(cur.get("content", "")).decode("utf-8"))
        b = json.loads(new_bytes.decode("utf-8"))
        for k in ("generated_at", "generated_at_ms"):
            a.pop(k, None)
            b.pop(k, None)
        if a == b and os.environ.get("FORCE_PUBLISH", "0") != "1":
            print("UNCHANGED")
            raise SystemExit(0)
    except (ValueError, UnicodeDecodeError):
        pass
elif st != 404:
    print(f"ERROR GET {st} {cur.get('message', '')}")
    raise SystemExit(1)

body = {
    "message": "Refresh live bot map status.json",
    "content": base64.b64encode(new_bytes).decode("ascii"),
    "branch": branch,
}
if sha:
    body["sha"] = sha
st, resp = call("PUT", api, body)
if st in (200, 201):
    print("OK " + ((resp.get("commit") or {}).get("sha", "")[:12]))
    raise SystemExit(0)
print(f"ERROR PUT {st} {resp.get('message', '')}")
raise SystemExit(1)
PY
)"; then
    echo "PUBLISH_FAILED: $RESULT" >&2
    exit 1
  fi

  printf '{"hash":"%s","ts":%s,"target":"gh-pages"}\n' "$NEW_HASH" "$NOW_SEC" > "$META_FILE"
  if [ "$RESULT" = "UNCHANGED" ]; then
    echo "PUBLISHED_GH_PAGES: remote status.json already current (payload unchanged); recorded publish (hash=${NEW_HASH:0:12})"
  else
    echo "PUBLISHED_GH_PAGES: $GH_REPO@$GH_BRANCH/$GH_PATH $RESULT (hash=${NEW_HASH:0:12})"
  fi
  exit 0
fi

echo "NEEDS_PUBLISH: $BOT_MAP_OUT hash=${NEW_HASH:0:12} ts=$NOW_SEC"
