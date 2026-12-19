"""atlas-keywords.yml: search keywords per section, written by an agent."""
import json

from atlas import cli, indexer, keywords, search


def _project(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "combat.md").write_text(
        "# Kampf\n\n## Aktionspunkte\n\nJede Aktion kostet AP; ein Angriff kostet 3 AP.\n\n"
        "## Truhen\n\nTruhen enthalten Gold.\n",
        encoding="utf-8",
    )
    conn = indexer.open_index(tmp_path)
    return conn


def test_keywords_make_a_section_findable_by_everyday_words(tmp_path):
    conn = _project(tmp_path)
    question = "Was kostet ein Schlag mit dem Schwert?"
    before = json.loads(search.where(conn, question))
    assert before.get("heading") != "Aktionspunkte" or before.get("confidence") == "low"

    result = keywords.import_entries(conn, tmp_path, {
        "combat#aktionspunkte": "Schlag Schwert Kosten Zug Runde | Was kostet ein Schlag?",
    })
    assert result["stored"] == 1 and not result["unknown_anchors"]
    indexer.refresh(conn, tmp_path)  # the changed file triggers a full re-index

    after = json.loads(search.where(conn, question))
    assert after["heading"] == "Aktionspunkte"
    assert "confidence" not in after


def test_todo_lists_missing_and_changed_sections(tmp_path):
    conn = _project(tmp_path)
    todo = keywords.todo(conn, tmp_path)
    assert {s["anchor"] for s in todo["sections"]} >= {"combat#aktionspunkte", "combat#truhen"}

    keywords.import_entries(conn, tmp_path, {"combat#truhen": "Kiste Beute Schatz"})
    indexer.refresh(conn, tmp_path)
    assert "combat#truhen" not in {s["anchor"] for s in keywords.todo(conn, tmp_path)["sections"]}

    # The section text changes: its keywords may be stale, so it is listed again.
    doc = tmp_path / "docs" / "combat.md"
    doc.write_text(doc.read_text(encoding="utf-8").replace("Gold.", "Gold und Fallen."), encoding="utf-8")
    indexer.refresh(conn, tmp_path)
    todo = keywords.todo(conn, tmp_path)
    assert todo["changed_since_written"] == 1
    assert keywords.status(conn, tmp_path)["changed_since_written"] == 1


def test_unknown_anchors_are_reported_not_stored(tmp_path):
    conn = _project(tmp_path)
    result = keywords.import_entries(conn, tmp_path, {"combat#nope": "x y"})
    assert result["stored"] == 0 and result["unknown_anchors"] == ["combat#nope"]


def test_cli_import_and_status(tmp_path, capsys):
    _project(tmp_path)
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"combat#truhen": "Kiste Beute"}), encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "keywords", "import", str(batch)]) == 0
    assert (tmp_path / "atlas-keywords.yml").exists()
    assert cli.main(["--root", str(tmp_path), "keywords", "status"]) == 0
    assert "Keywords: 1/" in capsys.readouterr().out
