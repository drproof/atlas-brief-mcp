"""The wiring gate must not be satisfied by tests or by bare string mentions.

Both loopholes reproduce WO 8: production never reaches the code, yet the gate
reported it as wired.
"""

from __future__ import annotations

from atlas import code, verify


def _write(root, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


DEF = "def apply_damage(x):\n    return x * 2\n"


def test_call_from_test_file_is_reported_but_not_counted(tmp_path):
    _write(tmp_path, "src/dmg.py", DEF)
    _write(
        tmp_path,
        "tests/test_dmg.py",
        "from src.dmg import apply_damage\n\ndef test_it():\n    assert apply_damage(2) == 4\n",
    )

    refs = code.references(tmp_path, "apply_damage")
    assert refs["call_count"] == 0
    assert refs["ref_count"] == 0
    assert refs["test_count"] == 1
    assert refs["tests"][0]["path"] == "tests/test_dmg.py"

    result = verify.check(tmp_path, ["apply_damage"])
    assert result["ok"] is False
    assert result["symbols"][0]["reason"] == "defined, but only called from tests"
    assert "only tests reach it" in verify.refusal(result)

    rendered = code.render(tmp_path, "apply_damage", with_usage=True)
    assert "1 in tests (not counted)" in rendered
    assert "Only tests reach it" in rendered


def test_production_caller_still_passes_alongside_tests(tmp_path):
    _write(tmp_path, "src/dmg.py", DEF)
    _write(tmp_path, "src/combat.py", "from .dmg import apply_damage\n\ndef hit():\n    return apply_damage(3)\n")
    _write(tmp_path, "tests/test_dmg.py", "def test_it():\n    assert apply_damage(2) == 4\n")

    result = verify.check(tmp_path, ["apply_damage"])
    assert result["ok"] is True
    assert result["symbols"][0]["calls"] == 1
    assert result["symbols"][0]["tests"] == 1


def test_test_file_naming_conventions():
    for rel in (
        "tests/helpers.py", "src/__tests__/a.ts", "pkg/dmg_test.go",
        "web/dmg.test.ts", "web/dmg.spec.js", "test_dmg.gd", "src/DmgTest.java",
        "Game.Tests/DamageTests.cs",
    ):
        assert code.is_test_path(rel), rel
    for rel in ("src/dmg.py", "src/contest.py", "src/attestation.ts", "src/latest.gd"):
        assert not code.is_test_path(rel), rel


def test_bare_string_mention_is_not_wiring(tmp_path):
    _write(tmp_path, "src/dmg.py", DEF)
    _write(
        tmp_path,
        "src/log.py",
        'NAME = "apply_damage"\nprint("apply_damage failed")\nREG = {"apply_damage": 1}\n',
    )

    refs = code.references(tmp_path, "apply_damage")
    assert refs["call_count"] == 0
    assert refs["ref_count"] == 0
    assert verify.check(tmp_path, ["apply_damage"])["ok"] is False


def test_string_binding_as_call_argument_still_counts(tmp_path):
    _write(tmp_path, "scripts/unit.gd", "func _on_skill() -> void:\n\tpass\n")
    _write(
        tmp_path,
        "scripts/mgr.gd",
        'func a() -> void:\n\tcall_deferred("_on_skill")\n'
        'func b() -> void:\n\tvar c = Callable(self, &"_on_skill")\n'
        "func c() -> void:\n\tbtn.connect('pressed', self, '_on_skill')\n",
    )
    _write(tmp_path, "src/disp.py", 'def run(o):\n    return getattr(o, "_on_skill")()\n')
    _write(tmp_path, "web/disp.ts", 'export const go = (o: any) => o["_on_skill"]();\n')

    refs = code.references(tmp_path, "_on_skill")
    assert refs["call_count"] == 0
    assert refs["ref_count"] == 5, refs["refs"]


def test_call_inside_fstring_interpolation_counts(tmp_path):
    _write(tmp_path, "src/dmg.py", DEF)
    _write(tmp_path, "src/ui.py", 'def label():\n    return f"dmg={apply_damage(2)}"\n')

    refs = code.references(tmp_path, "apply_damage")
    assert refs["call_count"] == 1


def test_rust_lifetime_does_not_hide_a_call(tmp_path):
    _write(tmp_path, "src/lib.rs", "pub fn apply_damage(x: i32) -> i32 { x * 2 }\n")
    _write(
        tmp_path,
        "src/combat.rs",
        "pub fn hit<'a>(s: &'a str) -> i32 { apply_damage(s.len() as i32) }\n",
    )

    refs = code.references(tmp_path, "apply_damage")
    assert refs["call_count"] == 1


def test_init_scan_flags_function_only_tests_call(tmp_path):
    from atlas import bootstrap

    body = "".join(f"    total += {i}\n" for i in range(20))
    _write(tmp_path, "src/dmg.py", f"def compute_armor_curve(x):\n    total = x\n{body}    return total\n")
    _write(tmp_path, "tests/test_dmg.py", "def test_curve():\n    assert compute_armor_curve(1)\n")

    unwired = [item["symbol"] for item in bootstrap.scan_repository(tmp_path)["unwired"]]
    assert "compute_armor_curve" in unwired


def test_ambiguous_name_is_flagged_in_summary(tmp_path):
    _write(tmp_path, "src/a.py", "def reset_state():\n    pass\n")
    _write(tmp_path, "src/b.py", "def reset_state():\n    pass\n")
    _write(tmp_path, "src/main.py", "from .a import reset_state\n\nreset_state()\n")

    result = verify.check(tmp_path, ["reset_state"])
    assert result["ok"] is True
    assert len(result["symbols"][0]["ambiguous"]) == 2
    assert "2 definitions share this name" in verify.summary(result)


def test_framework_decorator_counts_as_wiring(tmp_path):
    """A FastAPI route or MCP tool is called by the framework, never by name."""
    _write(
        tmp_path,
        "backend/server.py",
        'from fastapi import FastAPI\napp = FastAPI()\n\n\n@app.post("/api/command")\n'
        "async def send_command(req):\n    return {}\n",
    )
    result = verify.check(tmp_path, ["send_command"])
    assert result["ok"] is True
    assert result["symbols"][0]["bound_by"] == ['@app.post("/api/command")']
    assert "bound by" in verify.summary(result)


def test_non_binding_decorator_does_not_hide_dead_code(tmp_path):
    _write(
        tmp_path,
        "src/util.py",
        "import functools\n\n\nclass Tools:\n    @staticmethod\n    @functools.lru_cache\n"
        "    def never_used_helper(x):\n        return x\n",
    )
    result = verify.check(tmp_path, ["never_used_helper"])
    assert result["ok"] is False
    assert "bound_by" not in result["symbols"][0]
