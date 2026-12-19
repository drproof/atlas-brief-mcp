"""Project root resolution and file discovery."""

from __future__ import annotations

import os
from pathlib import Path

CACHE_DIR = ".atlas"
# Projects created before the rename use `.gdd/`. Continue recognizing them —
# a tool that loses its users' indexes on a rename is a migration headache,
# not a tool.
LEGACY_CACHE_DIR = ".gdd"
DOC_DIRS = ("docs", "specs", "adr", "atlas", "gdd")
DEFAULT_EXCLUDES = ("_legacy_archive", "_archive", "node_modules", ".git", ".godot", ".venv", "art_source")


def cache_dir(root: Path) -> Path:
    """Return the config directory: `.atlas/`, else legacy `.gdd/`, else the new path."""
    primary = root / CACHE_DIR
    if primary.is_dir():
        return primary
    legacy = root / LEGACY_CACHE_DIR
    if legacy.is_dir():
        return legacy
    return primary


def _home() -> Path:
    try:
        return Path.home().resolve()
    except RuntimeError:  # home directory cannot be determined (exotic environments)
        return Path("/")


def find_root(explicit: str | None = None) -> Path:
    """Determine the project root.

    Order: explicit path > ATLAS_ROOT/GDD_ROOT > upward search for
    .atlas/ or .gdd/ > gdd/ or specs/ > the git repository root > cwd.

    **The home directory is never a project.** That is where the global config
    folder `~/.atlas` (or `~/.gdd` with token and client secret) lives — accepting
    it as a marker turns `C:\\Users\\<name>` into a project and scans the entire
    user directory on `atlas init`. The upward search therefore stops at home,
    not at the filesystem root.
    """
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("ATLAS_ROOT") or os.environ.get("GDD_ROOT")
    if env:
        return Path(env).expanduser().resolve()

    cwd = Path.cwd().resolve()
    home = _home()
    for candidate in (cwd, *cwd.parents):
        if candidate == home:
            break  # no project exists above the home directory
        if (candidate / CACHE_DIR).is_dir() or (candidate / LEGACY_CACHE_DIR).is_dir():
            return candidate
        if (candidate / "gdd").is_dir():
            return candidate
        if (candidate / "specs").is_dir() and any((candidate / "specs").glob("*.md")):
            return candidate
        if (candidate / ".git").exists():
            # The repository root is the project. Searching on past it made a
            # fresh clone inside another indexed folder index the parent.
            return candidate
    return cwd


ALIASES_FILE = "atlas-aliases.yml"


def aliases_path(root: Path) -> Path:
    """Project synonyms: `atlas-aliases.yml` in the project root, versioned with Git.

    Falls back to the legacy `.atlas/aliases.yml`. That location lives in the
    git-ignored cache folder, so a team could never share its synonyms.
    """
    primary = root / ALIASES_FILE
    if primary.exists():
        return primary
    legacy = cache_dir(root) / "aliases.yml"
    return legacy if legacy.exists() else primary


def index_path(root: Path) -> Path:
    return cache_dir(root) / "index.sqlite"


# Never descend into these while looking for nested documentation folders:
# dependencies, build output and caches can hold thousands of foreign READMEs.
_NESTED_SKIP = frozenset({
    "node_modules", "vendor", "third_party", "site-packages", "venv", "env",
    "build", "dist", "target", "out", "bin", "obj", "__pycache__", "addons",
}) | frozenset(DEFAULT_EXCLUDES)
NESTED_DOC_DEPTH = 4


def nested_doc_dirs(root: Path, max_depth: int = NESTED_DOC_DEPTH) -> list[Path]:
    """Return doc folders below the top level: `games/x/docs`, `services/api/specs` …

    Monorepos keep documentation next to each sub-project. Looking only at the
    top level indexed one generated file in a real 270-document repository.
    Top-level doc folders are handled by `doc_dirs`; a folder already inside a
    doc folder is covered by it and not listed again.
    """
    found: list[Path] = []
    for dirpath, dirnames, _files in os.walk(root, onerror=lambda _e: None):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        keep = []
        for name in sorted(dirnames):
            if name.startswith(".") or name.lower() in _NESTED_SKIP:
                continue
            if name.lower() in DOC_DIRS and depth >= 1:
                found.append(current / name)
                continue  # its contents are walked by `discover`
            if depth == 0 and name.lower() in DOC_DIRS:
                continue  # top-level doc folder: already in `doc_dirs`
            if depth + 1 < max_depth:
                keep.append(name)
        dirnames[:] = keep
    return found


def subproject_readmes(root: Path) -> list[Path]:
    """README.md of first-level sub-projects (`backend/README.md`, `frontend/README.md`)."""
    readmes: list[Path] = []
    try:
        children = sorted(root.iterdir())
    except OSError:
        return readmes
    for child in children:
        if (not child.is_dir() or child.name.startswith(".")
                or child.name.lower() in _NESTED_SKIP or child.name.lower() in DOC_DIRS):
            continue
        for name in ("README.md", "readme.md", "Readme.md"):
            candidate = child / name
            if candidate.is_file():
                readmes.append(candidate)
                break
    return readmes


def doc_dirs(root: Path) -> list[Path]:
    """Return documentation directories: docs/, specs/, adr/, atlas/, gdd/ — plus the sync cache.

    The cache lives under `.atlas/cache` (or `.gdd/cache` in legacy projects)
    and is only read, never written to directly.
    """
    found = [root / d for d in DOC_DIRS if (root / d).is_dir()]
    for nested in nested_doc_dirs(root):
        if nested not in found:
            found.append(nested)
    for cdir in (root / CACHE_DIR / "cache", root / LEGACY_CACHE_DIR / "cache"):
        if cdir.is_dir() and cdir not in found:
            found.append(cdir)
    return found or [root]


# Top-level Markdown that is not project documentation: agent rule files tell
# the agent how to behave (it already has them loaded), a license is boilerplate.
ROOT_DOC_EXCLUDES = frozenset({
    "agents.md", "claude.md", "gemini.md", "copilot-instructions.md",
    "license.md", "licence.md", "code_of_conduct.md",
})


def root_docs(root: Path) -> list[Path]:
    """Return top-level Markdown docs such as README.md, CONTRIBUTING.md, CHANGELOG.md.

    In most repositories the README *is* the documentation. Indexing only
    docs/ & co. left questions about installation, setup or testing without a
    real hit, and `where` fell back to the nearest weak match instead.
    """
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    return [
        path for path in entries
        if path.is_file()
        and path.name.lower().endswith((".md", ".markdown"))
        and path.name.lower() not in ROOT_DOC_EXCLUDES
    ]


def discover(root: Path, excludes: tuple[str, ...] = DEFAULT_EXCLUDES,
             include_root_docs: bool = True) -> list[Path]:
    """Return all Markdown files in the documentation directories, excluding ignored patterns.

    `include_root_docs` adds top-level docs (README.md …) for search. Writers
    pass False: a Work Order status line never belongs in a README.
    """
    files: list[Path] = (
        list(root_docs(root)) + subproject_readmes(root) if include_root_docs else []
    )
    for base in doc_dirs(root):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames
                if d not in excludes and not d.startswith(".")
            ]
            for name in filenames:
                if name.lower().endswith((".md", ".markdown")):
                    files.append(Path(dirpath) / name)
    return sorted(set(files))
