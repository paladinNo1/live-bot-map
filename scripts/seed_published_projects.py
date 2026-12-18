#!/usr/bin/env python3
"""Helper to manage published_projects.json explicitly (never auto-approves)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect or explicitly approve project IDs for public map.")
    parser.add_argument("--projects", default=str(REPO_ROOT / "projects.json"))
    parser.add_argument("--published", default=str(REPO_ROOT / "published_projects.json"))
    parser.add_argument("--approve", action="append", default=[], help="Explicitly approve a project ID")
    parser.add_argument("--revoke", action="append", default=[], help="Revoke a project ID")
    args = parser.parse_args()

    projects_data = json.loads(Path(args.projects).read_text(encoding="utf-8"))
    known_ids = {p["id"] for p in projects_data.get("projects", []) if isinstance(p, dict) and "id" in p}

    pub_path = Path(args.published)
    current = set(json.loads(pub_path.read_text(encoding="utf-8"))) if pub_path.exists() else set()

    for pid in args.approve:
        if pid not in known_ids:
            raise SystemExit(f"ERROR: unknown project id {pid!r} (not in projects.json)")
        current.add(pid)
    for pid in args.revoke:
        current.discard(pid)

    updated = sorted(current)
    pub_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"published_projects.json: {updated}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
