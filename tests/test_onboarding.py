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
