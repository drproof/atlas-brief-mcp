"""Stumbling blocks a new user hit following the README (onboarding walkthrough)."""
import json
import shutil
import subprocess

from atlas import bootstrap, cli, verify


def test_missing_root_is_an_error_and_creates_nothing(tmp_path, capsys):
    missing = tmp_path / "examples" / "demo"
    assert cli.main(["--root", str(missing), "doctor"]) == 2
    assert not missing.exists()
    assert "not a directory" in capsys.readouterr().err


def test_init_dry_run_writes_nothing(tmp_path, capsys):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "init", "--dry-run"]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["docs"]


def test_generated_config_and_hook_work_without_atlas_on_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    server = json.loads(bootstrap.mcp_template())["mcpServers"]["atlas"]
    assert server["command"] == "uvx"
    assert server["args"] == ["--from", "atlas-brief-mcp", "atlas", "serve"]
    assert "uvx --from atlas-brief-mcp atlas check" in bootstrap.hook_script()

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/atlas")
    assert json.loads(bootstrap.mcp_template())["mcpServers"]["atlas"]["command"] == "atlas"


def test_check_monitors_committed_symbols_without_the_local_cache(tmp_path):
    """In CI or a fresh clone `.atlas/wo-symbols.yml` (git-ignored) is missing;
    the committed work-order line still names the symbols."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ARCHITECTURE.md").write_text(
        "# Work Orders\n\nWork Order 2 — ✅ DONE (Shipping cost): Spec `x` · "
        "Symbols: `shipping_cost`, `weight_tier`\n",
        encoding="utf-8",
    )
    assert verify.load_wo_symbols(tmp_path) == {2: ["shipping_cost", "weight_tier"]}


def test_root_search_stops_at_the_git_repository(tmp_path, monkeypatch):
    from atlas.config import find_root

    (tmp_path / ".atlas").mkdir()  # an indexed parent folder
    clone = tmp_path / "clone"
    (clone / "src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    monkeypatch.delenv("ATLAS_ROOT", raising=False)
    monkeypatch.delenv("GDD_ROOT", raising=False)
    monkeypatch.chdir(clone / "src")
    assert find_root() == clone.resolve()


def test_cli_text_shows_a_weak_match(tmp_path, capsys):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "orders.md").write_text(
        "# Orders\n\n## Refunds\n\nRefunds go back to the original payment method.\n",
        encoding="utf-8",
    )
    cli.main(["--root", str(tmp_path), "where", "How are refunds and loyalty points handled?"])
    out = capsys.readouterr().out
    assert "Refunds" in out and "⚠" in out


def test_generated_domain_heading_has_no_counts(tmp_path):
    """Counts change with every code edit; in the heading they broke the anchor."""
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "pricing.py").write_text("def price(x):\n    return x\n", encoding="utf-8")
    bootstrap.init_project(tmp_path)
    text = (tmp_path / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    heading = next(line for line in text.splitlines() if line.startswith("### 1."))
    assert "tokens" not in heading and "file" not in heading
    assert "_1 file, ~" in text


def test_old_domain_headings_still_keep_their_notes_on_update():
    old = ("## 1. Domains\n\n### 1.1 shop — 4 files, ~456 tokens  [shop]\n\n"
           "Files (by size):\n\n- `shop/a.py` — 10 lines, ~50 tokens\n\nMy note.\n\n## 2. Risks\n")
    notes = bootstrap._extract_domain_notes(old)
    assert notes["shop"] == "My note."


def test_brief_numbers_its_parts_without_gaps(tmp_path):
    import re

    from atlas import brief, indexer

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "combat.md").write_text(
        "# Combat\n\n## Damage calculation\n\nDamage = attack - armor.\n", encoding="utf-8")
    conn = indexer.open_index(tmp_path)
    indexer.refresh(conn, tmp_path)
    text = brief.build(conn, tmp_path, goal="damage calculation")
    numbers = [int(n) for n in re.findall(r"^## (\d+)\. ", text, re.M)]
    assert numbers == list(range(1, len(numbers) + 1))


def test_log_names_plan_and_refusals(tmp_path):
    from atlas import audit

    audit.log(tmp_path, "plan", wo=2, verified=True)
    audit.log(tmp_path, "set_status_refused", wo=2, refused=True, verified=False)
    lines = audit.render(tmp_path).splitlines()
    assert "plan" in lines[0] and "refused" in lines[1]
    assert lines[0].index(" ok ") == lines[1].index(" refused ")  # aligned columns


def test_never_called_core_symbol_is_marked(tmp_path):
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "pricing.py").write_text(
        "def apply_discount(price):\n" + "".join(f"    price -= {i}\n" for i in range(8)) + "    return price\n\n\n"
        "def legacy_rounding(price):\n" + "".join(f"    price += {i}\n" for i in range(9)) + "    return price\n",
        encoding="utf-8")
    (tmp_path / "shop" / "app.py").write_text(
        "from .pricing import apply_discount\n\nprint(apply_discount(10))\n", encoding="utf-8")
    bootstrap.init_project(tmp_path)
    line = next(l for l in (tmp_path / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8").splitlines()
                if l.startswith("Core symbols:"))
    assert "`legacy_rounding` (never called)" in line
    assert "`apply_discount`" in line and "`apply_discount` (never" not in line


def test_cli_write_commands_print_text_and_fail_on_no_match(tmp_path, capsys):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ARCHITECTURE.md").write_text(
        "# Work Orders\n\nWork Order 1 — ⬜ OPEN (Tax):\n- [ ] Add tax\n", encoding="utf-8")
    assert cli.main(["--root", str(tmp_path), "set-status", "--task", "Add tax", "--status", "done"]) == 0
    out = capsys.readouterr().out
    assert "- [ ] Add tax  ->  - [x] Add tax" in out and not out.lstrip().startswith("{")
    assert cli.main(["--root", str(tmp_path), "set-status", "--wo", "9", "--status", "done"]) == 1
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    assert "Verdict:  ok" in capsys.readouterr().out
