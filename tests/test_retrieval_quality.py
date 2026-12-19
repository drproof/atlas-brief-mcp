"""Retrieval quality: index the README, and never pass off a weak match as the answer."""

from __future__ import annotations

import json

from atlas import bootstrap, config, indexer, localwrite, measure
from atlas import publish as publish_mod
from atlas import search as search_mod


def _project(tmp_path):
    root = tmp_path / "proj"
    (root / "core").mkdir(parents=True)
    (root / "core" / "engine.gd").write_text("func start() -> void:\n\tpass\n", encoding="utf-8")
    (root / "README.md").write_text(
        "# Demo\n\n"
        "## Installation\n\n"
        "Install the package with pip and run the offline test suite with pytest.\n\n"
        "## Spreadsheet balancing\n\n"
        "Balancing cells are updated by row key and column name, never by coordinate.\n",
        encoding="utf-8",
    )
    (root / "AGENTS.md").write_text("# Rules\n\n## Never\n\nInstall nothing.\n", encoding="utf-8")
    bootstrap.init_project(root)
    conn = indexer.open_index(root)
    indexer.refresh(conn, root, force=True)
    return root, conn


def test_root_readme_is_indexed_but_agent_rules_are_not(tmp_path):
    root, conn = _project(tmp_path)

    names = {path.name for path in config.discover(root)}
    assert "README.md" in names
    assert "AGENTS.md" not in names

    hit = json.loads(search_mod.where(conn, "How are balancing cells updated?"))
    assert hit["found"] is True
    assert hit["path"] == "README.md"
    assert "confidence" not in hit


def test_work_order_writers_never_target_the_readme(tmp_path):
    root, _conn = _project(tmp_path)

    targets = {path.name for path in localwrite.targets(root)}
    assert "README.md" not in targets
    assert "ARCHITECTURE.md" in targets


def test_where_flags_a_weak_nearest_neighbour(tmp_path):
    _root, conn = _project(tmp_path)

    # Shares only "install" with the README; the rest of the question is absent.
    hit = json.loads(search_mod.where(conn, "install kubernetes helm chart ingress"))
    assert hit["found"] is True
    assert hit["confidence"] == "low"
    assert "Weak match" in hit["hint"]


def test_plan_does_not_link_a_weak_spec_section(tmp_path):
    root, conn = _project(tmp_path)

    planned = publish_mod.plan(root, conn, "install kubernetes helm chart ingress",
                               steps=["Write the chart"])
    assert planned["verified"] is True
    assert planned["spec_anchor"] == ""


def test_measure_counts_weak_hits_separately(tmp_path):
    root, conn = _project(tmp_path)

    payload = measure.measure(root, conn, questions=[
        "How are balancing cells updated?",
        "install kubernetes helm chart ingress",
    ])
    assert payload["answered"] == 1
    assert payload["weak"] == 1
    rendered = measure.render(payload)
    assert "1 weak" in rendered


def test_compound_word_is_not_a_weak_match(conn):
    """One hyphenated word expands into several variants; it must count once."""
    hit = json.loads(search_mod.where(conn, "Rüstungs-Mitigation"))
    assert hit["found"] is True
    assert "confidence" not in hit


def test_german_question_with_missing_topic_is_weak(conn):
    hit = json.loads(search_mod.where(conn, "Wie funktioniert die Initiative im Kampf?"))
    assert hit.get("confidence") == "low"


def test_adr_folder_is_indexed(tmp_path):
    """The README promises `adr/`; the discovery must deliver it."""
    (tmp_path / "adr").mkdir()
    (tmp_path / "adr" / "0001-use-sqlite.md").write_text("# Use SQLite\n\nBecause.\n", encoding="utf-8")
    assert "0001-use-sqlite.md" in {path.name for path in config.discover(tmp_path)}


