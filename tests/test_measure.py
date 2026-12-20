"""`atlas measure`: token savings measured on the project itself, not claimed."""

from __future__ import annotations

import json

import pytest

from atlas import indexer, measure


@pytest.fixture
def small_project(tmp_path):
    """A project with enough text so that the baseline carries weight."""
    docs = tmp_path / "docs"
    docs.mkdir()
    body = "Der Reaktor liefert Energie fuer die Hydraulik. " * 40
    for index, name in enumerate(("01-core", "02-combat", "03-lore"), start=1):
        (docs / f"{name}.md").write_text(
            f"---\nid: part{index}\ntitle: Part {index}\n---\n\n"
            f"# Part {index}\n\n{body}\n\n## Detail {index}\n\n{body}\n",
            encoding="utf-8",
        )
    conn = indexer.open_index(tmp_path)
    indexer.refresh(conn, tmp_path, force=True)
    yield tmp_path, conn
    conn.close()


def test_baseline_counts_all_documents(small_project):
    root, conn = small_project

    tokens, docs = measure.document_tokens(conn)

    assert docs == 3
    assert tokens > 2_000


def test_measure_reports_a_saving_per_question(small_project):
    root, conn = small_project

    payload = measure.measure(root, conn, sample=3)

    assert payload["answered"] == 3
    assert payload["missed"] == 0
    assert payload["saved"] > 0.5
    assert payload["naive_total"] == payload["baseline_tokens"] * 3


def test_measure_does_not_count_a_miss_as_a_saving(small_project):
    root, conn = small_project

    payload = measure.measure(root, conn, questions=["zxqv nonexistent topic"])

    assert payload["missed"] == 1
    assert payload["atlas_total"] == 0
    assert payload["saved"] == 0.0
    assert payload["rows"][0]["found"] is False


def test_generated_questions_are_flagged_as_such(small_project):
    """Auto-generated questions contain the section heading — this must be
    stated in the report so the number is not mistaken for an independent benchmark."""
    root, conn = small_project

    payload = measure.measure(root, conn, sample=2)

    assert payload["generated_questions"] is True
    assert "heading" in payload["caveat"]


def test_explicit_questions_have_no_caveat(small_project):
    root, conn = small_project

    payload = measure.measure(root, conn, questions=["Where is Detail 1 described?"])

    assert payload["generated_questions"] is False
    assert payload["caveat"] == ""
    assert payload["answered"] == 1


def test_questions_are_unique(small_project):
    """Two sections with the same heading must not produce duplicate questions."""
    root, conn = small_project

    questions = measure.auto_questions(conn, limit=10)

    assert len(questions) == len(set(questions))


def test_render_shows_the_total(small_project):
    root, conn = small_project

    text = measure.render(measure.measure(root, conn, sample=2))

    assert "Total" in text
    assert "naive" in text and "atlas" in text
    assert "%" in text


def test_json_payload_is_serialisable(small_project):
    root, conn = small_project

    payload = measure.measure(root, conn, sample=2)

    json.dumps(payload)  # must not raise


def test_measure_includes_code_symbol_benchmark(small_project):
    """`atlas measure` also benchmarks `atlas_code_find` against reading full source files."""
    root, conn = small_project
    src = root / "src"
    src.mkdir()
    (src / "monolith.py").write_text(
        ("# large header comment line for realistic file token count\n" * 300)
        + "def compute_critical_damage(base: int, mult: float) -> int:\n"
        + "".join(f"    val_{i} = base + {i}\n" for i in range(15))
        + "    return int(val_14 * mult)\n",
        encoding="utf-8",
    )

    payload = measure.measure(root, conn, sample=2)
    assert "code" in payload
    assert payload["code"]["files"] == 1
    assert payload["code"]["symbols"] == 1
    assert payload["code"]["saved"] > 0.8

    rendered = measure.render(payload)
    assert "Code files: 1" in rendered
    assert "compute_critical_damage" in rendered
    assert "Code Total" in rendered


def test_measure_code_ignores_test_functions(small_project):
    """Test functions (`test_*` or inside `tests/`) must not crowd out production symbols in `atlas measure`."""
    root, conn = small_project
    (root / "tests").mkdir()
    (root / "tests" / "test_giant.py").write_text(
        ("# huge test file\n" * 400)
        + "def test_something_huge():\n"
        + "".join(f"    assert {i} == {i}\n" for i in range(20)),
        encoding="utf-8",
    )
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text(
        "def run_production_pipeline(x: int) -> int:\n"
        "    return x + 1\n",
        encoding="utf-8",
    )

    payload = measure.measure(root, conn, sample=5)
    symbols = [r["symbol"] for r in payload["code"]["rows"]]
    assert "run_production_pipeline" in symbols
    assert "test_something_huge" not in symbols




def test_measure_reports_fixed_tool_overhead(small_project, monkeypatch):
    """The tool schemas sit in every session — the report must not hide that cost."""
    root, conn = small_project
    monkeypatch.delenv("ATLAS_TOOLS", raising=False)

    payload = measure.measure(root, conn)
    overhead = payload["overhead"]

    # Default profile, no spreadsheet bound: only the 8 core tools are served and counted.
    assert overhead["tools"] == 8
    assert overhead["hidden"] == ["atlas_links", "atlas_lint", "atlas_outline", "atlas_search",
                                  "atlas_sheet_append", "atlas_sheet_update", "atlas_sheets",
                                  "atlas_tasks"]
    assert measure.tool_overhead_tokens(conn, mode="docs")["total"] > overhead["total"]
    assert measure.tool_overhead_tokens(conn, mode="all")["total"] > overhead["total"]
    assert overhead["tool_tokens"] > 1_000
    assert overhead["total"] == overhead["tool_tokens"] + overhead["instruction_tokens"]
    assert "Fixed cost per session" in measure.render(payload)


def test_break_even_counts_questions_needed_to_repay_overhead():
    assert measure._break_even(1_000, naive_total=1_000, atlas_total=200, answered=4) == 5
    assert measure._break_even(1_000, naive_total=100, atlas_total=200, answered=4) is None
    assert measure._break_even(1_000, naive_total=0, atlas_total=0, answered=0) is None


def test_google_extra_missing_gives_install_hint(monkeypatch):
    """Without the `[google]` extra the offline core works; Google calls say how to fix it."""
    import builtins

    from atlas import gdocs

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith(("google", "googleapiclient")):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(gdocs.SyncError, match=r"atlas-brief-mcp\[google\]"):
        gdocs.require_google()


def test_cli_measure_with_question_file(small_project, tmp_path, capsys):
    """`atlas measure --questions FILE` is the README's independent benchmark — it must run."""
    from atlas import cli

    root, _conn = small_project
    qfile = tmp_path / "questions.txt"
    qfile.write_text("# comment\nWo liefert der Reaktor Energie?\n", encoding="utf-8")

    code = cli.main(["--root", str(root), "measure", "--questions", str(qfile)])

    assert code in (0, None)
    out = capsys.readouterr().out
    assert "Fixed cost per session" in out
    assert "Questions were derived" not in out
