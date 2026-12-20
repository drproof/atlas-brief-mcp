# atlas

[![Tests](https://github.com/drproof/atlas-brief-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/drproof/atlas-brief-mcp/actions/workflows/tests.yml)
[![PyPI version](https://img.shields.io/pypi/v/atlas-brief-mcp.svg)](https://pypi.org/project/atlas-brief-mcp/)
[![atlas-brief-mcp MCP server – quality and maintenance score on Glama](https://glama.ai/mcp/servers/drproof/atlas-brief-mcp/badges/score.svg)](https://glama.ai/mcp/servers/drproof/atlas-brief-mcp)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**A wiring gate for coding agents: no `✅ DONE` for code that nothing calls.**

[Why atlas](#-the-refusal-why-atlas-exists) · [Measured Benchmarks](#-measured-benchmarks) · [30s Quickstart](#-30-second-quickstart) · [Bootstrap (`atlas init`)](#-bootstrap-an-existing-repository) · [MCP Client Setup](#-mcp-client-setup) · [The 16 Tools](#-the-16-tools) · [Google Docs & Sheets](#-google-docs--sheets-optional)

![atlas-brief-mcp overview](assets/atlas-linkedin-card.jpg)

---

`atlas` is a local MCP server that keeps a coding agent honest about what it delivered. When the agent finishes a task and tries to mark a work order `✅ DONE`, `atlas` checks the codebase first: **if the target function or class has zero callers/references in production code, the checkoff is refused.** Calls from test files and bare string mentions are reported, but never count: a test proves the logic, not that the product reaches it.

Work orders and their steps live in `docs/ARCHITECTURE.md`, so the state of the work outlives the chat: `atlas_brief` hands the next session the open order, its spec section and the code it touches. `atlas check` runs the gate in CI.

It also indexes your Markdown docs: `atlas_where` returns a file, line and section anchor (~60 tokens). Measured against an agent that greps the files itself, the index finds nothing more ([Measured Benchmarks](#-measured-benchmarks)); it is a cheap pointer, not the reason to install atlas.

```text
┌──────────────┐    ~60 tok     ┌──────────────┐   section only   ┌─────────────────┐
│ atlas_where  │ ─────────────► │  atlas_read  │ ───────────────► │ atlas_code_find │
│ (BM25 / FTS5)│                │  (by anchor) │                  │  (9 languages)  │
└──────────────┘                └──────────────┘                  └────────┬────────┘
                                                                           │
       ┌───────────────────────────────────────────────────────────────────┘
       ▼
┌──────────────────────────────────────────────────────────┐
│ atlas_publish / atlas_set_status  (Wiring Gate)          │
│  ├─ callers > 0  ──► Write ✅ DONE + verify read-back    │
│  └─ callers == 0 ──► REFUSE write ("defined, 0 callers") │
└──────────────────────────────────────────────────────────┘
```

Works 100% offline with any folder of Markdown (`docs/`, `specs/`, `adr/`, `atlas/`, `gdd/`) plus top-level docs like `README.md` — and optional live sync for multi-tab Google Docs and Google Sheets.

---

## 🛑 The Refusal (Why `atlas` Exists)

`atlas` exists because of a specific production failure. An agent implemented 1,070 lines, forgot the single dispatcher call that made them reachable, and reported *"done"*. The next cleanup run saw an unused-function warning and deleted all of it — the lines were never committed, so nothing could be recovered. Nobody had asked the question `atlas` now asks before every checkoff: **is this actually wired up?**

That failure has a shape, and `atlas` answers it with a hard refusal instead of a warning nobody reads:

```json
{
  "written": false,
  "refused": true,
  "refusal": "Acceptance refused — wiring check failed:\n  ✗ '_dispatch_unit_class_skill' is defined in scripts/turn_manager.gd:3774 but never called or bound (0 calls, 0 references)\n\nA ✅ without a caller documents an intention, not a result."
}
```

That check runs **before** any network or filesystem write, so it costs nothing when it blocks. It has caught this exact class of mistake twice in real use.

**What counts as wiring:** a direct call `name(`, a callable passed without parentheses (`signal.connect(name)`), the name as a string *argument* (`call("name")`, `Callable(self, "name")`, `getattr(o, "name")`, `obj["name"]`), and Godot `.tscn` connections. **What does not:** anything in test files (`tests/`, `test_*.py`, `*_test.go`, `*.spec.ts`, `*Test.java`, …), comments, docstrings, and the name merely appearing inside a string (`x = "name"`, log messages).

**Known limit:** wiring is matched by name, not by resolved reference. If several definitions share a name, a caller of one also counts for the others — `atlas` flags such symbols as ambiguous instead of pretending certainty.

**Checked on three real projects** (a Python tool, a Python/GDScript/TypeScript monorepo and a GDScript game; 1,140 functions):

| | atlas | monorepo | game |
|---|---|---|---|
| functions refused although something calls them (independent grep) | 0 of 6 | 0 of 63 | 0 of 2 |
| all production uses cut from a wired function → refused | 37/37 | 39/39 | 40/40 |
| new, uncalled function with a realistic name → refused | 40/40 | 39/40 | 40/40 |

The one that slipped through was named `find`: unrelated method calls with the same name (`row.find(glyph)`) count. Two more, `search` and `chunk`, slipped through until v0.13.0 because a local variable of the same name (`chunk = text[...]`) counted as a reference; it no longer does. Uses through a framework decorator (`@app.get`, `@mcp.tool`) count by design and are left out of the removal row. The check also found 5 dead functions in atlas itself, now removed, and a bug: a function named like a language keyword (`def where`, `def match`, `def render`) was reported as "not defined". That is fixed.

**How often does an agent need the gate? In a small, clear task: never.** Six agents each worked through the same four work orders in a small Python project (a loyalty discount, an event handler on an event bus, a receipt line, a new CLI command). The spec named where each feature takes effect; the work-order steps named only the function to write. Three agents marked orders done by editing the Markdown, three had to close them through the gate. A hidden end-to-end check then ran each feature through the app:

| 12 work orders per group | without atlas | with the gate |
|---|---|---|
| marked done | 12/12 | 12/12 |
| function called from production code | **12/12** | 12/12 |
| feature works end to end | 12/12 | 11/12 (one rounding reading of an ambiguous spec, not wiring) |
| agent tokens per agent | 76–77k | 80–84k |

None of the agents left a function unwired, so the gate had nothing to refuse. The failure it was built for came from a long session in a large codebase (above); this test does not show how often that happens. Treat the gate as cheap insurance and a CI check (`atlas check` keeps closed orders wired), not as something a capable agent needs for every task.

---

## 📊 Measured Benchmarks

All numbers below were measured with `atlas measure` on a real production project (5-tab specification document, 124 sections, 218 source files) — no synthetic estimates.

> **Read these numbers fairly.** The baseline is reading whole files. A careful agent with targeted `Grep` + partial reads lands somewhere in between, and the default questions are derived from section headings, which favours the index. The table does not include atlas's own fixed cost: the tool definitions plus instructions sit in **every session**, whether a question is asked or not — ~4,500 tokens by default (8 tools), ~5,200 with `ATLAS_TOOLS=docs` (10 tools, adds full-text search and the outline), ~7,100 with `ATLAS_TOOLS=all` (16 tools; see [Tool profiles](#tool-profiles)). `atlas measure` prints that cost for your project and the number of questions after which it pays for itself (≈15 on the small demo project; far fewer on large doc sets). Run `atlas measure --questions` with your own questions for a number that applies to you.

**Against an agent that searches well, the doc search brings no measurable gain.** The table below compares against reading whole files. A head-to-head run against a capable coding agent tells a different story. Same unseen questions, one agent per variant, each writing down the file and heading that answer each question, or "not covered":

| 38 questions, 3 projects (files holding the answers) | right | wrong | agent tokens | tool calls |
|---|---|---|---|---|
| Grep + Read only | 38/38 | 0 | 122k | 14 |
| atlas first, file tools as fallback | 38/38 | 0 | 143k | 27 |
| atlas with [search keywords](#search-keywords-per-section-atlas-keywordsyml) | 38/38 | 0 | 112k | 13 |

| 26 questions, whole repo (211 Markdown files + code) | matches the expected section | other valid section | agent tokens | tool calls |
|---|---|---|---|---|
| Grep + Read only | 24/26 | 2 | 140k | 24 |
| atlas first, file tools as fallback | 23/26 | 3 | 137k | 32 |

The atlas agents fell back to Grep on 12 to 22 of the questions. Use atlas for what an agent cannot do by itself: the [wiring gate](#-the-refusal-why-atlas-exists), work-order state that outlives the chat, and short pointers when the agent's context is tight. Its doc search is a convenience, not an advantage.

| Task | Naive File Read (`Read` / `Grep`) | With `atlas` (SQLite FTS5 + AST/Regex) | Token Reduction |
|---|---:|---:|---:|
| **Answer one doc question** (`atlas_where` → `atlas_read`) | 20,364 tokens | **875 tokens** | **−96%** |
| **Locate 8 code symbols & callers** (`atlas_code_find`) | 291,447 tokens | **3,106 tokens** | **−99%** |
| **Inspect one symbol in a monolith file** | 74,522 tokens | **388 tokens** | **−99%** |
| **8-question benchmark run** (`atlas measure`) | 224,088 tokens | **5,945 tokens** | **−97%** |

### How `atlas` compares to other approaches

| Capability | Raw File Reads (`cat` / `Read`) | Read-Only Doc Indexers | `atlas` |
|---|---|---|---|
| **Granularity** | Full files (10k–70k tokens) | Section snippets (~300–1,000 tokens) | **~60-token pointers** (`atlas_where`) + on-demand sections (`atlas_read`) |
| **Search Engine** | Linear grep | Embeddings or basic FTS | **Local SQLite FTS5 (BM25)** + EN/DE compound & umlaut folding |
| **Code Symbol & Caller Lookup** | Manual grep across repo | ❌ None | ✅ **`atlas_code_find`** across 9 languages (definitions + call/ref counts) |
| **Dead-Code Wiring Gate** | ❌ Trusts agent self-report | ❌ Read-only | ✅ **Refuses `✅ DONE`** when `verify_symbols` has 0 production callers (tests don't count) |
| **Task & Work-Order State** | Lost when chat ends | ❌ None | ✅ **`atlas_status` / `atlas_brief`** persisted in docs |
| **Cloud & Privacy** | Local | Varies (often cloud embeddings) | **100% local & offline** (optional Google Docs/Sheets OAuth) |

---

## 🧠 Context That Survives the Chat

Every new agent session starts blind. It re-reads the repository, re-discovers where things live, re-derives what the current state is — and when the context window fills up, the next session starts over. The map lives in the conversation, and conversations are disposable.

`atlas` moves the map next to the code:

- **`atlas_where`** answers *"where is this documented?"* in one call — for any fresh chat.
- **`atlas_status`** says which work orders are done, so the checklist survives the session.
- **`atlas init`** writes the architecture down once instead of re-deriving it every week.
- **`atlas_set_status`** records the outcome in the document, not in the transcript.

You can close a chat mid-task and open a new one. The next session asks three questions and is up to speed in three tool calls, without reading a single file end to end.

**What it does not know** is what you *discussed*. A decision that was never written down is gone — which is the same rule as before, just applied to conversations: if it matters, it belongs in the document.

---

## ⚡ 30-Second Quickstart

Requires **Python 3.10+** and [uv](https://docs.astral.sh/uv/) (or `pipx`). No Google account, no API key, and no network access required.

### 1. Install from PyPI

```bash
# Recommended (installs `atlas` globally in an isolated environment)
uv tool install atlas-brief-mcp

# Or with pipx / pip
pipx install atlas-brief-mcp
pip install atlas-brief-mcp

# Or run directly without installing via uvx
uvx --from atlas-brief-mcp atlas --help

# Need Google Docs / Sheets sync? Add the optional extra
uv tool install "atlas-brief-mcp[google]"
```

The core install is just `mcp` + `pyyaml`. The Google client libraries are only pulled in by the `[google]` extra; without it, every Google command tells you how to install it instead of failing with a traceback.

> **PATH note:** If `atlas` is not found after `uv tool install`, run `uv tool update-shell` once (or add `~/.local/bin` / `%USERPROFILE%\.local\bin` to your `PATH`).

### 2. Try it on the bundled demo project

The demo ships with the repository, not with the PyPI package, so clone first:

```bash
git clone https://github.com/drproof/atlas-brief-mcp && cd atlas-brief-mcp
atlas --root examples/demo doctor
atlas --root examples/demo where "Where is the damage model?"
atlas --root examples/demo brief "damage calculation"
```

Any folder of `.md` files works — `docs/`, `specs/`, `adr/`, `atlas/`, `gdd/`, also nested in monorepos (`games/x/docs/`, `services/api/specs/`, up to 4 levels, never inside `node_modules`/`vendor`/build output), plus each first-level sub-project's `README.md` — and top-level Markdown such as `README.md`, `CONTRIBUTING.md` or `CHANGELOG.md` is indexed too (agent rule files like `AGENTS.md`/`CLAUDE.md` are not; Work Orders are never written into them). The index lives in `<root>/.atlas/index.sqlite`, can be regenerated at any time, and your Markdown stays the source of truth.

---

## 🏗️ Bootstrap an Existing Repository

```bash
cd your-project
atlas init
```

Scans the repository — **no LLM, no network, under 0.3 seconds for 50 files** — and generates `docs/ARCHITECTURE.md` containing:

- **Domains**: every source folder with files, line counts, token estimates, and the largest functions per domain (not the first ones — those are getters).
- **Context hotspots**: files over 10,000 tokens that should never be read whole.
- **Unwired symbols**: functions over 15 lines whose name appears nowhere else — candidates for *"implemented but never connected"*.

It also writes `AGENTS.md`, `.antigravityrules`, `.mcp.json`, and adds `.atlas/` to `.gitignore` — **but only if they don't already exist.** `atlas init` never overwrites your rules. The generated `.mcp.json` and pre-commit hook start atlas the way your machine can: `atlas` when it is on your PATH, otherwise `uvx --from atlas-brief-mcp atlas`.

```bash
atlas init --dry-run            # Preview what would be created, write nothing
atlas init --update             # Refresh metrics, hotspots & unwired symbols while keeping your notes & Work Orders
atlas init --hook               # Install a .git/hooks/pre-commit guard that runs `atlas check`
atlas init --out docs/ARCH.md   # Custom output path
atlas init --force              # Regenerate deliberately from scratch
```

`init` records what it created in `.atlas/managed.json`. `atlas lint` uses that to separate **managed** documents (must be clean, exit code `1`) from **discovered** legacy docs (reported as hints, exit code `0`).

### Supported Languages (9 Languages)

- **GDScript & Godot Scenes** (`.gd`, `.tscn`)
- **Python** (`.py`)
- **TypeScript / JavaScript** (`.ts`, `.tsx`, `.js`, `.jsx` — including `React.memo(...)` and `forwardRef<...>(...)` wrappers)
- **Rust** (`.rs`)
- **C#** (`.cs`)
- **Go** (`.go`)
- **Java & Kotlin** (`.java`, `.kt`)
- **Swift** (`.swift`)

Test functions (`test_*`, `Test*`, `*_test`) and framework-bound functions (`@app.post(...)`, `@mcp.tool()`, `[HttpGet]`, `@rpc`) are automatically excluded from unwired warnings — and the wiring gate accepts them too, since the framework is their caller. Decorators that only change behaviour (`@staticmethod`, `@lru_cache`, `@override`, `#[inline]` …) do not count: an uncalled `@staticmethod` is still dead.

### Writing Without Google (100% Local Loop)

`atlas init` creates `docs/ARCHITECTURE.md` with `Work Order 1 — ⬜ OPEN`. If no Google document is bound to the project, `atlas` writes straight into that local Markdown file — with the same contract, read-back verification, and `.atlas/mutations.log` audit trail:

```bash
# 1. Plan Work Orders (auto-links the matching spec section via atlas_where + writes - [ ] steps)
atlas plan "Damage model" --step "Apply armor curve" --step "Test crit multiplier" --symbols apply_damage
atlas plan "Dialogue conditions" --step "Parse flag expressions" --symbols eval_condition

# 2. Fetch the task brief for the next open Work Order — or the entire open queue (`atlas next+`)
atlas next                                                       # Brief for the next open (or 🚧) Work Order
atlas next+                                                      # Sequential execution queue for ALL open Work Orders

# 3. Check off steps and close the Work Order (blocks if steps are open or symbols have 0 callers)
atlas set-status --task "Apply armor curve" --status done        # - [ ] -> - [x] (WO shows 🚧 1/2 steps)
atlas set-status --task "Test crit multiplier" --status done     # - [ ] -> - [x] (2/2 steps)
# A substring that matches several open steps is refused with the candidates; add --wo N or more text.
atlas set-status --wo 2 --status done --verify-symbols apply_damage  # ⬜ OPEN -> ✅ DONE
atlas status                                                     # Reads the verified state + steps
atlas check                                                      # CI / pre-commit regression guard
```

---

### Synonyms: per question (`synonyms=[...]`) and per project (`atlas-aliases.yml`)

Search is lexical (BM25), so it cannot know that *power* means *energy* in your docs. The agent calling atlas can. `atlas_where` and `atlas_search` accept the words the docs might use instead:

```text
atlas_where("How does power work on board?", synonyms=["energy", "fuse"])
atlas where "Wie funktioniert der Strom an Bord?" -s Energie -s Sicherung      # CLI
```

A section that contains a synonym counts as covering the missing question word, and a heading that names one ranks higher. Without synonyms, ranking is unchanged. The server instructions tell agents to retry with synonyms when a result comes back `"confidence": "low"` or with a heading that does not fit, and if it is *still* weak, the hint says the docs may not cover the topic at all.

Measured on 24 real questions with known answers across three projects (16 German questions on two game design repos, 8 English questions on atlas itself, of which 5 are deliberately not covered by the docs; a hit counts when its heading or breadcrumb names the expected section):

| | correct | wrong but presented as confident |
|---|---|---|
| no synonyms | 19 | 2 |
| agent retries with synonyms after a weak result | 21 | — |
| synonyms on the first call | 22 | — |

**Held-out check.** Because those 24 questions were written by the same agent that tuned the weights, a separate agent wrote 43 new questions from the docs of the same three projects (34 answerable, phrased the way a person asks without the doc open; 9 not covered), and another agent that never saw the docs guessed 2–4 synonyms per question:

| 43 held-out questions | v0.10.0 | v0.12.1 |
|---|---|---|
| correct, no synonyms (of 34) | 10 | 11 |
| correct, retry with the blind synonyms after a weak result | — | **21** |
| wrong but presented as confident (no synonyms) | 13 | **6** |
| not-covered questions flagged weak (of 9) | 4 | **9** (7 after the retry) |

Plain lexical search finds only about a third of naturally phrased questions. What carries over is the flag: most misses now say `confidence: low`, and the retry the hint asks for nearly doubles the hit rate. None of the weights were tuned on this set.

**Final check on unseen questions.** Tuning on the held-out set above would have made it a development set, so a third agent wrote another 43 questions (different sections, same projects) that were looked at only once, after all changes:

| 43 unseen questions | v0.10.0 | v0.12.1 |
|---|---|---|
| correct, no synonyms (of 34) | 14 | 14 |
| correct, retry with blind synonyms after a weak result | — | **21** |
| wrong but presented as confident, no synonyms | 7 | **4** |
| not-covered questions flagged weak (of 9) | 4 | **9** |

Keyword recall did not improve between versions; what improved is knowing when it failed. One caveat this set exposed: after a synonym retry, 8 wrong answers come back without the low-confidence flag, because a guessed synonym can match an unrelated section.

**The calling agent's heading check catches most of the rest.** No coverage threshold separated right from wrong retried answers, but the headings did: on 55 confident answers from the development sets, a blind agent that saw only question, heading and breadcrumb kept all 38 correct ones and rejected 13 of 17 wrong ones (a text snippet added nothing). End to end on a fourth unseen set (44 questions, blind synonyms, a separate agent deciding from atlas's final answer whether to rely on it), one run per variant:

| 44 unseen questions | follows atlas's flag only | agent, v0.12.1 instructions | agent, + "check the heading" (v0.13.0) | same, + a `via: synonyms` hint in the answer |
|---|---|---|---|---|
| correct section relied on | 9 | 12 | 12 | 12 |
| wrong section relied on | 11 | 10 | **7** | 8 |
| answer to a not-covered question relied on | 5 | 0 | 0 | 0 |
| correct section dismissed | 3 | 0 | 0 | 0 |

Most of the gain comes from the agent itself: given a heading, it already drops off-topic answers. Asking it explicitly to check the heading removes a few more wrong answers (one run, so treat 10 → 7 as a small effect). A per-answer hint added nothing, so v0.13.0 removed it again; only the one-sentence instruction remains (+30 tokens per session).

7 wrong answers still look plausible from their heading alone. Read the section before acting on it.

**Tried and dropped** (all measured, none shipped): Snowball stemming of question words (its apparent gain came from counting a word and its stem twice; without that, no gain), more stop words (fewer weak flags on wrong answers), requiring one synonym per missing word (4 correct answers flagged weak to catch 1 more uncovered question), an optional semantic fallback with a 530 MB multilingual model2vec model for weak results (+3 on the development set, −3 on the unseen set), a per-answer `via: synonyms` hint (no effect beyond the instruction), and showing the agent four candidate headings instead of one (the right section is in the top five far more often than at rank one; on the development sets the agent picked 17 more right sections that way, but on a fifth unseen set it picked fewer right ones, 12 → 9, and twice as many wrong ones, 5 → 10).

A hit is also flagged weak when a word of the question occurs nowhere in the docs (the project has no "Matchmaking") and no synonym stands in for it. That halved confidently wrong answers (4 → 2) at the price of 2 correct English answers flagged weak, which costs the agent one extra ~60-token call. Separable German participles reach their noun ("aufgelöst" → "Auflösung"). These weights are tuned on those 24 questions; treat the numbers as indicative, not as a benchmark.

For words that come up again and again, teach the project once, in a file you commit:

```yaml
# atlas-aliases.yml (project root, versioned with Git)
aliases:
  power: [energy, fuse]
  cryosleep: [cryo, sleepers]
  lost: [defeat]
```

Each key adds its targets to any query containing it — no agent has to guess them again. The legacy location `.atlas/aliases.yml` is still read, but it lives in the git-ignored cache and cannot be shared.

### Search keywords per section (`atlas-keywords.yml`)

Synonyms are guessed per question by an agent that has not seen the docs. Keywords are written per section by an agent that has: it reads each section once and notes the everyday words and typical questions a reader would use for it. atlas calls no language model itself; your agent does the writing:

```bash
atlas keywords todo --limit 50        # JSON: sections without keywords (or edited since), with their text
# the agent writes {anchor: "kw1 kw2 … | Typical question? Another?"} to batch.json
atlas keywords import batch.json      # stores them in atlas-keywords.yml (commit it), re-indexes
atlas keywords status                 # coverage; sections whose text changed since are listed in `todo` again
```

The keywords are searched like tags: they raise a section that shares no word with the question, but they are never shown as section text.

Measured with the same evaluation as above, on the files that hold the questions' answers (468 sections of the larger game studio repo plus all of the other two projects, 573 sections in all). One agent pass wrote the keywords without seeing any question; nothing was tuned afterwards. Questions answered with blind synonyms retried after a weak result, as an agent would:

| | development sets (136 answerable, 38 not covered) | sixth unseen set (28 answerable, 10 not covered) |
|---|---|---|
| right section at rank 1, no keywords → with keywords | 45 → **74** | 9 → **14** |
| right section in the top 5 | 80 → **96** | 12 → **21** |
| right section returned by `atlas_where` (with synonym retry) | 69 → **96** | 11 → **18** |
| wrong section presented as confident | 33 → **26** | 9 → **7** |
| not-covered questions flagged weak | 28 → 28 | 7 → 7 |

This is the first change in this project that moved recall itself rather than the warning about it. The cost is one agent pass over the docs: about 1,000 tokens per section with the prompt above, so roughly 0.6 M tokens for these 573 sections. `--doc <id>` limits a pass to the documents people actually ask about. The questions in the sixth set were written by a separate agent from the docs, so they share its blind spots; on a corpus with all 2,898 sections the ranks will be somewhat lower, because more sections compete.

## 🔌 MCP Client Setup

The server speaks standard MCP over `stdio`. Because `ATLAS_ROOT=.` resolves relative to the client's working directory, **one installation serves every project**.

### 1. Zero-Install via `uvx` (Claude Code / Cursor / Windsurf / Antigravity)

Runs directly from PyPI without pre-installing:

```json
{
  "mcpServers": {
    "atlas": {
      "command": "uvx",
      "args": ["--from", "atlas-brief-mcp", "atlas", "serve"],
      "env": { "ATLAS_ROOT": "." }
    }
  }
}
```

### 2. Local CLI Install (`.mcp.json` / `~/.gemini/config/mcp_config.json`)

If you installed `atlas` via `uv tool install atlas-brief-mcp` (or let `atlas init` create `.mcp.json`):

```json
{
  "mcpServers": {
    "atlas": {
      "command": "atlas",
      "args": ["serve"],
      "env": { "ATLAS_ROOT": "." }
    }
  }
}
```

### 3. Claude Desktop (`claude_desktop_config.json`)

Same block as above. On Windows, use `"command": "atlas.exe"` if the bare command name is not resolved.

> **Built-in Agent Guardrails:** On connect, `atlas` delivers its own MCP `instructions` telling the agent to route documentation lookups through `atlas_where` → `atlas_read` instead of reading whole files (with a fallback to direct reads when atlas errors or finds nothing), and to call `atlas_set_status` / `atlas_publish` only after tests pass.

---

## 🛠️ The 16 Tools

### Tool profiles

Every exposed tool costs context in every session, so `atlas serve` only offers what the project can use:

| `ATLAS_TOOLS` | Tools served | Fixed cost* |
|---|---|---:|
| `auto` (default) | The 8 core tools (`status`, `set_status`, `publish`, `plan`, `brief`, `code_find`, `where`, `read`), plus the 3 spreadsheet tools once a Google Sheet is synced | ~4,500 tokens |
| `docs` | The core plus full-text `search` and the document `outline` (the default until v0.14) | ~5,200 tokens |
| `core` | The 8 core tools only, even with a spreadsheet bound | ~4,500 tokens |
| `all` | All 16, including the opt-in `atlas_tasks`, `atlas_links`, `atlas_lint` (marked † below) | ~7,100 tokens |

<sub>‡ served with `ATLAS_TOOLS=docs` or `all`. *Tool schemas + server instructions, measured on the demo project. Until v0.11 the default also served `tasks`, `links` and `lint` (~750 tokens more); they are niche next to lookup and the wiring gate, so they became opt-in. The CLI commands `atlas tasks`, `atlas links` and `atlas lint` are unchanged. Set it like `ATLAS_ROOT` in the `env` block of your MCP config.</sub>

| Category | Tool | Purpose |
|---|---|---|
| **Read & Search** | `atlas_where` | Fast topic → file, line, heading & section anchor (~60 tokens); flags `confidence: low` when the best section holds less than half of the question's specific words; optional `synonyms` for the docs' wording |
| **Read & Search** | `atlas_search` ‡ | Full-text BM25 search across all sections (EN + DE stop words & umlaut folding, optional `synonyms`) |
| **Read & Search** | `atlas_read` | Read a single section by anchor (`offset` / `max_chars` budget control) |
| **Read & Search** | `atlas_outline` ‡ | Full table of contents across all indexed documents (or one `doc`) |
| **Read & Search** | `atlas_links` † | Section cross-references, tags, sibling sections, and linked `implements:` code files |
| **Workflow & Briefs** | `atlas_plan` | Create an open Work Order with `- [ ]` steps, auto-linked to its spec anchor via `atlas_where` |
| **Workflow & Briefs** | `atlas_brief` | Build a task brief for the next open Work Order (or the full open queue via `all_open=True` / `atlas next+`) |
| **Workflow & Briefs** | `atlas_tasks` † | List open/done Markdown checkbox tasks (`- [ ]` / `- [x]`), filterable by `@owner` |
| **Workflow & Briefs** | `atlas_status` | List all Work Orders (`⬜ OPEN`, `🚧 IN PROGRESS`, `✅ DONE`), spec anchors, steps, and `💡 ready to close` hints |
| **Code & Wiring** | `atlas_code_find` | Locate symbol definitions, signatures, optional function bodies (`include_body`), **and call/ref counts** across 9 languages |
| **Verified Writes** | `atlas_publish` | Append a verified Work Order status block — **blocks on `verify_symbols` with 0 callers** |
| **Verified Writes** | `atlas_set_status` | Flip a Work Order or `- [ ]` step — **blocks if child steps are open or symbols have 0 callers** |
| **Spreadsheets** | `atlas_sheets` | List indexed spreadsheet tabs, headers, and row keys |
| **Spreadsheets** | `atlas_sheet_update` | Update balancing cells by `row_key` + **column name** (never fragile `C14` coordinates) |
| **Spreadsheets** | `atlas_sheet_append` | Append new rows by column name mapping |
| **Diagnostics** | `atlas_lint` † | Check docs for duplicate anchors, oversized sections, and broken `implements:` paths |

### Built-in MCP Prompts (`prompts/list`)

| Prompt | Arguments | Purpose |
|---|---|---|
| `atlas_onboard` | — | Token-saving project onboarding (outline + work order status + open checkbox tasks, without reading full files; works in every profile) |
| `atlas_task_brief` | `task`, `wo` (opt.) | Gather relevant spec sections, `implements:` code targets, and existing symbol callers before writing code |
| `atlas_pre_commit_audit` | `wo`, `symbols` | Pre-commit audit checklist (doc lint, wiring check and verified `atlas_set_status`; works in every profile) |

---

## ☁️ Google Docs & Sheets (Optional)

Requires the extra: `uv tool install "atlas-brief-mcp[google]"` (for `uvx`: `--from "atlas-brief-mcp[google]"`).

`atlas` uses a clean role split when connected to Google Workspace:

- **Google Docs = Read-Only Design Source (GDD):** `atlas sync` exports multi-tab GDDs into `.atlas/cache/` for fast FTS5 search (`atlas_where`, `atlas_search`, `atlas_read`) without letting agents live-edit design prose or fight Drive export lag.
- **Google Sheets = Balancing Tables (Read/Write):** `atlas_sheets`, `atlas_sheet_update`, and `atlas_sheet_append` update balancing rows deterministically by `row_key` + column name.
- **Local Git Markdown (`docs/ARCHITECTURE.md`) = Authoritative Work Orders:** Work Orders, `- [x]` steps, and the `Symbols:` each completed work order names live in Git alongside your commits (0 ms latency across multiple agents), so `atlas check` in CI or a fresh clone monitors the same symbols as your machine (`.atlas/wo-symbols.yml` is only a local, git-ignored copy).

```bash
atlas auth                     # OAuth consent: Google Docs read-only + Google Sheets read/write
atlas sync --query MYPROJECT   # Pull multi-tab GDDs & spreadsheets into the local index
atlas reconcile                # Consolidate any legacy GDD-only Work Orders into docs/ARCHITECTURE.md
```

Need one-way Work Order mirroring back to a Google Doc? Opt in explicitly with `atlas auth --docs-write` and `--gdocs` (or `ATLAS_SYNC_GDOCS=1`) — protected by `documents.get` read-back verification, `requiredRevisionId` locks, and tab-scoped UTF-16 range replacement.

---

## 📏 Measure It on Your Own Project

You don't have to take our benchmark numbers on faith — run the exact same measurement on your own repository:

```bash
cd your-project
atlas init          # Or point at existing docs
atlas measure       # Naive full-doc read vs. atlas index per question, plus atlas's fixed per-session cost
                    # Weak hits (best section holds < half of the question's words) count as unanswered
```

```text
Documents: 4 · naive baseline: 28,011 tokens per question

Question                                           naive   atlas   saved
------------------------------------------------------------------------
Where is 7.6 Built engine features described?     28,011     885     97%
Where is 01_Units_Stats described?                28,011     689     98%
...
------------------------------------------------------------------------
Total                                            224,088   5,945     97%
```

By default, questions are derived from your section headings (which is optimistic because the question shares words with the heading — `atlas measure` explicitly notes this). For an independent benchmark, pass your own question list:

```bash
atlas measure --questions my-questions.txt    # One question per line
```

---

## 🧭 What `atlas` Is Not

- **Not a prose editor:** It writes verified status markers and spreadsheet rows/cells, not design prose.
- **Not a web crawler:** It indexes the documentation folders in your repository (and optional bound Google Docs).
- **Not a test replacement:** The wiring gate verifies that a symbol is defined and referenced/called from production code — not that its logic is bug-free.
- **Not a type checker:** Wiring is matched by name across 9 languages with regexes, not resolved through imports. It catches the forgotten caller, not every dead path.

---

## 🧪 Automated Tests

```bash
uv run pytest -q                                           # 329 unit & integration tests (offline, no Google libraries needed)
uv run python scripts/smoke_mcp.py --root examples/demo    # End-to-end JSON-RPC MCP smoke test
```

All 329 tests run completely offline, with or without the `[google]` extra installed. Every Google Docs & Sheets interaction is tested against deterministic fakes — including edge cases where the API swallows a write or lags on export.

## 📄 License

MIT — see [LICENSE](LICENSE).
