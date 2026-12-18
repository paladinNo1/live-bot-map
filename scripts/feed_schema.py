#!/usr/bin/env python3
"""Fail-closed schema validator and text sanitizer for Live Bot Map public feed."""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from typing import Any

ALLOWED_ACTIVITY_LABELS: frozenset[str] = frozenset({
    "Posted a reply",
    "Ran a command",
    "Running python",
    "Running node",
    "Running git",
    "Running tests",
    "Running a build",
    "Browsing github.com",
    "Browsing the web",
    "Ran a routine",
    "Last chatted with the owner",
    "Working",
    "Idle",
})

HEX8_RE = re.compile(r"^[0-9a-f]{8}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")

# Forbidden patterns: URLs, emails, filesystem paths, query strings, tokens/secrets
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url", re.compile(r"(?i)\b(?:https?|ftp|file|ssh|ws|wss)://")),
    ("www", re.compile(r"(?i)\bwww\.[a-z0-9-]+\.[a-z]{2,}")),
    ("email", re.compile(r"(?i)[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}")),
    ("unix_path", re.compile(r"(?:^|[\s(\"'=])/(?:home|Users|var|etc|tmp|opt|usr|workspace|cursor|root|mnt|srv|private)/")),
    ("home_path", re.compile(r"(?:^|[\s(\"'=])~/[^\s]+")),
    ("win_path", re.compile(r"(?i)\b[a-z]:\\[^\s]+")),
    ("query_string", re.compile(r"\?[a-zA-Z0-9_]+=[a-zA-Z0-9_%+-]+")),
    ("token_prefix", re.compile(r"\b(?:sk-[a-zA-Z0-9]{12,}|ghp_[a-zA-Z0-9]{20,}|gho_[a-zA-Z0-9]{20,}|github_pat_[a-zA-Z0-9_]{20,}|xox[baprs]-[a-zA-Z0-9-]{10,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{16,})")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("secret_word", re.compile(r"(?i)\b(?:password|passwd|secret_key|api_key|apikey|access_token|private_key|client_secret)\b")),
)

TOP_LEVEL_KEYS = frozenset({
    "version",
    "generated_at",
    "generated_at_ms",
    "timezone",
    "timezone_abbr",
    "summary",
    "clusters",
    "bots",
    "projects",
    "ticker",
})

SUMMARY_KEYS = frozenset({
    "total_bots",
    "pulsing_bots",
    "active_24h_bots",
    "messages_1h",
    "messages_24h",
    "total_routines",
})

CLUSTER_KEYS = frozenset({"id", "name", "color", "bot_count", "active_24h_count"})

BOT_KEYS = frozenset({
    "id",
    "name",
    "role",
    "cluster",
    "state",
    "doing",
    "last_active_ms",
    "last_active_iso",
    "messages_1h",
    "messages_24h",
    "messages_7d",
    "routines_count",
    "routine_runs_24h",
    "projects",
})

PROJECT_KEYS = frozenset({"id", "name", "color", "bots"})
TICKER_KEYS = frozenset({"bot_id", "bot_name", "cluster", "label", "ts_ms", "ts_iso"})
VALID_STATES = frozenset({"pulsing", "glowing", "dim"})


def has_forbidden_content(text: str) -> str | None:
    """Return the name of the first matched forbidden pattern, or None if clean."""
    if not isinstance(text, str):
        return "non_string"
    for name, pattern in FORBIDDEN_PATTERNS:
        if pattern.search(text):
            return name
    return None


def _is_allowed_char(ch: str) -> bool:
    """Allow printable Unicode (including CJK, Latin, punctuation, symbols) and spaces; reject control/format/surrogate."""
    if ch == " ":
        return True
    cat = unicodedata.category(ch)
    if cat[0] in ("C",):
        return False
    if cat[0] == "Z" and ch != " ":
        return False
    return True


def has_visible_chars(text: str) -> bool:
    return any(unicodedata.category(ch)[0] in ("L", "N") for ch in text)


