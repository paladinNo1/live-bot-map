#!/usr/bin/env python3
"""Read-only, fail-closed public feed generator for Live Bot Map."""

from __future__ import annotations

import errno
import json
import os
import re
import shlex
import sqlite3
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import feed_schema  # noqa: E402

UUID_32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
UUID_36_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

O_NOATIME = getattr(os, "O_NOATIME", 0)
_noatime_fallbacks = 0


def open_ro_noatime(path: str | Path) -> int:
    """Open a regular file read-only with O_NOATIME, falling back to O_RDONLY on EPERM/EINVAL."""
    global _noatime_fallbacks
    flags = os.O_RDONLY | O_NOATIME
    try:
        return os.open(os.fspath(path), flags)
    except OSError as exc:
        if O_NOATIME and exc.errno in (errno.EPERM, errno.EINVAL):
            _noatime_fallbacks += 1
            return os.open(os.fspath(path), os.O_RDONLY)
        raise


def read_bytes_ro(path: str | Path, *, max_tail_bytes: int | None = None) -> bytes:
    """Read a regular non-symlink file read-only without updating atime."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise OSError(errno.EINVAL, "Not a regular file")
    fd = open_ro_noatime(path)
    try:
        if max_tail_bytes is not None and st.st_size > max_tail_bytes:
            os.lseek(fd, st.st_size - max_tail_bytes, os.SEEK_SET)
        chunks: list[bytes] = []
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            chunks.append(buf)
        return b"".join(chunks)
    finally:
        os.close(fd)


def copy_file_ro(src: Path, dst: Path) -> None:
    """Byte-copy a source file using O_NOATIME read-only open."""
    fd_in = open_ro_noatime(src)
    try:
        with open(dst, "wb") as fout:
            while True:
                buf = os.read(fd_in, 131072)
                if not buf:
                    break
                fout.write(buf)
    finally:
        os.close(fd_in)


def canonical_agent_id(folder_name: str) -> str | None:
    if UUID_32_RE.match(folder_name) or UUID_36_RE.match(folder_name):
        return folder_name.replace("-", "").lower()
    return None


def fmt_iso(ts_ms: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=tz).isoformat(timespec="seconds")


def parse_ts_ms(val: Any) -> int | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        v = float(val)
        if v <= 0:
            return None
        return int(v * 1000) if v < 1e11 else int(v)
    if isinstance(val, str) and val.strip():
        s = val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            return None
    return None


def map_audit_event(obj: dict[str, Any]) -> tuple[str, int] | None:
    """Map an audit.jsonl record strictly to a fixed allowlisted activity label."""
    ts_ms = (
        parse_ts_ms(obj.get("ts"))
        or parse_ts_ms(obj.get("timestamp_ms"))
        or parse_ts_ms(obj.get("timestamp"))
    )
    if ts_ms is None:
        return None

    ev_type = str(obj.get("type") or obj.get("event") or "").lower()
    tool_name = str(obj.get("tool") or "").lower()

    if ev_type == "shell_command" or tool_name in ("shell", "bash"):
        cmd = obj.get("command")
        label = "Ran a command"
        if isinstance(cmd, str) and cmd.strip():
            try:
                tokens = shlex.split(cmd.strip())
            except ValueError:
                tokens = cmd.strip().split()
            base = ""
            for tok in tokens:
                if "=" in tok and not tok.startswith("-"):
                    continue
                base = os.path.basename(tok).lower()
                break
            if base in ("python", "python3", "uv", "pip", "pip3"):
                label = "Running python"
            elif base in ("pytest", "jest", "vitest", "mocha"):
                label = "Running tests"
            elif base in ("node", "npm", "npx", "pnpm", "yarn", "bun", "tsx"):
                label = "Running node"
            elif base in ("git", "gh"):
                label = "Running git"
            elif base in ("make", "cargo", "go", "cmake", "tsc", "vite", "next"):
                label = "Running a build"
        return (label, ts_ms)

    if "routine" in ev_type or "automation" in ev_type or "cron" in ev_type:
        return ("Ran a routine", ts_ms)

    if "browser" in ev_type or "web" in ev_type or "fetch" in ev_type or "browser" in tool_name:
        target = str(obj.get("target") or obj.get("domain") or obj.get("url") or "").lower()
        if "github.com" in target:
            return ("Browsing github.com", ts_ms)
        return ("Browsing the web", ts_ms)

    if "reply" in ev_type or "message" in ev_type or "assistant" in ev_type:
        return ("Posted a reply", ts_ms)

    if ev_type:
        return ("Working", ts_ms)

    return None


def read_audit_tail(agent_dir: Path, tail_bytes: int) -> list[tuple[str, int]]:
    """Read tail of optional audit.jsonl and return [(allowlisted_label, ts_ms), ...]."""
    audit_path = agent_dir / "audit.jsonl"
    if not audit_path.exists():
        return []
    try:
        raw = read_bytes_ro(audit_path, max_tail_bytes=tail_bytes)
    except OSError:
        return []

    events: list[tuple[str, int]] = []
    lines = raw.splitlines()
    if len(raw) >= tail_bytes and lines:
        lines = lines[1:]
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line.decode("utf-8", errors="ignore"))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            mapped = map_audit_event(obj)
            if mapped is not None:
                events.append(mapped)
    return events


def read_automations(agent_dir: Path, now_ms: int) -> tuple[int, int, int | None]:
    """Return (routines_count, routine_runs_24h, last_routine_run_ms) from optional automations/."""
    auto_root = agent_dir / "automations"
    if not auto_root.is_dir():
        return (0, 0, None)
    routines_count = 0
    runs_24h = 0
    last_run_ms: int | None = None
    cutoff_24h = now_ms - 86_400_000

    try:
        entries = list(os.scandir(auto_root))
    except OSError:
        return (0, 0, None)

    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        adir = Path(entry.path)
        auto_json = adir / "automation.json"
        if auto_json.exists():
            try:
                data = json.loads(read_bytes_ro(auto_json).decode("utf-8"))
                if isinstance(data, dict):
                    enabled = data.get("enabled", True)
                    if enabled is not False:
                        routines_count += 1
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                pass
        runs_json = adir / "runs.json"
        if runs_json.exists():
            try:
                rdata = json.loads(read_bytes_ro(runs_json).decode("utf-8"))
                run_list = rdata if isinstance(rdata, list) else (rdata.get("runs", []) if isinstance(rdata, dict) else [])
                for r in run_list:
                    if not isinstance(r, dict):
                        continue
                    rts = (
                        parse_ts_ms(r.get("started_at"))
                        or parse_ts_ms(r.get("startedAt"))
                        or parse_ts_ms(r.get("timestamp_ms"))
                        or parse_ts_ms(r.get("ts"))
                    )
                    if rts is not None:
                        if rts >= cutoff_24h:
                            runs_24h += 1
                        if last_run_ms is None or rts > last_run_ms:
                            last_run_ms = rts
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                pass

    return (routines_count, runs_24h, last_run_ms)


def load_index_db_stats(
    db_path: Path,
    now_ms: int,
    explicit: bool,
) -> dict[str, dict[str, Any]]:
    """Copy search-index.db (+ wal/shm/journal) to temp dir and read ONLY agent_id, timestamp_ms, role."""
    if not db_path.exists():
        if explicit:
            raise RuntimeError("Explicit BOT_MAP_INDEX_DB does not exist")
        return {}

    st = os.lstat(db_path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise RuntimeError("BOT_MAP_INDEX_DB is not a regular file")

    stats: dict[str, dict[str, Any]] = {}
    cutoff_1h = now_ms - 3_600_000
    cutoff_24h = now_ms - 86_400_000
    cutoff_7d = now_ms - 7 * 86_400_000

    with tempfile.TemporaryDirectory(prefix="lbm_idx_") as tmpd:
        tmp_db = Path(tmpd) / "search-index.db"
        copy_file_ro(db_path, tmp_db)
        for suf in ("-wal", "-shm", "-journal"):
            side = Path(os.fspath(db_path) + suf)
            if side.exists():
                try:
                    sst = os.lstat(side)
                    if stat.S_ISREG(sst.st_mode) and not stat.S_ISLNK(sst.st_mode):
                        copy_file_ro(side, Path(os.fspath(tmp_db) + suf))
                except OSError:
                    pass

        conn = sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)
        try:
            cur = conn.cursor()
            rows = cur.execute(
                """
                SELECT
                    agent_id,
                    MAX(timestamp_ms) AS last_ts,
                    SUM(CASE WHEN timestamp_ms >= ? THEN 1 ELSE 0 END) AS c1h,
                    SUM(CASE WHEN timestamp_ms >= ? THEN 1 ELSE 0 END) AS c24h,
                    SUM(CASE WHEN timestamp_ms >= ? THEN 1 ELSE 0 END) AS c7d,
                    MAX(CASE WHEN role = 'assistant' THEN timestamp_ms ELSE NULL END) AS last_asst_ts,
                    MAX(CASE WHEN role = 'user' THEN timestamp_ms ELSE NULL END) AS last_user_ts
                FROM messages
                GROUP BY agent_id
                """,
                (cutoff_1h, cutoff_24h, cutoff_7d),
            ).fetchall()
            for agent_id, last_ts, c1h, c24h, c7d, last_asst_ts, last_user_ts in rows:
                cid = canonical_agent_id(str(agent_id))
                if not cid:
                    continue
                stats[cid] = {
                    "last_ts": int(last_ts) if last_ts is not None else None,
                    "messages_1h": int(c1h or 0),
                    "messages_24h": int(c24h or 0),
                    "messages_7d": int(c7d or 0),
                    "last_asst_ts": int(last_asst_ts) if last_asst_ts is not None else None,
                    "last_user_ts": int(last_user_ts) if last_user_ts is not None else None,
                }
        finally:
            conn.close()

    return stats


def discover_agents(agents_root: Path) -> list[dict[str, Any]]:
    """Discover all valid agent directories with readable regular profile.json."""
    if not agents_root.is_dir():
        raise RuntimeError("BOT_MAP_AGENTS_ROOT is not a readable directory")

    seen_canonical: set[str] = set()
    seen_public: set[str] = set()
    agents: list[dict[str, Any]] = []

    try:
        entries = sorted(os.scandir(agents_root), key=lambda e: e.name)
    except OSError as exc:
        raise RuntimeError(f"Failed to scan agents root: {exc.errno}") from exc

    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        cid = canonical_agent_id(entry.name)
        if cid is None:
            continue
        pub_id = cid[:8]
        if cid in seen_canonical:
            raise RuntimeError(f"Duplicate canonical agent ID detected: {pub_id}")
        if pub_id in seen_public:
            raise RuntimeError(f"Duplicate 8-char public agent ID detected: {pub_id}")

        adir = Path(entry.path)
        profile_path = adir / "profile.json"
        if not profile_path.exists():
            continue
        try:
            raw = read_bytes_ro(profile_path)
            profile = json.loads(raw.decode("utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"Unreadable or invalid profile.json for agent {pub_id}") from exc

        if not isinstance(profile, dict):
            raise RuntimeError(f"profile.json is not a JSON object for agent {pub_id}")

        seen_canonical.add(cid)
        seen_public.add(pub_id)
        agents.append({
            "canonical_id": cid,
            "public_id": pub_id,
            "dir": adir,
            "profile": profile,
        })

    if not agents:
        raise RuntimeError("Zero agents discovered; refusing to publish empty feed")

    return agents


def load_clusters(path: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_clusters = data.get("clusters", []) if isinstance(data, dict) else []
    clusters: list[dict[str, Any]] = []
    bot_to_cluster: dict[str, str] = {}
    has_other = False
    for c in raw_clusters:
        cid = str(c["id"]).strip()
        if cid == "other":
            has_other = True
        name = feed_schema.sanitize_text(c.get("name"), max_len=60, fallback=cid)
        color = str(c.get("color", "#94a3b8")).strip()
        clusters.append({
            "id": cid,
            "name": name,
            "color": color,
            "bot_count": 0,
            "active_24h_count": 0,
        })
        for bid in c.get("bots", []):
            if isinstance(bid, str):
                bot_to_cluster[bid.lower()[:8]] = cid
    if not has_other:
        clusters.append({
            "id": "other",
            "name": "其他 / 未分组",
            "color": "#94a3b8",
            "bot_count": 0,
            "active_24h_count": 0,
        })
    return clusters, bot_to_cluster


def load_projects(projects_path: Path, published_path: Path) -> tuple[list[dict[str, Any]], set[str]]:
    pub_raw = json.loads(published_path.read_text(encoding="utf-8"))
    if not isinstance(pub_raw, list) or not all(isinstance(x, str) for x in pub_raw):
        raise RuntimeError("published_projects.json must be a JSON array of project ID strings")
    allowed = set(pub_raw)

    proj_raw = json.loads(projects_path.read_text(encoding="utf-8"))
    items = proj_raw.get("projects", []) if isinstance(proj_raw, dict) else []
    out: list[dict[str, Any]] = []
    for p in items:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id", "")).strip()
        if pid not in allowed:
            continue
        name = feed_schema.sanitize_text(p.get("name"), max_len=40, fallback=pid)
        color = str(p.get("color", "#38bdf8")).strip()
        pbots = [str(b).lower()[:8] for b in p.get("bots", []) if isinstance(b, str)]
        out.append({"id": pid, "name": name, "color": color, "bots": pbots})
    return out, allowed


def check_output_target(out_path: Path, agents_root: Path) -> None:
    """Refuse symlink, hardlink, or target inside the source agents tree."""
    resolved_agents = agents_root.resolve()
    resolved_parent = out_path.parent.resolve()
    if resolved_parent == resolved_agents or resolved_agents in resolved_parent.parents:
        raise RuntimeError("Refusing to write output inside BOT_MAP_AGENTS_ROOT")
    if out_path.exists() or out_path.is_symlink():
        st = os.lstat(out_path)
        if stat.S_ISLNK(st.st_mode):
            raise RuntimeError("Refusing to overwrite symlink output target")
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("Refusing to overwrite non-regular output target")
        if st.st_nlink > 1:
            raise RuntimeError("Refusing to overwrite hardlinked output target")


def atomic_write_json(out_path: Path, payload: dict[str, Any]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".status_", suffix=".tmp", dir=os.fspath(out_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, out_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main() -> int:
    agents_root = Path(os.environ.get("BOT_MAP_AGENTS_ROOT", "/home/box/agent-data/agents"))
    explicit_db = "BOT_MAP_INDEX_DB" in os.environ
    index_db = Path(os.environ.get("BOT_MAP_INDEX_DB", "/home/box/agent-data/search-index.db"))
    clusters_path = Path(os.environ.get("BOT_MAP_CLUSTERS", REPO_ROOT / "clusters.json"))
    projects_path = Path(os.environ.get("BOT_MAP_PROJECTS", REPO_ROOT / "projects.json"))
    published_path = Path(os.environ.get("BOT_MAP_PUBLISHED_PROJECTS", REPO_ROOT / "published_projects.json"))
    out_path = Path(os.environ.get("BOT_MAP_OUT", REPO_ROOT / "state" / "status.json"))
    prev_feed_path = Path(os.environ.get("BOT_MAP_PREV_FEED", out_path))
    allow_drop = os.environ.get("BOT_MAP_ALLOW_DROP", "0") == "1"
    tz_name = os.environ.get("BOT_MAP_TZ", "Asia/Shanghai")
    tz_abbr = os.environ.get("BOT_MAP_TZ_ABBR", "UTC+8")
    audit_tail_bytes = int(os.environ.get("BOT_MAP_AUDIT_TAIL_BYTES", "300000"))

    tz = ZoneInfo(tz_name)
    now_ms = int(time.time() * 1000)

    check_output_target(out_path, agents_root)

    clusters, bot_to_cluster = load_clusters(clusters_path)
    cluster_by_id = {c["id"]: c for c in clusters}
    projects, allowed_projects = load_projects(projects_path, published_path)
    bot_to_projects: dict[str, list[str]] = {}
    for p in projects:
        for bid in p["bots"]:
            bot_to_projects.setdefault(bid, []).append(p["id"])

    discovered = discover_agents(agents_root)
    db_stats = load_index_db_stats(index_db, now_ms, explicit=explicit_db)

    bots_out: list[dict[str, Any]] = []
    ticker_candidates: list[dict[str, Any]] = []

    pulsing_cutoff = now_ms - 600_000
    glowing_cutoff = now_ms - 86_400_000

    for item in discovered:
        cid = item["canonical_id"]
        pub_id = item["public_id"]
        profile = item["profile"]
        adir: Path = item["dir"]

        raw_name = profile.get("name") or profile.get("title") or ""
        name = feed_schema.sanitize_text(raw_name, max_len=48, fallback="Unnamed bot")
        raw_desc = profile.get("description") or profile.get("role") or ""
        role = feed_schema.sanitize_text(
            raw_desc,
            max_len=110,
            fallback="General-purpose assistant",
            take_first_sentence=True,
        )

        cluster_id = bot_to_cluster.get(pub_id, "other")
        if cluster_id not in cluster_by_id:
            cluster_id = "other"

        mstat = db_stats.get(cid, {})
        msg_last_ts: int | None = mstat.get("last_ts")
        last_asst_ts: int | None = mstat.get("last_asst_ts")
        last_user_ts: int | None = mstat.get("last_user_ts")
        m1h = int(mstat.get("messages_1h", 0))
        m24h = int(mstat.get("messages_24h", 0))
        m7d = int(mstat.get("messages_7d", 0))

        audit_events = read_audit_tail(adir, audit_tail_bytes)
        routines_count, routine_runs_24h, last_routine_ms = read_automations(adir, now_ms)

        best_ts: int | None = None
        best_label = "Idle"

        def consider(ts: int | None, label: str) -> None:
            nonlocal best_ts, best_label
            if ts is not None and (best_ts is None or ts > best_ts):
                best_ts = ts
                best_label = label

        if last_asst_ts is not None:
            consider(last_asst_ts, "Posted a reply")
        if last_user_ts is not None:
            consider(last_user_ts, "Last chatted with the owner")
        if msg_last_ts is not None and best_ts is None:
            consider(msg_last_ts, "Working")
        if last_routine_ms is not None:
            consider(last_routine_ms, "Ran a routine")
        for ev_label, ev_ts in audit_events:
            consider(ev_ts, ev_label)

        if best_ts is not None and best_ts >= pulsing_cutoff:
            state = "pulsing"
        elif best_ts is not None and best_ts >= glowing_cutoff:
            state = "glowing"
        else:
            state = "dim"
            if best_ts is None:
                best_label = "Idle"

        if best_ts is not None:
            ticker_candidates.append({
                "bot_id": pub_id,
                "bot_name": name,
                "cluster": cluster_id,
                "label": best_label,
                "ts_ms": best_ts,
                "ts_iso": fmt_iso(best_ts, tz),
            })

        seen_audit_ts: set[int] = {best_ts} if best_ts is not None else set()
        for ev_label, ev_ts in sorted(audit_events, key=lambda x: x[1], reverse=True):
            if ev_ts in seen_audit_ts:
                continue
            seen_audit_ts.add(ev_ts)
            ticker_candidates.append({
                "bot_id": pub_id,
                "bot_name": name,
                "cluster": cluster_id,
                "label": ev_label,
                "ts_ms": ev_ts,
                "ts_iso": fmt_iso(ev_ts, tz),
            })
            if len(seen_audit_ts) >= 3:
                break

        bot_projects = sorted(set(bot_to_projects.get(pub_id, [])) & allowed_projects)

        bots_out.append({
            "id": pub_id,
            "name": name,
            "role": role,
            "cluster": cluster_id,
            "state": state,
            "doing": best_label,
            "last_active_ms": best_ts,
            "last_active_iso": fmt_iso(best_ts, tz) if best_ts is not None else None,
            "messages_1h": m1h,
            "messages_24h": m24h,
            "messages_7d": m7d,
            "routines_count": routines_count,
            "routine_runs_24h": routine_runs_24h,
            "projects": bot_projects,
        })

        cluster_by_id[cluster_id]["bot_count"] += 1
        if state in ("pulsing", "glowing"):
            cluster_by_id[cluster_id]["active_24h_count"] += 1

    valid_bot_ids = {b["id"] for b in bots_out}
    for p in projects:
        p["bots"] = sorted(b for b in set(p["bots"]) if b in valid_bot_ids)

    cluster_order = {c["id"]: i for i, c in enumerate(clusters)}
    bots_out.sort(key=lambda b: (cluster_order.get(b["cluster"], 999), b["id"]))

    ticker_candidates.sort(key=lambda t: (-t["ts_ms"], t["bot_id"]))
    ticker_out = ticker_candidates[:24]

    payload: dict[str, Any] = {
        "version": 1,
        "generated_at": fmt_iso(now_ms, tz),
        "generated_at_ms": now_ms,
        "timezone": tz_name,
        "timezone_abbr": tz_abbr,
        "summary": {
            "total_bots": len(bots_out),
            "pulsing_bots": sum(1 for b in bots_out if b["state"] == "pulsing"),
            "active_24h_bots": sum(1 for b in bots_out if b["state"] in ("pulsing", "glowing")),
            "messages_1h": sum(b["messages_1h"] for b in bots_out),
            "messages_24h": sum(b["messages_24h"] for b in bots_out),
            "total_routines": sum(b["routines_count"] for b in bots_out),
        },
        "clusters": clusters,
        "bots": bots_out,
        "projects": projects,
        "ticker": ticker_out,
    }

    if not allow_drop and prev_feed_path.exists():
        try:
            prev_data = json.loads(prev_feed_path.read_text(encoding="utf-8"))
            prev_bots = prev_data.get("bots", []) if isinstance(prev_data, dict) else []
            if len(prev_bots) > 0 and len(bots_out) * 2 < len(prev_bots):
                raise RuntimeError(
                    f"Refusing publish: bot count dropped >50% ({len(prev_bots)} -> {len(bots_out)})"
                )
        except json.JSONDecodeError:
            pass

    schema_errors = feed_schema.validate_feed(payload, allowed_projects)
    if schema_errors:
        for err in schema_errors:
            print(f"SCHEMA_GATE_BLOCKED: {err}", file=sys.stderr)
        return 1

    atomic_write_json(out_path, payload)

    if _noatime_fallbacks > 0:
        print(f"INFO: O_NOATIME fallback to O_RDONLY count={_noatime_fallbacks}", file=sys.stderr)

    print(
        f"GENERATED: {len(bots_out)} bots "
        f"(pulsing={payload['summary']['pulsing_bots']}, "
        f"active_24h={payload['summary']['active_24h_bots']}, "
        f"msg_24h={payload['summary']['messages_24h']})"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
