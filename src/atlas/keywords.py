"""Search keywords per section (`atlas-keywords.yml`, project root, versioned).

The search is lexical: a section is found only when the question shares words
with it, and people ask in their own words ("Was kostet ein Schlag?" for a
section titled "Aktionspunkte"). Writing a few everyday keywords and typical
questions next to each section closes much of that gap. Measured on 573
sections and questions nobody had seen: the right section at rank one went
from 9 to 14 of 28, in the top five from 12 to 21.

atlas does not call a language model. The keywords come from the agent (or a
person): `atlas keywords todo` lists sections without keywords, the agent
writes `{anchor: "kw1 kw2 … | Question? Question?"}` to a JSON file, and
`atlas keywords import FILE` stores them with a hash of the section text, so
a section edited later shows up in `todo` again.

File format::

    combat#damage-calculation:
      keywords: "Schaden Treffer Rüstung Abzug | Wie viel Schaden macht ein Schlag?"
      hash: 3f2a9c1b0e
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

KEYWORDS_FILE = "atlas-keywords.yml"
TODO_TEXT_CHARS = 1200

_cache: dict[str, tuple[float, dict[str, dict]]] = {}


def path(root) -> Path:
    return Path(root) / KEYWORDS_FILE


def body_hash(body: str) -> str:
    return hashlib.sha1((body or "").encode("utf-8")).hexdigest()[:10]


def mtime(root) -> float:
    try:
        return path(root).stat().st_mtime
    except OSError:
        return 0.0


def load(root) -> dict[str, dict]:
    """`{anchor: {"keywords": str, "hash": str}}`; a plain string value is accepted too."""
    file = path(root)
    stamp = mtime(root)
    if not stamp:
        return {}
    cached = _cache.get(str(file))
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        import yaml

        data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    except Exception:
        data = {}
    mapping: dict[str, dict] = {}
    if isinstance(data, dict):
        for anchor, value in data.items():
            if isinstance(value, str):
                value = {"keywords": value, "hash": ""}
            if isinstance(value, dict) and str(value.get("keywords") or "").strip():
                mapping[str(anchor)] = {
                    "keywords": str(value["keywords"]).strip(),
                    "hash": str(value.get("hash") or ""),
                }
    _cache[str(file)] = (stamp, mapping)
    return mapping


def for_anchor(mapping: dict[str, dict], anchor: str) -> str:
    """Keywords for a section; split parts (`anchor~2`) share their section's."""
    entry = mapping.get(anchor.split("~")[0])
    return entry["keywords"] if entry else ""


def _sections(conn: sqlite3.Connection, doc: str | None = None):
    sql = "SELECT anchor, doc_id, heading, breadcrumb, body FROM sections WHERE part=1"
    params: list = []
    if doc:
        sql += " AND doc_id=?"
        params.append(doc)
    return conn.execute(sql + " ORDER BY path, line_start", params).fetchall()


def todo(conn: sqlite3.Connection, root, limit: int = 50, doc: str | None = None) -> dict:
    """Sections without keywords, or whose text changed since the keywords were written."""
    mapping = load(root)
    missing, changed = [], []
    for row in _sections(conn, doc):
        entry = mapping.get(row["anchor"])
        if entry and (not entry["hash"] or entry["hash"] == body_hash(row["body"])):
            continue
        item = {
            "anchor": row["anchor"],
            "heading": row["heading"],
            "breadcrumb": row["breadcrumb"] or "",
            "text": (row["body"] or "")[:TODO_TEXT_CHARS],
        }
        (changed if entry else missing).append(item)
    pending = changed + missing
    return {
        "total_sections": len(_sections(conn, doc)),
        "with_keywords": len(mapping),
        "pending": len(pending),
        "changed_since_written": len(changed),
        "sections": pending[:limit],
        "instructions": (
            "For each section write one string: 8-15 keywords a reader might search "
            "for that the heading does not already say (synonyms, everyday words, the "
            "English/German counterpart), then ' | ' and 2 short typical questions it "
            "answers. Save {anchor: string} as JSON and run: atlas keywords import FILE"
        ),
    }


def import_entries(conn: sqlite3.Connection, root, entries: dict) -> dict:
    """Store `{anchor: keywords}` with the current text hash. Unknown anchors are reported."""
    import yaml

    bodies = {row["anchor"]: row["body"] for row in _sections(conn)}
    current = dict(load(root))
    stored, unknown = 0, []
    for anchor, text in (entries or {}).items():
        anchor = str(anchor).strip()
        text = " ".join(str(text or "").split())
        if anchor not in bodies:
            unknown.append(anchor)
            continue
        if not text:
            continue
        current[anchor] = {"keywords": text, "hash": body_hash(bodies[anchor])}
        stored += 1
    ordered = {key: current[key] for key in sorted(current)}
    path(root).write_text(
        yaml.safe_dump(ordered, allow_unicode=True, sort_keys=False, width=1000),
        encoding="utf-8",
    )
    _cache.pop(str(path(root)), None)
    return {"stored": stored, "unknown_anchors": unknown, "file": KEYWORDS_FILE,
            "with_keywords": len(ordered)}


def status(conn: sqlite3.Connection, root) -> dict:
    """Coverage and staleness, for `atlas doctor` and `atlas keywords status`."""
    mapping = load(root)
    bodies = {row["anchor"]: row["body"] for row in _sections(conn)}
    orphaned = sorted(a for a in mapping if a not in bodies)
    changed = sorted(
        a for a, e in mapping.items()
        if a in bodies and e["hash"] and e["hash"] != body_hash(bodies[a])
    )
    return {
        "sections": len(bodies),
        "with_keywords": len(mapping) - len(orphaned),
        "changed_since_written": len(changed),
        "orphaned": orphaned[:20],
        "orphaned_count": len(orphaned),
    }
