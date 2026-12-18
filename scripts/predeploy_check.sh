#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT

echo "[1/6] Checking Python syntax..."
python3 -m py_compile "$ROOT/scripts/feed_schema.py" "$ROOT/scripts/generate.py" "$ROOT/scripts/seed_published_projects.py"

echo "[2/6] Checking static files, noindex meta tags, and robots.txt..."
for f in index.html list.html constellation.html config.js robots.txt styles.css common.js map.js list.js constellation.js; do
  if [ ! -f "$ROOT/public/$f" ]; then
    echo "FAIL: missing public/$f" >&2
    exit 1
  fi
done
for html in index.html list.html constellation.html; do
  if ! grep -qi '<meta name="robots" content="noindex, nofollow">' "$ROOT/public/$html"; then
    echo "FAIL: public/$html missing noindex, nofollow meta tag" >&2
    exit 1
  fi
done
if ! grep -q '^User-agent: \*$' "$ROOT/public/robots.txt" || ! grep -q '^Disallow: /$' "$ROOT/public/robots.txt"; then
  echo "FAIL: public/robots.txt invalid" >&2
  exit 1
fi

echo "[3/6] Building and running fixture tests (sanitization, allowlists, schema)..."
FIX_AGENTS="$TMPD/fixture_agents"
cp -r "$ROOT/tests/fixtures/agents" "$FIX_AGENTS"
FIX_DB="$TMPD/fixture_index.db"
python3 - "$FIX_DB" <<'PY'
import sqlite3, sys, time
now_ms = int(time.time() * 1000)
conn = sqlite3.connect(sys.argv[1])
conn.execute("""
CREATE TABLE messages (
  id INTEGER PRIMARY KEY,
  agent_id TEXT NOT NULL,
  entry_id TEXT NOT NULL,
  role TEXT NOT NULL,
  timestamp_ms INTEGER NOT NULL,
  body TEXT NOT NULL,
  seq INTEGER,
  in_main_chat INTEGER NOT NULL
)
""")
conn.execute(
  "INSERT INTO messages VALUES (1, 'aaaaaaaa-1111-2222-3333-444444444444', 'e1', 'assistant', ?, 'SECRET_NEVER_LEAK_sk-1234567890abcdef', 1, 1)",
  (now_ms - 120000,)
)
conn.execute(
  "INSERT INTO messages VALUES (2, 'bbbbbbbb-1111-2222-3333-444444444444', 'e2', 'user', ?, 'https://private.example.com/secret?token=abc', 1, 1)",
  (now_ms - 3600000,)
)
conn.commit()
conn.close()
PY

FIX_OUT="$TMPD/fixture_status.json"
BOT_MAP_AGENTS_ROOT="$FIX_AGENTS" \
BOT_MAP_INDEX_DB="$FIX_DB" \
BOT_MAP_CLUSTERS="$ROOT/tests/fixtures/clusters.json" \
BOT_MAP_PROJECTS="$ROOT/tests/fixtures/projects.json" \
BOT_MAP_PUBLISHED_PROJECTS="$ROOT/tests/fixtures/published_projects.json" \
BOT_MAP_OUT="$FIX_OUT" \
python3 "$ROOT/scripts/generate.py"

python3 "$ROOT/scripts/feed_schema.py" "$FIX_OUT" --published-projects "$ROOT/tests/fixtures/published_projects.json"

python3 - "$FIX_OUT" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], "r", encoding="utf-8"))
raw = json.dumps(data, ensure_ascii=False)
assert "SECRET_NEVER_LEAK" not in raw, "Message body leaked!"
assert "private.example.com" not in raw, "URL leaked!"
assert "/home/secret" not in raw, "Path leaked!"
bots = {b["id"]: b for b in data["bots"]}
assert bots["aaaaaaaa"]["name"] == "测试机器人", f"CJK name broken: {bots['aaaaaaaa']}"
assert bots["bbbbbbbb"]["name"] == "Unnamed bot", f"Forbidden name did not fallback: {bots['bbbbbbbb']}"
assert bots["bbbbbbbb"]["role"] == "General-purpose assistant", f"Forbidden role did not fallback: {bots['bbbbbbbb']}"
assert data["projects"] == [], "Unapproved project leaked!"
print("Fixture assertions passed.")
PY

echo "[4/6] Testing fail-closed duplicate canonical ID rejection..."
DUP_AGENTS="$TMPD/dup_agents"
cp -r "$FIX_AGENTS" "$DUP_AGENTS"
mkdir -p "$DUP_AGENTS/aaaaaaaa111122223333444444444444"
cp "$DUP_AGENTS/aaaaaaaa-1111-2222-3333-444444444444/profile.json" "$DUP_AGENTS/aaaaaaaa111122223333444444444444/profile.json"
if BOT_MAP_AGENTS_ROOT="$DUP_AGENTS" BOT_MAP_INDEX_DB="$FIX_DB" BOT_MAP_CLUSTERS="$ROOT/tests/fixtures/clusters.json" BOT_MAP_PROJECTS="$ROOT/tests/fixtures/projects.json" BOT_MAP_PUBLISHED_PROJECTS="$ROOT/tests/fixtures/published_projects.json" BOT_MAP_OUT="$TMPD/dup_out.json" python3 "$ROOT/scripts/generate.py" 2>/dev/null; then
  echo "FAIL: duplicate canonical ID was not rejected" >&2
  exit 1
fi
echo "Duplicate ID rejection passed."

echo "[5/6] Testing fail-closed >50% bot drop rejection..."
DROP_AGENTS="$TMPD/drop_agents"
mkdir -p "$DROP_AGENTS"
cp -r "$FIX_AGENTS/aaaaaaaa-1111-2222-3333-444444444444" "$DROP_AGENTS/"
python3 - "$TMPD/prev3.json" "$FIX_OUT" <<'PY'
import json, sys
d = json.load(open(sys.argv[2]))
d["bots"].append(dict(d["bots"][0], id="cccccccc"))
json.dump(d, open(sys.argv[1], "w"))
PY
if BOT_MAP_AGENTS_ROOT="$DROP_AGENTS" BOT_MAP_INDEX_DB="$FIX_DB" BOT_MAP_CLUSTERS="$ROOT/tests/fixtures/clusters.json" BOT_MAP_PROJECTS="$ROOT/tests/fixtures/projects.json" BOT_MAP_PUBLISHED_PROJECTS="$ROOT/tests/fixtures/published_projects.json" BOT_MAP_PREV_FEED="$TMPD/prev3.json" BOT_MAP_OUT="$TMPD/drop_out.json" python3 "$ROOT/scripts/generate.py" 2>/dev/null; then
  echo "FAIL: >50% bot drop was not rejected" >&2
  exit 1
fi
echo ">50% bot drop rejection passed."

echo "[6/6] Running generator against real agent-data into temp output and validating..."
REAL_OUT="$TMPD/real_status.json"
BOT_MAP_OUT="$REAL_OUT" BOT_MAP_ALLOW_DROP=1 python3 "$ROOT/scripts/generate.py"
python3 "$ROOT/scripts/feed_schema.py" "$REAL_OUT" --published-projects "$ROOT/published_projects.json"

echo "ALL PREDEPLOY CHECKS PASSED!"
