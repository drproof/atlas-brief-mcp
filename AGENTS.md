# Project guidelines: gdd-mcp

## Work orders and documentation

**atlas tracks work orders and checks that delivered code is wired up:**

| Question | Tool |
|---|---|
| Which work orders are done? | `atlas_status()` |
| Plan a new work order + steps | `atlas_plan("topic", steps=[...])` |
| Task brief (or next open WO) | `atlas_brief()` |
| Symbol/file in code, with callers | `atlas_code_find("name")` |
| Short pointer to a doc section | `atlas_where("topic")`, then `atlas_read("<anchor>")` |

**Mandatory:**
- Documentation: use `atlas_where` (a ~60-token pointer) or your own Grep/Read
  on the specific file, whichever is cheaper. Never read whole folders of
  Markdown.
- `.atlas/` is off-limits to file tools: the cache is overwritten on the next
  sync, and reading it directly costs tens of thousands of tokens.
- Work order status is a tool call, not a text edit: `atlas_publish` (new
  order) or `atlas_set_status` (tick an existing one off).
- No checkoff without green tests. Checkoff is the last step of a turn.
- Pass `verify_symbols=[...]` when closing: functions that are defined but
  never called from production code do not count as delivered. Calls from test
  files and bare string mentions are reported, but never count as wiring.
- A `✅` is a point-in-time acceptance. If a feature breaks later, the old
  order is not reopened — a new one is created.