def first_sentence(raw: str) -> str:
    """Extract the first sentence from owner-written text, supporting English and CJK punctuation."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    s = re.split(r"[\r\n]+", s, maxsplit=1)[0].strip()
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in s)
    if has_cjk:
        m = re.search(r"([。！？])", s)
    else:
        m = re.search(r"([.!?](?:\s|$))", s)
    if m:
        end_idx = m.end(1)
        s = s[:end_idx].strip()
    return s


def sanitize_text(
    raw: Any,
    *,
    max_len: int,
    fallback: str,
    take_first_sentence: bool = False,
) -> str:
    """Sanitize owner-written text with strict length, visible-char, and forbidden-pattern checks."""
    if not isinstance(raw, str):
        return fallback
    text = first_sentence(raw) if take_first_sentence else raw
    text = re.sub(r"\s+", " ", text).strip()
    text = "".join(ch for ch in text if _is_allowed_char(ch)).strip()
    if not text or not has_visible_chars(text):
        return fallback
    if has_forbidden_content(text) is not None:
        return fallback
    if len(text) > max_len:
        trimmed = text[: max_len - 1].rstrip(" ,;:-/，、；：")
        text = (trimmed + "…") if trimmed else text[:max_len]
    if not has_visible_chars(text) or has_forbidden_content(text) is not None:
        return fallback
    return text


def _check_keys(obj: dict[str, Any], allowed: frozenset[str], ctx: str, errors: list[str]) -> None:
    actual = set(obj.keys())
    missing = allowed - actual
    extra = actual - allowed
    if missing:
        errors.append(f"{ctx}: missing keys {sorted(missing)}")
    if extra:
        errors.append(f"{ctx}: unexpected keys {sorted(extra)}")


def _check_int(val: Any, ctx: str, errors: list[str], *, min_val: int = 0) -> None:
    if isinstance(val, bool) or not isinstance(val, int) or val < min_val:
        errors.append(f"{ctx}: expected int >= {min_val}, got {val!r}")


def _check_clean_str(val: Any, ctx: str, errors: list[str], *, max_len: int, allow_empty: bool = False) -> None:
    if not isinstance(val, str):
        errors.append(f"{ctx}: expected str, got {type(val).__name__}")
        return
    if not allow_empty and not val:
        errors.append(f"{ctx}: empty string")
        return
    if len(val) > max_len:
        errors.append(f"{ctx}: exceeds max length {max_len} (got {len(val)})")
    bad = has_forbidden_content(val)
    if bad is not None:
        errors.append(f"{ctx}: contains forbidden pattern ({bad})")


def validate_feed(payload: Any, allowed_projects: set[str] | frozenset[str]) -> list[str]:
    """Validate the entire public feed payload. Returns a list of errors (empty means valid)."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["root: expected JSON object"]

    _check_keys(payload, TOP_LEVEL_KEYS, "root", errors)

    if payload.get("version") != 1:
        errors.append(f"root.version: expected 1, got {payload.get('version')!r}")
    _check_clean_str(payload.get("generated_at"), "root.generated_at", errors, max_len=40)
    _check_int(payload.get("generated_at_ms"), "root.generated_at_ms", errors, min_val=1)
    _check_clean_str(payload.get("timezone"), "root.timezone", errors, max_len=64)
    _check_clean_str(payload.get("timezone_abbr"), "root.timezone_abbr", errors, max_len=16)

    summary = payload.get("summary")
    if not isinstance(summary, dict):
        errors.append("summary: expected object")
    else:
        _check_keys(summary, SUMMARY_KEYS, "summary", errors)
        for k in SUMMARY_KEYS:
            _check_int(summary.get(k), f"summary.{k}", errors)

    clusters = payload.get("clusters")
    cluster_ids: set[str] = set()
    if not isinstance(clusters, list) or not clusters:
        errors.append("clusters: expected non-empty list")
    else:
        for i, c in enumerate(clusters):
            ctx = f"clusters[{i}]"
            if not isinstance(c, dict):
                errors.append(f"{ctx}: expected object")
                continue
            _check_keys(c, CLUSTER_KEYS, ctx, errors)
            cid = c.get("id")
            if not isinstance(cid, str) or not SLUG_RE.match(cid):
                errors.append(f"{ctx}.id: invalid slug {cid!r}")
            elif cid in cluster_ids:
                errors.append(f"{ctx}.id: duplicate cluster id {cid!r}")
            else:
                cluster_ids.add(cid)
            _check_clean_str(c.get("name"), f"{ctx}.name", errors, max_len=60)
            color = c.get("color")
            if not isinstance(color, str) or not COLOR_RE.match(color):
                errors.append(f"{ctx}.color: invalid hex color {color!r}")
            _check_int(c.get("bot_count"), f"{ctx}.bot_count", errors)
            _check_int(c.get("active_24h_count"), f"{ctx}.active_24h_count", errors)

    projects = payload.get("projects")
    project_ids: set[str] = set()
    if not isinstance(projects, list):
        errors.append("projects: expected list")
    else:
        for i, p in enumerate(projects):
            ctx = f"projects[{i}]"
            if not isinstance(p, dict):
                errors.append(f"{ctx}: expected object")
                continue
            _check_keys(p, PROJECT_KEYS, ctx, errors)
            pid = p.get("id")
            if not isinstance(pid, str) or not SLUG_RE.match(pid):
                errors.append(f"{ctx}.id: invalid slug {pid!r}")
            elif pid not in allowed_projects:
                errors.append(f"{ctx}.id: project {pid!r} not in published_projects allowlist")
            elif pid in project_ids:
                errors.append(f"{ctx}.id: duplicate project id {pid!r}")
            else:
                project_ids.add(pid)
            _check_clean_str(p.get("name"), f"{ctx}.name", errors, max_len=40)
            color = p.get("color")
            if not isinstance(color, str) or not COLOR_RE.match(color):
                errors.append(f"{ctx}.color: invalid hex color {color!r}")
            pbots = p.get("bots")
            if not isinstance(pbots, list) or not all(isinstance(b, str) and HEX8_RE.match(b) for b in pbots):
                errors.append(f"{ctx}.bots: expected list of 8-hex bot ids")

    bots = payload.get("bots")
    bot_ids: set[str] = set()
    if not isinstance(bots, list) or not bots:
        errors.append("bots: expected non-empty list")
    else:
        for i, b in enumerate(bots):
            ctx = f"bots[{i}]"
            if not isinstance(b, dict):
                errors.append(f"{ctx}: expected object")
                continue
            _check_keys(b, BOT_KEYS, ctx, errors)
            bid = b.get("id")
            if not isinstance(bid, str) or not HEX8_RE.match(bid):
                errors.append(f"{ctx}.id: expected 8 lowercase hex chars, got {bid!r}")
            elif bid in bot_ids:
                errors.append(f"{ctx}.id: duplicate bot id {bid!r}")
            else:
                bot_ids.add(bid)
            _check_clean_str(b.get("name"), f"{ctx}.name", errors, max_len=48)
            _check_clean_str(b.get("role"), f"{ctx}.role", errors, max_len=110)
            bcluster = b.get("cluster")
            if not isinstance(bcluster, str) or bcluster not in cluster_ids:
                errors.append(f"{ctx}.cluster: unknown cluster {bcluster!r}")
            bstate = b.get("state")
            if bstate not in VALID_STATES:
                errors.append(f"{ctx}.state: invalid state {bstate!r}")
            doing = b.get("doing")
            if doing not in ALLOWED_ACTIVITY_LABELS:
                errors.append(f"{ctx}.doing: non-allowlisted label {doing!r}")
            la_ms = b.get("last_active_ms")
            if la_ms is not None:
                _check_int(la_ms, f"{ctx}.last_active_ms", errors, min_val=0)
            la_iso = b.get("last_active_iso")
            if la_iso is not None:
                _check_clean_str(la_iso, f"{ctx}.last_active_iso", errors, max_len=40)
            for k in ("messages_1h", "messages_24h", "messages_7d", "routines_count", "routine_runs_24h"):
                _check_int(b.get(k), f"{ctx}.{k}", errors)
            bprojs = b.get("projects")
            if not isinstance(bprojs, list):
                errors.append(f"{ctx}.projects: expected list")
            else:
                for pid in bprojs:
                    if pid not in allowed_projects or pid not in project_ids:
                        errors.append(f"{ctx}.projects: unapproved project {pid!r}")

    ticker = payload.get("ticker")
    if not isinstance(ticker, list):
        errors.append("ticker: expected list")
    else:
        for i, t in enumerate(ticker):
            ctx = f"ticker[{i}]"
            if not isinstance(t, dict):
                errors.append(f"{ctx}: expected object")
                continue
            _check_keys(t, TICKER_KEYS, ctx, errors)
            if t.get("bot_id") not in bot_ids:
                errors.append(f"{ctx}.bot_id: unknown bot {t.get('bot_id')!r}")
            _check_clean_str(t.get("bot_name"), f"{ctx}.bot_name", errors, max_len=48)
            if t.get("cluster") not in cluster_ids:
                errors.append(f"{ctx}.cluster: unknown cluster {t.get('cluster')!r}")
            if t.get("label") not in ALLOWED_ACTIVITY_LABELS:
                errors.append(f"{ctx}.label: non-allowlisted label {t.get('label')!r}")
            _check_int(t.get("ts_ms"), f"{ctx}.ts_ms", errors, min_val=1)
            _check_clean_str(t.get("ts_iso"), f"{ctx}.ts_iso", errors, max_len=40)

    try:
        serialized = json.dumps(payload, ensure_ascii=False)
        bad = has_forbidden_content(serialized)
        if bad is not None:
            errors.append(f"serialized_payload: contains forbidden pattern ({bad})")
    except Exception as exc:
        errors.append(f"serialized_payload: json encode failed ({exc})")

    return errors


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Usage: feed_schema.py <status.json> [--published-projects <published_projects.json>]", file=sys.stderr)
        return 2
    feed_path = argv[1]
    pub_path = None
    if len(argv) >= 4 and argv[2] == "--published-projects":
        pub_path = argv[3]

    allowed_projects: set[str] = set()
    if pub_path:
        with open(pub_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            print("ERROR: published_projects.json must be a JSON list of strings", file=sys.stderr)
            return 1
        allowed_projects = set(data)

    with open(feed_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    errs = validate_feed(payload, allowed_projects)
    if errs:
        for e in errs:
            print(f"SCHEMA_ERROR: {e}", file=sys.stderr)
        return 1
    print(f"OK: schema valid ({len(payload['bots'])} bots, {len(payload['clusters'])} clusters, {len(payload['projects'])} projects, {len(payload['ticker'])} ticker items)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
