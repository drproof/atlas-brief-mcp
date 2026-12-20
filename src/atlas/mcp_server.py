"""MCP server (stdio) exposing the project documentation index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__, search as search_mod
from .config import find_root
from .indexer import ensure_fresh, open_index

INSTRUCTIONS = (
    "This server tracks the project's Work Orders and checks that delivered code is "
    "actually wired up; it also indexes the design and architecture documentation. "
    "READING: atlas_where returns a ~60-token pointer to a doc section (then "
    "atlas_read(anchor) for its text). Your own Grep/Read on the specific file finds "
    "sections just as well (measured): use whichever is cheaper, but never read whole "
    "folders of Markdown. Never read .atlas/cache directly: it is overwritten on the "
    "next sync. Before relying on an atlas_where result, check that its heading fits "
    "the question; if it has confidence 'low' or an off-topic heading, retry with "
    "synonyms=[...] (the docs' likely wording) or search the files yourself. "
    "ROLE SPLIT: Synced Google Docs (.atlas/cache) are read-only design sources (GDD); "
    "local Git Markdown (docs/ARCHITECTURE.md) is the authoritative single source of truth "
    "for Work Orders and `- [x]` checklist steps; Google Sheets hold balancing tables. "
    "PLANNING: use atlas_plan to create a new open Work Order with `- [ ]` steps in "
    "docs/ARCHITECTURE.md (it automatically links the matching spec anchor via atlas_where). "
    "WRITING: call atlas_set_status and atlas_publish only after tests are green — "
    "marking something done is the last step, never the first. Design prose, formulas "
    "and Google Docs are read-only; autonomous writes are limited to local Work Order "
    "status markers/checkboxes and spreadsheet rows. "
    "NEVER write balancing values as a cell coordinate (C14): atlas_sheet_update takes "
    "a row_key plus column name and computes the cell itself. "
    # --- Directness: prevents 15-call chains for one question ---
    "DIRECTNESS: one matching tool answers the question in ONE call. "
    "Work order status = atlas_status. Symbol/file = atlas_code_find. "
    "Do NOT additionally run `list tools`, the CLI, the MCP sources or the index to "
    "confirm a result: the tools read the same source files you would. "
    "A second call is justified only if the first returned an error or no match. "
    "WIRING GATE: verify_symbols counts production callers only — calls from test "
    "files and bare string mentions do not count, so a test alone never closes a "
    "Work Order. "
    "Status and diagnostics are separate: atlas_status returns the work orders, "
    "`atlas doctor` (CLI only, not an MCP tool) checks index health."
)

mcp = FastMCP("atlas", instructions=INSTRUCTIONS)
# FastMCP takes no version argument and would announce the `mcp` library's own
# version in `serverInfo` — clients then show "atlas 1.30.0" for atlas 0.8.x.
mcp._mcp_server.version = __version__

_READ_ONLY_LOCAL = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

_root: Path | None = None
_conn = None


def configure(root: str | Path | None = None) -> None:
    """Set the project root (the CLI uses this for --root)."""
    global _root, _conn
    _root = find_root(str(root) if root else None)
    _conn = None


def _state():
    global _root, _conn
    if _conn is None:
        if _root is None:
            _root = find_root()
        _conn = open_index(_root)
    return _root, _conn


def _health(fn):
    """Warning header when an invariant is violated (token scopes, unconfirmed write).

    When everything is fine the header is empty and the response is unchanged —
    the safety net then costs zero tokens.

    JSON responses stay JSON: the warning is attached as a `_health` field, not
    prepended. A prefix before `{…}` would break any agent that parses the answer.
    """
    import functools
    import json

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        text = fn(*args, **kwargs)
        from . import health as health_mod

        try:
            root, _conn = _state()
            note = health_mod.header(root)
        except Exception:
            note = ""
        if not note:
            return text

        if text.lstrip().startswith("{"):
            try:
                data = json.loads(text)
            except ValueError:
                return f"{note}\n{text}"
            data["_health"] = note
            return json.dumps(data, ensure_ascii=False, indent=2)
        return f"{note}\n{text}"

    return wrapper


def _fresh():
    root, conn = _state()
    from . import gdocs, normalize
    from .config import aliases_path

    normalize.load_aliases(aliases_path(root))
    gdocs.auto_sync(root, conn)
    ensure_fresh(conn, root)
    return root, conn


@mcp.tool(
    annotations=ToolAnnotations(
        title="Locate Documentation Section",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_where(
    topic: Annotated[
        str,
        Field(
            description=(
                "Natural-language question or topic keywords to locate in the project "
                "documentation (e.g. 'damage model', 'Where is dialogue branching described?'). "
                "Supports English and German terms with automatic stop-word removal and umlaut folding."
            ),
            min_length=1,
        ),
    ],
    synonyms: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Words the docs may use instead (search is lexical), e.g. 'power' -> "
                "['energy', 'fuse']. Pass them when a result is weak or off-topic."
            ),
        ),
    ] = None,
) -> str:
    """Locate the best-matching documentation section for a topic and return its pointer (~60 tokens) without full text.

    Use this tool FIRST for 'where is X documented?', 'which file covers Y?', or 'which section defines Z?'.
    Follow up with `atlas_read(anchor)` only if you need the section body. Grep on the specific file
    works just as well; use whichever is cheaper.

    Behavior & Output:
    - Read-only, deterministic BM25 lookup against the local SQLite FTS5 index (auto-refreshed before query).
    - Returns a JSON string with `{found: true, anchor, path, line, heading, breadcrumb, alternatives, read_with}` when matched,
      or `{found: false, hint}` when no section matches; `confidence: "low"` = weak match, retry with `synonyms`.
    """
    _, conn = _fresh()
    return search_mod.where(conn, topic, synonyms=synonyms)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Full-Text Documentation Search",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_search(
    query: Annotated[
        str,
        Field(
            description=(
                "Keywords or phrase to search across all indexed documentation sections "
                "(e.g. 'cover reduction', 'turn order'). Uses lexical FTS5 matching with "
                "umlaut folding ('Hoehe' matches 'Höhe') and German compound splitting."
            ),
            min_length=1,
        ),
    ],
    k: Annotated[
        int,
        Field(
            default=5,
            ge=1,
            le=50,
            description="Maximum number of ranked section hits to return (1-50, default 5).",
        ),
    ] = 5,
    doc: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional document ID (e.g. 'combat' or '02-combat') to restrict the search "
                "to a single document. Omit or pass null to search all documents."
            ),
        ),
    ] = None,
    synonyms: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Words the docs may use instead, as for atlas_where."
            ),
        ),
    ] = None,
) -> str:
    """Run a BM25 full-text search across documentation sections and return ranked snippets with anchors.

    Use this tool for broad or multi-section topics ('where all is armor mentioned?') or when
    `atlas_where` returns no single match. Pass a returned `anchor` to `atlas_read` to inspect the full section.

    Behavior & Output:
    - Read-only lexical search via SQLite FTS5 (no embeddings; project synonyms come from `atlas-aliases.yml`).
    - Returns a JSON string `{query, count, hits: [{anchor, doc_id, heading, breadcrumb, path, line, snippet, score}]}`.
      Returns `count: 0`, an empty `hits` list, and `hint` if nothing matches.
    """
    _, conn = _fresh()
    return search_mod.search(conn, query, k=k, doc=doc, synonyms=synonyms)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Read Documentation Section by Anchor",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_read(
    anchor: Annotated[
        str,
        Field(
            description=(
                "Section anchor identifier in `<doc_id>#<section-slug>` format (or `<doc_id>` for "
                "the document root), as returned by `atlas_where`, `atlas_search`, or `atlas_outline` "
                "(e.g. 'combat#damage-model')."
            ),
            min_length=1,
        ),
    ],
    offset: Annotated[
        int,
        Field(
            default=0,
            ge=0,
            description=(
                "Character offset to start reading from (default 0). When a previous call returned "
                "`truncated: true`, pass its `next_offset` value here to read the next page."
            ),
        ),
    ] = 0,
    max_chars: Annotated[
        int,
        Field(
            default=3000,
            ge=100,
            le=50000,
            description="Maximum number of characters to return in one call (default 3000).",
        ),
    ] = 3000,
) -> str:
    """Read the Markdown content of a single documentation section by its anchor with character-budget pagination.

    Use this tool after obtaining an `anchor` from `atlas_where`, `atlas_search`, or `atlas_outline`.
    Never read raw documentation files from disk when `atlas_read` can fetch the exact section.

    Behavior & Output:
    - Read-only lookup from the local documentation index.
    - Returns a JSON string `{anchor, heading, breadcrumb, path, line, chars, total_chars, offset, truncated, body}`
      (plus `next_offset` when `truncated: true`). If the anchor does not exist, returns `{error, suggestions, hint}`.
    """
    _, conn = _fresh()
    return search_mod.read(conn, anchor, offset=offset, max_chars=max_chars)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Get Documentation Table of Contents",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_outline(
    doc: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional document ID (e.g. '02-combat' or 'architecture') to list headings "
                "for a single document. Omit or pass null to list the table of contents for all documents."
            ),
        ),
    ] = None,
) -> str:
    """Return the hierarchical table of contents (headings and section anchors) across indexed documentation.

    Use this tool when exploring an unfamiliar project structure, browsing available documents,
    or when keyword searches (`atlas_where` / `atlas_search`) did not match your query terms.

    Behavior & Output:
    - Read-only, side-effect-free query of indexed document headings.
    - Returns a JSON string `{outline, docs, truncated}` (or `{outline, truncated: true, hint}` when trimmed),
      where `outline` lists each heading level, title, and `[anchor]` ready for `atlas_read`.
    """
    _, conn = _fresh()
    return search_mod.outline(conn, doc=doc)


@mcp.tool(
    annotations=ToolAnnotations(
        title="List Documentation Checkbox Tasks",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_tasks(
    status: Annotated[
        Literal["open", "done", "all"],
        Field(
            default="open",
            description=(
                "Filter tasks by completion state: 'open' for unchecked `- [ ]` items (default), "
                "'done' for checked `- [x]` items, or 'all' for both."
            ),
        ),
    ] = "open",
    owner: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional owner handle to filter tasks assigned via `@name` tags in Markdown "
                "(e.g. '@design' or 'design'). Omit or pass null for all owners."
            ),
        ),
    ] = None,
) -> str:
    """List design and development action items (`- [ ]` / `- [x]` checkboxes) extracted from all documentation sections.

    Use this tool to inspect granular checklist items embedded in specs. To inspect numbered
    high-level Work Orders (`Work Order N — ⬜ OPEN / ✅ DONE`), use `atlas_status` instead.

    Behavior & Output:
    - Read-only query over indexed Markdown checkboxes.
    - Returns a JSON string `{count, tasks: [{anchor, path, line, text, owner, tag, done}]}` (plus `truncated: true` when trimmed).
    """
    _, conn = _fresh()
    return search_mod.tasks(conn, status=status, owner=owner)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Inspect Section Links and Code Relations",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_links(
    anchor: Annotated[
        str,
        Field(
            description=(
                "Section anchor identifier in `<doc_id>#<section-slug>` or `<doc_id>` format "
                "(e.g. 'combat#damage-model'), as returned by `atlas_where`, `atlas_search`, or `atlas_outline`."
            ),
            min_length=1,
        ),
    ],
) -> str:
    """Inspect a documentation section's relationships: linked source files (`implements`), tags, and sibling sections.

    Use this tool to answer 'which code files implement this spec section?' or 'what other sections
    belong to the same document as this anchor?'.

    Behavior & Output:
    - Read-only lookup against the local section index and frontmatter metadata (`implements`, `tags`).
    - Returns a JSON string `{anchor, heading, path, implements, tags, siblings: [{anchor, heading}]}`
      or `{error, suggestions, hint}` if the anchor is unknown.
    """
    _, conn = _fresh()
    return search_mod.links(conn, anchor)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Build Self-Contained Subagent Task Brief",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_brief(
    goal: Annotated[
        str,
        Field(
            default="",
            description=(
                "Optional one-sentence description of the task to prepare a brief for "
                "(e.g. 'wire the dwarf vault-charger perk into turn_manager'). "
                "When omitted or empty, automatically builds the brief for `work_order` or the next open Work Order."
            ),
        ),
    ] = "",
    max_sections: Annotated[
        int,
        Field(
            default=5,
            ge=1,
            le=20,
            description="Maximum number of relevant documentation sections to embed in the brief (1-20, default 5).",
        ),
    ] = 5,
    work_order: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            description=(
                "Optional Work Order number (e.g. 7). When provided, loads that Work Order's linked `spec_anchor`, "
                "`- [ ]` steps, and target symbol status from `.atlas/wo-symbols.yml`."
            ),
        ),
    ] = None,
    files: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Optional list of relative source file paths to include alongside auto-detected "
                "`implements` files (e.g. ['scripts/unit.gd', 'src/combat.py'])."
            ),
        ),
    ] = None,
    all_open: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "If true (`atlas next+` mode), build a sequential execution queue covering ALL open "
                "Work Orders in order so the agent can work through the entire backlog step by step (default false)."
            ),
        ),
    ] = False,
) -> str:
    """Assemble a self-contained Markdown task brief for a coding agent or subagent (for one Work Order, or the full open queue via `all_open=True`).

    Use this tool before starting or delegating a feature task. Call `atlas_brief()` with no arguments to
    automatically brief the next open (or `🚧` in-progress) Work Order, or pass `all_open=True` (`atlas next+`)
    to generate a sequential execution queue for all open Work Orders.

    Behavior & Output:
    - Read-only aggregation of indexed documentation sections, Work Order steps, and code metadata.
    - Returns a formatted Markdown brief string ready to follow or paste into a subagent prompt.
    """
    root, conn = _fresh()
    from . import brief as brief_mod

    return brief_mod.build(conn, root, goal, max_sections=max_sections,
                           work_order=work_order, extra_files=files, all_open=all_open)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Publish Verified Work-Order Entry",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_publish(
    wo: Annotated[
        int,
        Field(
            ge=1,
            description="Work Order number (positive integer, e.g. 7 for 'Work Order 7').",
        ),
    ],
    title: Annotated[
        str,
        Field(
            min_length=1,
            description="Short title of the Work Order (e.g. 'Critical Hit Calculation').",
        ),
    ],
    description: Annotated[
        str,
        Field(
            default="",
            description="Optional summary of what was implemented and which files were touched.",
        ),
    ] = "",
    status: Annotated[
        Literal["done", "open"],
        Field(
            default="done",
            description="Target Work Order status: 'done' (writes `✅ DONE`, default) or 'open' (writes `⬜ OPEN`).",
        ),
    ] = "done",
    verify_symbols: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "List of function or class names built in this Work Order (e.g. ['apply_crit_bonus']). "
                "When `status='done'`, each symbol is checked before writing: if any symbol is undefined "
                "or has 0 production callers/references (test files do not count), the write is refused."
            ),
        ),
    ] = None,
) -> str:
    """Append a new Work Order status entry to local Git documentation (`docs/ARCHITECTURE.md`) — gated by a code-wiring check and verified by read-back.

    Use this tool as the FINAL step after tests pass to record a new Work Order in `docs/ARCHITECTURE.md`
    (synced Google Docs remain read-only design sources by default). If the Work Order heading already exists
    and you only need to flip `⬜ OPEN` to `✅ DONE`, use `atlas_set_status` instead.

    Behavior & Output:
    - Pre-write wiring gate: when `status='done'`, verifies that every symbol in `verify_symbols` (and
      `.atlas/wo-symbols.yml`) is both defined and referenced/called from production code (`calls + references > 0`;
      test files and bare string mentions do not count). If any
      symbol is dead code, returns `{written: false, refused: true, refusal: "..."}` without touching disk/network.
    - Atomic verified write: appends the formatted status line, reads the document back to confirm presence,
      logs to `.atlas/mutations.log`, and returns `{written: true, verified: true, wo, line}`.
    """
    from . import gdocs, publish as publish_mod

    root, conn = _fresh()
    try:
        result = publish_mod.publish(
            root, conn, wo, status=status, title=title, description=description,
            verify_symbols=verify_symbols,
        )
    except (gdocs.SyncError, ValueError) as error:
        return json.dumps({"written": False, "error": str(error)}, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Plan New Open Work Order with Steps",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_plan(
    topic: Annotated[
        str,
        Field(
            min_length=1,
            description=(
                "Title or topic of the Work Order to create (e.g. 'Damage Over Time' or 'Dialogue conditions'). "
                "Automatically searched against the documentation index (`atlas_where`) to link the matching spec anchor and `implements:` files."
            ),
        ),
    ],
    steps: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Optional list of concrete implementation steps to record as `- [ ]` checkboxes under the Work Order "
                "(e.g. ['Apply burn stacks in effects.py', 'Call tick_effects at end of turn', 'Add unit test']). "
                "All steps must be checked off via `atlas_set_status(task=..., status='done')` before the Work Order can be marked done."
            ),
        ),
    ] = None,
    wo: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            description="Optional explicit Work Order number. Omit or pass null to automatically assign the next free Work Order number.",
        ),
    ] = None,
    verify_symbols: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Optional list of target function or class names expected from this Work Order "
                "(pre-registered in `.atlas/wo-symbols.yml` so the wiring gate enforces them on completion)."
            ),
        ),
    ] = None,
) -> str:
    """Create a new `⬜ OPEN` Work Order in local documentation, automatically linking the matching spec section (`atlas_where`), `implements:` files, and `- [ ]` checklist steps.

    Use this tool when planning a new feature or breaking a user request into structured steps before coding.
    Unlike `atlas_publish` (which records a finished result), `atlas_plan` assigns the next free Work Order
    number, looks up the relevant spec anchor via BM25 search, and writes a checkable `- [ ]` step list.

    Behavior & Output:
    - Queries the documentation index for `topic`, attaches `Spec <anchor> (<path>:<line>)` and any `implements:` files.
    - Writes `Work Order <N> — ⬜ OPEN (<topic>): ...` plus `- [ ] <step>` lines into `docs/ARCHITECTURE.md`.
    - Pre-records `verify_symbols` in `.atlas/wo-symbols.yml` when provided.
    - Returns JSON `{written, verified, wo, title, spec_anchor, spec_origin, implements, steps, line}`.
    """
    from . import gdocs, publish as publish_mod

    root, conn = _fresh()
    try:
        result = publish_mod.plan(
            root, conn, topic, steps=steps, wo=wo, verify_symbols=verify_symbols,
        )
    except (gdocs.SyncError, ValueError) as error:
        return json.dumps({"written": False, "error": str(error)}, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Update Work-Order or Checkbox Task Status",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_set_status(
    wo: Annotated[
        int | None,
        Field(
            default=None,
            ge=1,
            description=(
                "Existing Work Order number to update (positive integer, e.g. 8 for 'Work Order 8'). "
                "Provide `wo` to close/reopen a Work Order, `task` to toggle a checkbox step, or both "
                "`wo` and `task` together to scope duplicate step text to a specific Work Order."
            ),
        ),
    ] = None,
    status: Annotated[
        Literal["done", "open"],
        Field(
            default="done",
            description="New status: 'done' (`✅ DONE` / `- [x]`, default) or 'open' (`⬜ OPEN` / `- [ ]`).",
        ),
    ] = "done",
    verify_symbols: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Optional list of function or class names that must be defined and called/referenced "
                "from production code before `status='done'` is allowed (calls from test files do not "
                "count). Merged with `.atlas/wo-symbols.yml`."
            ),
        ),
    ] = None,
    task: Annotated[
        str | None,
        Field(
            default=None,
            min_length=1,
            description=(
                "Substring identifying a Markdown checkbox item (`- [ ] ...`) to toggle between "
                "`- [ ]` ('open') and `- [x]` ('done'). Combine with `wo` when multiple Work Orders "
                "contain identical step text (e.g. 'Add unit tests')."
            ),
        ),
    ] = None,
) -> str:
    """Flip the status marker of an existing Work Order (`⬜ OPEN` <-> `✅ DONE`) or Markdown checkbox task (`- [ ]` <-> `- [x]`) in local Git documentation (`docs/ARCHITECTURE.md`).

    Use this tool as the final step when completing an existing open Work Order (`wo=N`) or a checkbox
    step (`task='...'`). Legacy GDD-only Work Orders are automatically promoted into `docs/ARCHITECTURE.md`
    without mutating read-only Google Docs. To append a brand-new Work Order entry, use `atlas_publish` instead.

    Behavior & Output:
    - Pre-write wiring gate: when `status='done'`, checks that all symbols in `verify_symbols` (and
      `.atlas/wo-symbols.yml`) are defined and have at least one production caller/reference (test files
      do not count). Refuses with
      `{changed: false, refused: true, refusal: "..."}` if any symbol is unwired.
    - Verified local update: updates the status marker or checkbox in `docs/ARCHITECTURE.md`, verifies
      by reading back from disk, and returns JSON `{changed, verified, status}`.
    """
    from . import gdocs, publish as publish_mod

    root, conn = _fresh()
    try:
        result = publish_mod.set_status(root, conn, wo, status=status,
                                        verify_symbols=verify_symbols, task=task)
    except (gdocs.SyncError, ValueError) as error:
        return json.dumps({"changed": False, "error": str(error)}, ensure_ascii=False)
    return json.dumps(result, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Update Spreadsheet Row by Key and Column Name",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
@_health
def atlas_sheet_update(
    tab: Annotated[
        str,
        Field(
            min_length=1,
            description="Exact worksheet/tab name inside the spreadsheet (e.g. 'Units' or 'Weapons'). Use `atlas_sheets` to list valid tabs.",
        ),
    ],
    row_key: Annotated[
        str,
        Field(
            min_length=1,
            description="Primary key value identifying the target row in the key column (e.g. 'monster_goblin').",
        ),
    ],
    updates: Annotated[
        dict[str, str | int | float | bool | None],
        Field(
            description=(
                "Mapping of `{column_header_name: new_value}` for the cells to update in that row "
                "(e.g. `{\"HP\": 45, \"Status\": \"✅\"}`). Never pass raw cell coordinates like 'C14'."
            ),
        ),
    ],
    sheet: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional spreadsheet name or ID when multiple spreadsheets are registered. Omit if only one spreadsheet exists.",
        ),
    ] = None,
    key_column: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional header name of the key column used to match `row_key`. Defaults to the first column of the tab.",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(
            default=False,
            description="If true, compute and return the cell diff without writing changes to the spreadsheet (default false).",
        ),
    ] = False,
) -> str:
    """Update specific cells of an existing spreadsheet row by `row_key` and column header name (never by cell coordinate).

    Use this tool to modify balancing values, implementation markers, or metadata in an existing row.
    To add a brand-new row to a tab, use `atlas_sheet_append`. If unsure of tab names, call `atlas_sheets` first.

    Behavior & Output:
    - Resolves the exact cell range from `row_key` + header names, preventing off-by-one row overwrites.
    - If a column name is unknown, aborts without writing and returns the list of valid column headers.
    - Returns JSON `{ok, sheet, tab, row, key, changes, verified, resynced, dry_run}` and refreshes the local search index.
    """
    from . import gdocs, sheets as sheets_mod

    root, conn = _fresh()
    try:
        result = sheets_mod.update(
            root, conn, tab, row_key, updates,
            sheet=sheet, key_column=key_column, dry_run=dry_run,
        )
    except (gdocs.SyncError, sheets_mod.SheetError) as error:
        return json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False)

    return json.dumps({
        "ok": True,
        "sheet": result["spreadsheet"],
        "tab": result["tab"],
        "row": result["row_number"],
        "key": row_key,
        "changes": result["changes"],
        "verified": result.get("verified"),
        "resynced": result.get("resynced"),
        "dry_run": dry_run,
        **({"warning": result["warning"]} if result.get("warning") else {}),
    }, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Append Row to Spreadsheet by Column Name",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    )
)
@_health
def atlas_sheet_append(
    tab: Annotated[
        str,
        Field(
            min_length=1,
            description="Exact worksheet/tab name inside the spreadsheet (e.g. 'Units'). Use `atlas_sheets` to discover valid tab names.",
        ),
    ],
    values: Annotated[
        dict[str, str | int | float | bool | None],
        Field(
            description=(
                "Mapping of `{column_header_name: value}` for the new row "
                "(e.g. `{\"ID\": \"monster_goblin\", \"Name\": \"Goblin\", \"HP\": 100}`). "
                "Omitted columns are left empty."
            ),
        ),
    ],
    sheet: Annotated[
        str | None,
        Field(
            default=None,
            description="Optional spreadsheet name or ID when multiple spreadsheets are bound to the project.",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(
            default=False,
            description="If true, validate column headers and preview the row without writing to the spreadsheet (default false).",
        ),
    ] = False,
) -> str:
    """Append a new row to a spreadsheet tab by mapping column header names to values.

    Use this tool when adding a new entry (e.g. a new unit, item, or parameter row) to a bound spreadsheet.
    To modify cells of an existing row, use `atlas_sheet_update` instead.

    Behavior & Output:
    - Not idempotent: each non-dry-run call appends a new row at the bottom of the table and verifies it by read-back.
    - Validates all keys in `values` against the tab's header row before writing.
    - Returns JSON `{ok, sheet, tab, values, range, verified, resynced, dry_run}` and updates the local search index.
    """
    from . import gdocs, sheets as sheets_mod

    root, conn = _fresh()
    try:
        result = sheets_mod.append(root, conn, tab, values, sheet=sheet, dry_run=dry_run)
    except (gdocs.SyncError, sheets_mod.SheetError) as error:
        return json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False)

    return json.dumps({
        "ok": True,
        "sheet": result["spreadsheet"],
        "tab": result["tab"],
        "values": result["values"],
        "range": result.get("appended_range", ""),
        "verified": result.get("verified"),
        "resynced": result.get("resynced"),
        "dry_run": dry_run,
    }, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="List Bound Spreadsheets and Worksheet Tabs",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
@_health
def atlas_sheets() -> str:
    """List all spreadsheets bound to the project along with their worksheet tab names.

    Takes no parameters. Call this tool before `atlas_sheet_update` or `atlas_sheet_append`
    whenever you need to discover the exact `sheet` name/ID or valid `tab` names.

    Behavior & Output:
    - Read-only metadata lookup; returns spreadsheet and tab names without dumping cell contents.
    - Returns JSON `{spreadsheets: [{name, id, tabs: [...]}]}` or `{spreadsheets: [], hint: "..."}`
      when no spreadsheet has been synced yet.
    """
    from . import gdocs, sheets as sheets_mod

    _, conn = _fresh()
    try:
        sources = sheets_mod.known_spreadsheets(conn)
        if not sources:
            return json.dumps({
                "spreadsheets": [],
                "hint": "No spreadsheet source known. Run `atlas sync --query <Name>` first.",
            }, ensure_ascii=False)
        service = sheets_mod._service(write=False)
        payload = []
        for source in sources:
            item = {"name": source["name"], "id": source["id"]}
            try:
                item["tabs"] = sheets_mod.list_tabs(service, source["id"])
            except Exception as error:
                item["error"] = gdocs._explain(error)
            payload.append(item)
    except gdocs.SyncError as error:
        return json.dumps({"spreadsheets": [], "error": str(error)}, ensure_ascii=False)
    return json.dumps({"spreadsheets": payload}, ensure_ascii=False)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Find Code Symbol Definitions and Call Sites",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_code_find(
    symbol: Annotated[
        str,
        Field(
            min_length=1,
            description=(
                "Function, method, or class name (or substring) to search for across the codebase "
                "(e.g. 'apply_damage' or 'TurnManager'). Does not match local variables."
            ),
        ),
    ],
    limit: Annotated[
        int,
        Field(
            default=10,
            ge=1,
            le=100,
            description="Maximum number of matching symbol definitions to return (1-100, default 10).",
        ),
    ] = 10,
    usage: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "If true, also scan the repository for call sites and references to each matched symbol "
                "(including Godot `.tscn` signal bindings) to verify whether the symbol is wired up (default false)."
            ),
        ),
    ] = False,
    include_body: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "If true, also extract and return the function or class body (lines start..end, capped at 80 lines) "
                "so you can inspect the implementation without opening the full source file with Read (default false)."
            ),
        ),
    ] = False,
) -> str:
    """Locate function or class definitions across the codebase (file, line, signature, and optional body) and inspect call sites.

    Use this tool BEFORE reading source files to find where a symbol lives (~30 tokens per signature vs.
    thousands of tokens for a full file), set `include_body=True` to read just that function's implementation,
    or set `usage=True` to check if a symbol is actually called before marking a task done. Supports GDScript
    (`.gd`/`.tscn`), Python, TypeScript/JavaScript, Rust, C#, Go, Java, Kotlin, and Swift.

    Behavior & Output:
    - Read-only static scan of project source files; ignores build directories and `.atlas/`.
    - Returns a formatted summary of matching definitions (`path:line — signature`), optional function body,
      and, when `usage=True`, the caller/reference count and file:line call sites for each symbol.
    """
    root, _ = _fresh()
    from . import code as code_mod

    return code_mod.render(root, symbol, limit=limit, with_usage=usage, include_body=include_body,
                           for_agent=True)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Lint Documentation Structure and Links",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_lint() -> str:
    """Audit indexed documentation for structural and formatting problems that degrade retrieval quality.

    Takes no parameters. Checks managed documentation for duplicate headings, heading level jumps,
    empty headings/sections, oversized sections (>5,000 chars), TOC navigation lines, export escapes,
    and Work Orders missing a status marker (`⬜`/`🚧`/`✅`). Use this tool after editing documentation
    or running `atlas init`.

    Behavior & Output:
    - Read-only structural check; respects `.atlas/managed.json` (separating managed docs from legacy discovered docs).
    - Returns a JSON string `{ok, sections, counts, issues, managed_issues, discovered_issues, truncated}` detailing each issue by file and line.
    """
    from . import bootstrap, lint as lint_mod

    root, conn = _fresh()
    return lint_mod.lint(conn, managed=bootstrap.load_managed(root))


@mcp.tool(
    annotations=ToolAnnotations(
        title="List Work-Order Progress Status",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
@_health
def atlas_status(
    reconcile: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "If true, automatically self-heal and consolidate orphaned Work Orders from `.atlas/mutations.log`, "
                "`.atlas/wo-symbols.yml`, and synced GDD cache into local `docs/ARCHITECTURE.md` before "
                "returning the status list (default false)."
            ),
        ),
    ] = False,
) -> str:
    """Return the complete list of documented Work Orders (`⬜ OPEN`, `🚧 IN PROGRESS`, `✅ DONE`) and index freshness.

    Call with no parameters for a fast read-only progress overview (with local `docs/ARCHITECTURE.md`
    authoritative over read-only GDD cache), or pass `reconcile=True` to consolidate unindexed audit-log
    and legacy GDD Work Orders into `docs/ARCHITECTURE.md` in one step.
    For granular Markdown checkboxes (`- [ ]`), use `atlas_tasks` instead.

    Behavior & Output:
    - Queries all Work Order headings/entries in the index (up to 60 orders).
    - Returns a human- and agent-readable summary starting with the index freshness timestamp,
      total counts (`done` / `open`), and one line per Work Order (`WO # — status — title (anchor)`).
    """
    import json as _json

    from . import status as status_mod

    root, conn = _fresh()
    payload = _json.loads(
        status_mod.status(conn, limit=60, max_chars=60000, root=root, reconcile=reconcile)
    )
    return status_mod.status_text(payload)


@mcp.resource("atlas://outline")
def resource_outline() -> str:
    """Full document structure as text."""
    _, conn = _fresh()
    return search_mod.outline(conn, max_chars=8000)


@mcp.resource("atlas://section/{anchor}")
def resource_section(anchor: str) -> str:
    """A single section as text."""
    _, conn = _fresh()
    return search_mod.read(conn, anchor, max_chars=8000)


@mcp.prompt(
    name="atlas_onboard",
    title="Onboard New Coding Session",
    description=(
        "Load the project documentation outline, Work Order progress, and open checkbox "
        "tasks in one step so a fresh agent session has complete context without reading raw files."
    ),
)
def prompt_onboard() -> str:
    """Build a ready-to-use onboarding context snapshot for a new chat session."""
    from . import status as status_mod

    _, conn = _fresh()
    outline_data = json.loads(search_mod.outline(conn, max_chars=4000))
    status_data = json.loads(status_mod.status(conn, limit=60, max_chars=60000))
    tasks_data = json.loads(search_mod.tasks(conn, status="open"))
    return (
        "# Project Context Snapshot (atlas)\n\n"
        f"{INSTRUCTIONS}\n\n"
        "## 1. Work Orders (`atlas_status`)\n"
        f"{status_mod.status_text(status_data)}\n\n"
        "## 2. Open Checkbox Tasks (`atlas_tasks`)\n"
        f"Open tasks: {tasks_data.get('count', 0)}\n"
        + "\n".join(
            f"- [ ] {t['text']} ({t['anchor']})"
            for t in (tasks_data.get("tasks") or [])[:20]
        )
        + "\n\n## 3. Documentation Outline (`atlas_outline`)\n"
        f"{outline_data.get('outline', '')}\n"
    )


@mcp.prompt(
    name="atlas_task_brief",
    title="Prepare Subagent Task Brief",
    description=(
        "Assemble a self-contained task brief with relevant documentation sections, "
        "linked source files, guardrails, and the verified Work Order closing step."
    ),
)
def prompt_task_brief(
    goal: Annotated[
        str,
        Field(description="One-sentence description of the task to implement."),
    ],
    work_order: Annotated[
        int | None,
        Field(default=None, description="Optional Work Order number for the closing checkoff call."),
    ] = None,
) -> str:
    """Generate a self-contained subagent task brief."""
    from . import brief as brief_mod

    root, conn = _fresh()
    return brief_mod.build(conn, root, goal, work_order=work_order)


@mcp.prompt(
    name="atlas_pre_commit_audit",
    title="Pre-Commit Wiring and Documentation Audit",
    description=(
        "Verify that all symbols recorded for completed Work Orders remain defined and called, "
        "and audit documentation structure before committing or closing a task."
    ),
)
def prompt_pre_commit_audit() -> str:
    """Run wiring regression check and documentation lint before committing."""
    from . import bootstrap, lint as lint_mod, verify

    root, conn = _fresh()
    check_report = verify.check_project(root, conn)
    lint_report = json.loads(lint_mod.lint(conn, managed=bootstrap.load_managed(root)))
    return (
        "# Pre-Commit Audit (atlas)\n\n"
        "## 1. Wiring & Link Check (`atlas check`)\n"
        f"{verify.render_check(check_report)}\n\n"
        "## 2. Documentation Structure (`atlas lint`)\n"
        f"Managed issues: {lint_report.get('managed_issues', 0)} · "
        f"Discovered hints: {lint_report.get('discovered_issues', 0)} · "
        f"Clean: {lint_report.get('ok', False)}\n"
    )


# --------------------------------------------------------------------------
# Tool profile: only expose what this project can use
# --------------------------------------------------------------------------
#
# Every exposed tool schema sits in the agent's context for the whole session,
# asked or not (~6,000 tokens for all 16). Spreadsheet tools are dead weight in
# a project without a synced spreadsheet, so they are only offered when one is
# bound. Full-text search and the outline are opt-in too: against an agent that
# greps the files itself they found nothing more (README, "Measured Benchmarks").
# `ATLAS_TOOLS=docs` adds them, `all` exposes everything, `core` never adds sheets.

SHEET_TOOLS = frozenset({"atlas_sheets", "atlas_sheet_update", "atlas_sheet_append"})
DOC_TOOLS = frozenset({"atlas_search", "atlas_outline"})
CORE_TOOLS = frozenset({
    "atlas_status", "atlas_set_status", "atlas_publish", "atlas_plan", "atlas_brief",
    "atlas_code_find", "atlas_where", "atlas_read",
})


def _has_spreadsheets(conn) -> bool:
    try:
        from . import gdocs

        return any(
            source.get("mimeType") == gdocs.SHEET_MIME
            for source in gdocs.known_sources(conn)
        )
    except Exception:
        return False


def hidden_tools(conn, all_names, mode: str | None = None) -> set[str]:
    """Tool names to hide for this project and `ATLAS_TOOLS` mode (auto | docs | all | core)."""
    import os

    mode = (mode or os.environ.get("ATLAS_TOOLS") or "auto").strip().lower()
    names = set(all_names)
    if mode == "all":
        return set()
    hidden: set[str] = set()
    # Default ('auto') = the work-order + wiring-gate core, plus the sheet tools once
    # a spreadsheet is bound. `docs` adds full-text search and the outline.
    # Checkbox tasks, section links and doc lint stay opt-in: ATLAS_TOOLS=all.
    visible = CORE_TOOLS | SHEET_TOOLS | (DOC_TOOLS if mode == "docs" else frozenset())
    hidden |= names - visible
    if mode == "core" or not _has_spreadsheets(conn):
        hidden |= names & SHEET_TOOLS
    return hidden


def apply_tool_profile(server: FastMCP, hidden: set[str]) -> None:
    for name in sorted(hidden):
        remover = getattr(server, "remove_tool", None)
        try:
            if remover is not None:
                remover(name)
            else:  # mcp versions without FastMCP.remove_tool
                server._tool_manager._tools.pop(name, None)
        except Exception:
            pass


def run() -> None:
    import asyncio

    conn = None
    try:
        root, conn = _state()
        from . import gdocs

        gdocs.auto_sync(root, conn, quiet=True)
    except Exception:
        pass
    names = [tool.name for tool in asyncio.run(mcp.list_tools())]
    apply_tool_profile(mcp, hidden_tools(conn, names))
    mcp.run()