def test_monorepo_nested_docs_and_subproject_readmes_are_indexed(tmp_path):
    """A real monorepo kept 81 docs under games/x/docs — none were indexed before."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ARCHITECTURE.md").write_text("# Arch\n\nTop.\n", encoding="utf-8")
    nested = tmp_path / "games" / "dungeon" / "docs"
    nested.mkdir(parents=True)
    (nested / "GDD.md").write_text("# GDD\n\n## Combat\n\nArmor reduces damage.\n", encoding="utf-8")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "README.md").write_text("# Backend\n\nRun uvicorn.\n", encoding="utf-8")
    vendored = tmp_path / "frontend" / "node_modules" / "pkg" / "docs"
    vendored.mkdir(parents=True)
    (vendored / "README.md").write_text("# Foreign\n", encoding="utf-8")

    found = {p.relative_to(tmp_path).as_posix() for p in config.discover(tmp_path)}
    assert "games/dungeon/docs/GDD.md" in found
    assert "backend/README.md" in found
    assert "docs/ARCHITECTURE.md" in found
    assert not any("node_modules" in rel for rel in found)


def test_aliases_live_in_a_versioned_root_file(tmp_path):
    from atlas import normalize

    (tmp_path / "atlas-aliases.yml").write_text(
        "aliases:\n  strom: [energie]\n", encoding="utf-8")
    assert config.aliases_path(tmp_path).name == "atlas-aliases.yml"
    normalize.load_aliases(config.aliases_path(tmp_path))
    try:
        assert "energie" in normalize.terms("Wie funktioniert der Strom?")
    finally:
        normalize.load_aliases(tmp_path / "missing.yml")


def test_legacy_alias_location_still_works(tmp_path):
    legacy = tmp_path / ".atlas"
    legacy.mkdir()
    (legacy / "aliases.yml").write_text("aliases:\n  hp: [hitpoints]\n", encoding="utf-8")
    assert config.aliases_path(tmp_path) == legacy / "aliases.yml"


def _vocab_gap_project(tmp_path):
    """Docs say 'Energie'/'Sicherung'; people ask about 'Strom'."""
    root = tmp_path / "gap"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "systems.md").write_text(
        "# Systeme\n\n"
        "## Waffen & Bord-Systeme\n\n"
        "Acht Waffen an Bord, jede mit eigenem Bord-System und Munition.\n\n"
        "## Energie- & Sicherungs-System\n\n"
        "Jedes Modul zieht Energie aus dem Netz; fällt eine Sicherung, geht es aus.\n\n"
        "## Gegner\n\n"
        "Vier Krisen-Typen greifen die Brücke an.\n",
        encoding="utf-8",
    )
    conn = indexer.open_index(root)
    indexer.refresh(conn, root, force=True)
    return root, conn


def test_synonyms_bridge_a_vocabulary_gap(tmp_path):
    _, conn = _vocab_gap_project(tmp_path)
    question = "Wie funktioniert der Strom an Bord?"

    plain = json.loads(search_mod.where(conn, question))
    assert plain["heading"] != "Energie- & Sicherungs-System"

    bridged = json.loads(search_mod.where(conn, question, synonyms=["Energie", "Sicherung"]))
    assert bridged["heading"] == "Energie- & Sicherungs-System"
    assert "confidence" not in bridged


def test_weak_hint_asks_for_synonyms_then_admits_a_gap(tmp_path):
    _, conn = _vocab_gap_project(tmp_path)
    question = "Wie läuft das Mehrspieler-Matchmaking?"

    first = search_mod.where(conn, question)
    payload = json.loads(first)
    if payload.get("found"):
        assert payload["confidence"] == "low"
        assert "synonyms" in payload["hint"]

    again = json.loads(search_mod.where(conn, question, synonyms=["Online", "Lobby"]))
    assert again.get("found") is False or again.get("confidence") == "low"
    if again.get("found"):
        assert "may not cover" in again["hint"]


def test_synonyms_do_not_change_ranking_when_absent(tmp_path):
    _, conn = _vocab_gap_project(tmp_path)
    question = "Welche Gegner gibt es?"
    assert search_mod.run_search(conn, question) == search_mod.run_search(conn, question, synonyms=[])


def test_search_and_cli_accept_synonyms(tmp_path, capsys):
    from atlas import cli

    root, conn = _vocab_gap_project(tmp_path)
    hits = json.loads(search_mod.search(conn, "Strom", synonyms=["Energie"]))["hits"]
    assert hits and hits[0]["heading"] == "Energie- & Sicherungs-System"

    assert cli.main(["where", "--root", str(root), "Wie funktioniert der Strom an Bord?",
                     "-s", "Energie", "-s", "Sicherung"]) in (0, None)
    assert "Energie- & Sicherungs-System" in capsys.readouterr().out


def test_mcp_tools_expose_synonyms():
    import asyncio

    from atlas import mcp_server

    tools = {tool.name: tool for tool in asyncio.run(mcp_server.mcp.list_tools())}
    for name in ("atlas_where", "atlas_search"):
        assert "synonyms" in tools[name].inputSchema["properties"], name
    assert "synonyms" in mcp_server.INSTRUCTIONS


def test_separable_participle_reaches_the_noun():
    from atlas.normalize import terms

    assert "auflos" in terms("Wie wird ein Angriff aufgelöst?")
    assert "angriff" in terms("Wer hat angegriffen?")
    assert terms("Wie ist das Gewicht?") == ["gewicht"]  # nouns with ge…t stay untouched


def _combat_project(tmp_path):
    """An audio doc repeats 'Kampf'/'Schaden'; the GDD section answers the question."""
    root = tmp_path / "combat"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "AudioDesign.md").write_text(
        "# Sounddesign\n\n## Kampf (Rundenbasiert)\n\n"
        + "Kampf-Treffer, Kampf-Schaden, Schaden-Ticks, Kampf-Musik, Schaden-Sting. " * 8
        + "Jeder Angriff hat einen Sound.\n",
        encoding="utf-8",
    )
    (root / "docs" / "GDD.md").write_text(
        "# Game Design\n\n## Kampf-Auflösung\n\n"
        "Reihenfolge: würfeln, Treffer prüfen, Rüstung abziehen, dann Rückstoß.\n\n"
        "## Shop\n\nTränke kosten 25 Gold.\n",
        encoding="utf-8",
    )
    conn = indexer.open_index(root)
    indexer.refresh(conn, root, force=True)
    return conn


def test_broad_synonyms_do_not_outrank_the_answering_section(tmp_path):
    conn = _combat_project(tmp_path)
    question = "Wie wird ein Angriff aufgelöst?"
    for synonyms in (None, ["Kampf", "Attacke", "Schaden"]):
        hit = json.loads(search_mod.where(conn, question, synonyms=synonyms))
        assert hit["heading"] == "Kampf-Auflösung", synonyms


def test_question_word_absent_from_docs_is_weak_unless_a_synonym_covers_it(tmp_path):
    _, conn = _vocab_gap_project(tmp_path)
    # 'Waffen' and 'Bord' match, but 'Matchmaking' occurs nowhere: not a confident answer.
    hit = json.loads(search_mod.where(conn, "Welche Waffen und welches Matchmaking gibt es an Bord?"))
    assert hit.get("found") is False or hit["confidence"] == "low"

    # 'Kälteschlaf' is unknown too, but the caller's synonym is in the section.
    hit = json.loads(search_mod.where(conn, "Kälteschlaf pro Modul", synonyms=["Energie"]))
    assert hit["heading"] == "Energie- & Sicherungs-System"
    assert "confidence" not in hit


def test_english_inflection_is_not_an_unknown_word(tmp_path):
    root = tmp_path / "en"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "sheets.md").write_text(
        "# Sheets\n\n## Cell updates\n\nCells update by row key and column name.\n\n"
        "## Other\n\nUnrelated text about exports.\n",
        encoding="utf-8",
    )
    conn = indexer.open_index(root)
    indexer.refresh(conn, root, force=True)
    hit = json.loads(search_mod.where(conn, "How are cells updated?"))
    assert hit["heading"] == "Cell updates"
    assert "confidence" not in hit


def test_synonym_match_asks_the_agent_to_check_the_heading(tmp_path):
    _, conn = _vocab_gap_project(tmp_path)
    hit = json.loads(search_mod.where(conn, "Wie funktioniert der Strom an Bord?",
                                      synonyms=["Energie", "Sicherung"]))
    assert hit["via"] == "synonyms"
    assert "heading" in hit["hint"]

    plain = json.loads(search_mod.where(conn, "Welche Gegner gibt es?"))
    assert "via" not in plain  # no extra tokens on ordinary lookups
