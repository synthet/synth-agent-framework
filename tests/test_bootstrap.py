"""Combinatorial tests for bootstrap.py: seed every supported stack and prove the output."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import bootstrap  # noqa: E402

STACKS = sorted(bootstrap.STACK_DEFAULTS)
RAW_PLACEHOLDER_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")

# Placeholders bootstrap.py is responsible for resolving. Other ${...} tokens
# (e.g. shell examples in scripts) are intentionally left alone.
KNOWN_KEYS = frozenset(
    ["PROJECT_NAME", "PROJECT_SLUG", "PROJECT_DESC", "REPO_URL", "STACK", "MCP_PREFIX",
     "BUILD_CMD", "TEST_CMD", "LINT_CMD", *bootstrap.BOARD_KEYS]
)


def unresolved_placeholders(text: str) -> list[str]:
    return [k for k in RAW_PLACEHOLDER_RE.findall(text) if k in KNOWN_KEYS]

# Files every seeded project must contain.
REQUIRED_FILES = [
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "CHANGELOG.md",
    "env.example",
    ".gitignore",
    ".mcp.json",
    ".claude/rules/sdlc-core.md",
    ".claude/commands/spec.md",
    ".claude/skills/validate-implementation/SKILL.md",
    ".cursor/rules/sdlc-core.mdc",
    ".cursor/commands/spec.md",
    ".agents/skills/validate-implementation/SKILL.md",
    ".codex/config.toml",
    ".codex/README.md",
    ".codex/agents/pr-ready-hygiene.toml",
    ".agent/SAFETY.md",
    ".agent/backlog/README.md",
    ".agent/backlog/providers/agent-flow.md",
    ".agent/backlog/providers/local-markdown.md",
    ".agent/backlog/providers/github-issues.md",
    ".agent/backlog/providers/github-projects.md",
    ".agent/backlog/providers/linear.md",
    ".agent/backlog/providers/jira.md",
    ".agent-memory/memory.md",
    "docs/CANONICAL_SOURCES.md",
    "scripts/sync_assistant_trees.py",
    "scripts/ci/check_agent_frontmatter.py",
    "scripts/ci/check_secrets.py",
    "scripts/generate_project_boilerplate.py",
    ".github/workflows/project-ci.yml",
    ".github/workflows/dependency-review.yml",
    ".github/workflows/codeql.yml",
]

# Framework-only paths that must NOT ship to seeded projects.
# `.github` is intentionally generated when CI templates are included.
FRAMEWORK_ONLY = [
    "bootstrap.py", "tests", ".git",
    # The framework's own plugin and marketplace manifests: a seeded project must not publish
    # a marketplace under the framework's name or re-ship its plugins.
    ".claude-plugin", ".cursor-plugin", ".claude/.claude-plugin", ".cursor/.cursor-plugin", "plugins", "scripts/build_plugin_manifests.py",
]


def run_bootstrap(tmp_path: Path, stack: str, extra: list[str] | None = None) -> Path:
    target = tmp_path / f"seeded-{stack}"
    argv = [
        "bootstrap.py",
        "--target", str(target),
        "--name", "Demo App",
        "--desc", "A demo project",
        "--stack", stack,
        "--repo-url", "https://github.com/example/demo-app",
        *(extra or []),
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv
    return target


def iter_text_files(root: Path):
    for p in root.rglob("*"):
        if p.is_file() and bootstrap.is_text(p):
            yield p


@pytest.mark.parametrize("stack", STACKS)
def test_seed_stack(tmp_path: Path, stack: str) -> None:
    target = run_bootstrap(tmp_path, stack)

    for rel in REQUIRED_FILES:
        assert (target / rel).is_file(), f"missing {rel}"
    for rel in FRAMEWORK_ONLY:
        assert not (target / rel).exists(), f"framework-only path shipped: {rel}"

    for p in iter_text_files(target):
        leftover = unresolved_placeholders(p.read_text(encoding="utf-8"))
        assert not leftover, f"raw placeholders {leftover} left in {p.relative_to(target)}"

    agents = (target / "AGENTS.md").read_text(encoding="utf-8")
    if stack != "generic":
        assert bootstrap.STACK_DEFAULTS[stack]["TEST_CMD"] in agents

    claude_md = (target / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Demo App" in claude_md
    assert "\n@AGENTS.md\n" in claude_md


def test_plugin_manifests_are_neither_seeded_nor_adopted() -> None:
    # Seeding and --adopt both copy from iter_sources(), so excluding the manifests there covers both.
    rels = {src.relative_to(bootstrap.FRAMEWORK_ROOT).as_posix() for src in bootstrap.iter_sources()}
    for path in FRAMEWORK_ONLY[3:]:
        assert not any(r == path or r.startswith(path + "/") for r in rels), f"{path} would be copied"


def test_ci_workflows_included_by_default(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python")

    workflows = target / ".github" / "workflows"
    assert (workflows / "project-ci.yml").is_file()
    assert (workflows / "dependency-review.yml").is_file()
    assert (workflows / "codeql.yml").is_file()

    project_ci = (workflows / "project-ci.yml").read_text(encoding="utf-8")
    assert "permissions:" in project_ci
    assert "contents: read" in project_ci
    assert bootstrap.STACK_DEFAULTS["python"]["BUILD_CMD"] in project_ci
    assert bootstrap.STACK_DEFAULTS["python"]["TEST_CMD"] in project_ci
    assert bootstrap.STACK_DEFAULTS["python"]["LINT_CMD"] in project_ci

    dependency_review = (workflows / "dependency-review.yml").read_text(encoding="utf-8")
    codeql = (workflows / "codeql.yml").read_text(encoding="utf-8")
    assert "contents: read" in dependency_review
    assert "actions/dependency-review-action" in dependency_review
    assert "contents: read" in codeql
    assert "github/codeql-action/init" in codeql


def test_python_project_ci_installs_its_tools_and_lints_project_code(tmp_path: Path) -> None:
    project_ci = (run_bootstrap(tmp_path, "python") / ".github" / "workflows" / "project-ci.yml").read_text(encoding="utf-8")
    assert "actions/setup-python@" in project_ci
    assert "pip install ruff pytest" in project_ci
    assert "ruff check src tests" in project_ci
    assert "ruff check ." not in project_ci  # would lint the copied agent scaffolding
    assert project_ci.index("pip install ruff pytest") < project_ci.index("ruff check src tests")


def test_non_python_project_ci_has_no_python_setup(tmp_path: Path) -> None:
    project_ci = (run_bootstrap(tmp_path, "node") / ".github" / "workflows" / "project-ci.yml").read_text(encoding="utf-8")
    assert "setup-python" not in project_ci
    assert "${" not in project_ci


def test_unfilled_project_ci_template_keeps_the_setup_slot_in_a_comment() -> None:
    # The project template ships this file unfilled until init_project.py runs; a bare
    # ${CI_SETUP} line inside steps: is invalid YAML, so GitHub would reject the workflow.
    template = (bootstrap.FRAMEWORK_ROOT / ".github-template" / "workflows" / "project-ci.yml").read_text(encoding="utf-8")
    slot = next(line for line in template.splitlines() if "${CI_SETUP}" in line)
    assert slot.lstrip().startswith("#")


def test_ci_workflows_can_be_intentionally_skipped(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python", ["--no-include-ci"])

    assert not (target / ".github" / "workflows" / "project-ci.yml").exists()
    assert not (target / ".github" / "workflows" / "dependency-review.yml").exists()
    assert not (target / ".github" / "workflows" / "codeql.yml").exists()
    assert not (target / ".github-template").exists()


def test_include_ci_flag_is_explicit_default(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python", ["--include-ci"])

    assert (target / ".github" / "workflows" / "project-ci.yml").is_file()
    assert (target / ".github" / "workflows" / "dependency-review.yml").is_file()
    assert (target / ".github" / "workflows" / "codeql.yml").is_file()


def test_backlog_skill_maps_logical_states_to_selected_provider() -> None:
    skill = (REPO_ROOT / ".claude/skills/backlog-queue/SKILL.md").read_text(encoding="utf-8")

    assert "Treat Ready/Claimed/In Progress/Blocked/Review/Done as logical states" in skill
    assert "instead of assuming a GitHub Projects" in skill


def test_backlog_skill_does_not_require_github_projects_ids_by_default() -> None:
    skill = (REPO_ROOT / ".claude/skills/backlog-queue/SKILL.md").read_text(encoding="utf-8")

    assert "Do not require GitHub Projects IDs unless GitHub Projects is the" in skill
    assert "selected provider" in skill


def test_project_readme_points_to_backlog_provider_choice(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python")
    readme = (target / "README.md").read_text(encoding="utf-8")

    assert "choose a backlog provider" in readme
    assert "optional provider IDs" in readme
    assert "GitHub Projects" in readme


def test_github_projects_ids_are_optional_provider_todo_markers(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python")
    workflow = (target / "docs/project/00-backlog-workflow.md").read_text(encoding="utf-8")
    projects_provider = (target / ".agent/backlog/providers/github-projects.md").read_text(encoding="utf-8")

    assert "TODO(PROJECT_BOARD_URL)" not in workflow
    assert "TODO(PROJECT_BOARD_URL)" in projects_provider
    assert "Missing GitHub Projects board IDs are not mandatory" in workflow
    assert not unresolved_placeholders(workflow)
    assert not unresolved_placeholders(projects_provider)


def test_assistant_trees_consistent(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "generic")
    claude_cmds = {p.name for p in (target / ".claude/commands").glob("*.md")}
    cursor_cmds = {p.name for p in (target / ".cursor/commands").glob("*.md")}
    assert claude_cmds == cursor_cmds

    claude_skills = {p.name for p in (target / ".claude/skills").iterdir() if p.is_dir()}
    cursor_skills = {p.name for p in (target / ".cursor/skills").iterdir() if p.is_dir()}
    assert claude_skills == cursor_skills

    codex_skills = {p.name for p in (target / ".agents/skills").iterdir() if p.is_dir()}
    assert claude_skills == codex_skills

    claude_rules = {p.stem for p in (target / ".claude/rules").glob("*.md")}
    cursor_rules = {p.stem for p in (target / ".cursor/rules").glob("*.mdc")}
    assert claude_rules == cursor_rules

    claude_agents = {p.stem for p in (target / ".claude/agents").glob("*.md")}
    codex_agents = {p.stem for p in (target / ".codex/agents").glob("*.toml")}
    assert claude_agents == codex_agents


def test_seeded_codex_toml_is_valid(tmp_path: Path) -> None:
    import tomllib

    target = run_bootstrap(tmp_path, "generic")
    config = tomllib.loads((target / ".codex/config.toml").read_text(encoding="utf-8"))
    assert config["agents"]["max_threads"] == 4
    assert config["mcp_servers"]["openaiDeveloperDocs"]["url"].startswith("https://")

    for agent_path in (target / ".codex/agents").glob("*.toml"):
        agent = tomllib.loads(agent_path.read_text(encoding="utf-8"))
        assert agent["name"] == agent_path.stem
        assert agent["description"]
        assert agent["developer_instructions"]


def test_working_dirs_kept_empty(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python")
    for rel in bootstrap.EMPTY_KEEP_DIRS:
        d = target / rel
        assert d.is_dir(), f"missing working dir {rel}"
        contents = [p.name for p in d.iterdir()]
        assert contents in ([], [".gitkeep"]), f"{rel} not empty: {contents}"


def test_include_boilerplate_generates_python_starter(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "python", ["--include-boilerplate"])

    assert (target / "pyproject.toml").is_file()
    assert (target / "src" / "demo_app" / "__init__.py").is_file()
    assert (target / "tests" / "test_smoke.py").is_file()
    pyproject = (target / "pyproject.toml").read_text(encoding="utf-8")
    assert 'description = "A demo project"' in pyproject
    smoke_test = (target / "tests" / "test_smoke.py").read_text(encoding="utf-8")
    assert "hello from demo-app" in smoke_test

def test_include_boilerplate_generates_node_starter(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "node", ["--include-boilerplate"])

    assert (target / "package.json").is_file()
    assert (target / "tsconfig.json").is_file()
    assert (target / "src" / "index.ts").is_file()
    assert (target / "test" / "smoke.test.mjs").is_file()
    package_json = (target / "package.json").read_text(encoding="utf-8")
    assert '"description": "A demo project"' in package_json

def test_include_boilerplate_generates_go_starter(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "go", ["--include-boilerplate"])

    assert (target / "go.mod").is_file()
    assert (target / "main.go").is_file()
    assert (target / "main_test.go").is_file()
    assert "func Greeting() string" in (target / "main.go").read_text(encoding="utf-8")


def test_include_boilerplate_generates_rust_starter(tmp_path: Path) -> None:
    target = run_bootstrap(tmp_path, "rust", ["--include-boilerplate"])

    assert (target / "Cargo.toml").is_file()
    assert (target / "src" / "lib.rs").is_file()
    assert (target / "tests" / "smoke.rs").is_file()
    cargo = (target / "Cargo.toml").read_text(encoding="utf-8")
    assert 'name = "demo_app"' in cargo
    assert 'description = "A demo project"' in cargo
    lib = (target / "src" / "lib.rs").read_text(encoding="utf-8")
    assert "hello from demo-app" in lib


def test_generate_project_boilerplate_does_not_overwrite_without_force(tmp_path: Path) -> None:
    from scripts.generate_project_boilerplate import generate_boilerplate

    (tmp_path / "package.json").write_text('{"name":"custom"}\n', encoding="utf-8")
    written = generate_boilerplate(tmp_path, "node", "demo-app")

    assert tmp_path / "package.json" not in written
    assert (tmp_path / "package.json").read_text(encoding="utf-8") == '{"name":"custom"}\n'
    assert (tmp_path / "src" / "index.ts").is_file()


def test_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "seeded-dry"
    argv = [
        "bootstrap.py", "--target", str(target), "--name", "Demo App",
        "--stack", "python", "--dry-run",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv
    assert not target.exists()
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "AGENTS.md" in out




def test_boilerplate_sanitizes_identifiers_and_escapes_metadata(tmp_path: Path) -> None:
    from scripts.generate_project_boilerplate import generate_boilerplate

    generate_boilerplate(tmp_path / "python", "python", "123 Demo!", 'A "quoted" demo')
    pyproject = (tmp_path / "python" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "123 Demo!"' in pyproject
    assert 'description = "A \\"quoted\\" demo"' in pyproject
    package_init = tmp_path / "python" / "src" / "project_123_demo" / "__init__.py"
    assert package_init.is_file()

    generate_boilerplate(tmp_path / "go", "go", "!!!")
    go_mod = (tmp_path / "go" / "go.mod").read_text(encoding="utf-8")
    assert go_mod.startswith("module app")

    generate_boilerplate(tmp_path / "rust", "rust", "123 Demo!", 'A "quoted" demo')
    cargo = (tmp_path / "rust" / "Cargo.toml").read_text(encoding="utf-8")
    assert 'name = "project_123_demo"' in cargo
    assert 'description = "A \\"quoted\\" demo"' in cargo


def test_dry_run_shows_boilerplate_marker(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "seeded-dry-boilerplate"
    argv = [
        "bootstrap.py",
        "--target",
        str(target),
        "--name",
        "Demo App",
        "--stack",
        "python",
        "--include-boilerplate",
        "--dry-run",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv

    assert not target.exists()
    out = capsys.readouterr().out
    assert "<generated python boilerplate>" in out


def test_generate_project_boilerplate_cli_writes_project_desc(tmp_path: Path) -> None:
    from scripts import generate_project_boilerplate

    target = tmp_path / "cli-generated"
    argv = [
        "generate_project_boilerplate.py",
        "--target",
        str(target),
        "--stack",
        "node",
        "--project-slug",
        "demo-app",
        "--project-desc",
        "CLI generated demo",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert generate_project_boilerplate.main() == 0
    finally:
        sys.argv = old_argv

    package_json = (target / "package.json").read_text(encoding="utf-8")
    assert '"description": "CLI generated demo"' in package_json


def test_non_empty_target_rejected(tmp_path: Path) -> None:
    target = tmp_path / "occupied"
    target.mkdir()
    (target / "existing.txt").write_text("hi", encoding="utf-8")
    argv = ["bootstrap.py", "--target", str(target), "--name", "Demo App"]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 1
    finally:
        sys.argv = old_argv


def test_adopt_preserves_readme_agents_and_skips_ci(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    (target / "README.md").write_text("# Keep me\n", encoding="utf-8")
    (target / "CHANGELOG.md").write_text("## Kept\n", encoding="utf-8")
    (target / "AGENTS.md").write_text("# Engineering\n\nDo not lose this paragraph.\n", encoding="utf-8")
    (target / ".gitignore").write_text("/target\n", encoding="utf-8")
    (target / ".mcp.json").write_text('{"mcpServers":{"github":{"command":"npx"}}}\n', encoding="utf-8")
    workflows = target / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("name: existing\n", encoding="utf-8")
    specs = target / ".agents" / "specs"
    specs.mkdir(parents=True)
    (specs / "kept.md").write_text("keep-spec\n", encoding="utf-8")

    argv = [
        "bootstrap.py",
        "--target",
        str(target),
        "--name",
        "Demo App",
        "--stack",
        "rust",
        "--adopt",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv

    assert (target / "README.md").read_text(encoding="utf-8") == "# Keep me\n"
    assert (target / "CHANGELOG.md").read_text(encoding="utf-8") == "## Kept\n"
    agents = (target / "AGENTS.md").read_text(encoding="utf-8")
    assert "Do not lose this paragraph." in agents
    assert bootstrap.ADOPT_SCAFFOLD_BEGIN in agents
    assert "cargo test" in agents
    assert (target / "CLAUDE.md").is_file()
    gitignore = (target / ".gitignore").read_text(encoding="utf-8")
    assert "/target" in gitignore
    assert ".agent-runs/" in gitignore
    mcp = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))
    assert "github" in mcp["mcpServers"]
    assert "_examples" in mcp
    assert (workflows / "ci.yml").read_text(encoding="utf-8") == "name: existing\n"
    assert not (workflows / "project-ci.yml").exists()
    assert (specs / "kept.md").read_text(encoding="utf-8") == "keep-spec\n"
    leftover = unresolved_placeholders((target / "CLAUDE.md").read_text(encoding="utf-8"))
    assert not leftover


def test_adopt_auto_detect_does_not_rewrite_existing_agents_guide(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    (target / "README.md").write_text("# Keep me\n", encoding="utf-8")
    (target / "AGENTS.md").write_text(
        "# Engineering\n\n- `cargo test --doc` - Run doc tests\n- `cargo test` - crate tests\n",
        encoding="utf-8",
    )
    (target / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (target / ".config" / "nextest.toml").parent.mkdir(parents=True)
    (target / ".config" / "nextest.toml").write_text("[profile.default]\n", encoding="utf-8")

    argv = [
        "bootstrap.py",
        "--target",
        str(target),
        "--name",
        "Demo App",
        "--stack",
        "rust",
        "--adopt",
        "--auto-detect",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv

    agents = (target / "AGENTS.md").read_text(encoding="utf-8")
    assert "- `cargo test --doc` - Run doc tests" in agents
    assert "- `cargo test` - crate tests" in agents
    assert "cargo nextest run" in agents
    claude = (target / "CLAUDE.md").read_text(encoding="utf-8")
    assert "\n@AGENTS.md\n" in claude


def test_adopt_skips_rules_instruction_pointers(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    (target / "README.md").write_text("# Keep me\n", encoding="utf-8")
    (target / ".rules").write_text("# Rust coding guidelines\nUse ./script/clippy\n", encoding="utf-8")
    pointer = ".rules\n"
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        (target / name).write_text(pointer, encoding="utf-8")
    (target / "Cargo.toml").write_text(
        '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (target / ".config" / "nextest.toml").parent.mkdir(parents=True)
    (target / ".config" / "nextest.toml").write_text("[profile.default]\n", encoding="utf-8")

    argv = [
        "bootstrap.py",
        "--target",
        str(target),
        "--name",
        "Demo App",
        "--stack",
        "rust",
        "--adopt",
        "--auto-detect",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv

    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        assert (target / name).read_text(encoding="utf-8") == pointer
    assert (target / ".rules").read_text(encoding="utf-8") == (
        "# Rust coding guidelines\nUse ./script/clippy\n"
    )
    assert bootstrap.ADOPT_SCAFFOLD_BEGIN not in pointer
    assert (target / ".agent" / "SAFETY.md").is_file()
    assert (target / ".claude" / "skills" / "validate-implementation" / "SKILL.md").is_file()


def test_adopt_names_commands_in_claude_md_when_agents_is_a_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "existing"
    (target / ".config").mkdir(parents=True)
    (target / "README.md").write_text("# Keep me\n", encoding="utf-8")
    (target / ".rules").write_text("# Rust coding guidelines\n", encoding="utf-8")
    (target / "AGENTS.md").write_text(".rules\n", encoding="utf-8")
    (target / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    (target / ".config" / "nextest.toml").write_text("[profile.default]\n", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["bootstrap.py", "--target", str(target), "--name", "Demo App", "--stack", "rust", "--adopt", "--auto-detect"],
    )
    assert bootstrap.main() == 0
    assert (target / "AGENTS.md").read_text(encoding="utf-8") == ".rules\n"
    claude = (target / "CLAUDE.md").read_text(encoding="utf-8")
    assert "@AGENTS.md" in claude and "cargo nextest run" in claude


def test_adopt_imports_git_symlink_skills(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    (target / "README.md").write_text("# App\n", encoding="utf-8")
    (target / "AGENTS.md").write_text("# Guide\n", encoding="utf-8")
    skill_dir = target / ".agents" / "skills" / "warp-only"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: warp-only\ndescription: Warp-only skill\n---\n# Warp only\n",
        encoding="utf-8",
    )
    claude_skills = target / ".claude" / "skills"
    claude_skills.parent.mkdir(parents=True, exist_ok=True)
    claude_skills.write_text("../.agents/skills\n", encoding="utf-8")

    argv = [
        "bootstrap.py",
        "--target",
        str(target),
        "--name",
        "Demo App",
        "--stack",
        "rust",
        "--adopt",
    ]
    old_argv = sys.argv
    sys.argv = argv
    try:
        assert bootstrap.main() == 0
    finally:
        sys.argv = old_argv

    claude_skills = target / ".claude" / "skills"
    assert claude_skills.is_dir()
    assert not claude_skills.is_file()
    assert (claude_skills / "warp-only" / "SKILL.md").is_file()
    assert (claude_skills / "validate-implementation" / "SKILL.md").is_file()
    assert (claude_skills / "rust-testing" / "SKILL.md").is_file()


def test_private_and_working_dir_files_are_not_seeded_from_source_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "framework"
    source.mkdir()
    public_files = [
        "AGENTS.md",
        "CLAUDE.md",
        ".gitignore",
        "env.example",
        ".cursor/mcp.example.json",
        ".agent/scratch/.gitkeep",
    ]
    private_files = [
        ".cursor/mcp.json",
        ".claude/settings.local.json",
        "secrets.json",
        ".env",
        ".env.local",
        ".agent/scratch/local-notes.md",
    ]
    for rel in [*public_files, *private_files]:
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"contents for {rel}\n", encoding="utf-8")

    monkeypatch.setattr(bootstrap, "FRAMEWORK_ROOT", source)
    monkeypatch.setattr(
        bootstrap,
        "_tracked_source_paths",
        lambda: sorted(Path(rel) for rel in [*public_files, *private_files]),
    )

    target = run_bootstrap(tmp_path, "python", ["--no-include-ci"])

    assert (target / ".cursor/mcp.example.json").is_file()
    assert (target / ".agent/scratch").is_dir()
    assert (target / ".agent/scratch/.gitkeep").is_file()
    for rel in private_files:
        if rel == ".agent/scratch/local-notes.md":
            assert not (target / rel).exists(), "working-dir contents should not be seeded"
        else:
            assert not (target / rel).exists(), f"private source path seeded: {rel}"


# --------------------------------------------------------------------------- backlog provider


def _which(present: bool):
    return lambda name: f"/bin/{name}" if present and name == "agent-flow" else None


def test_resolve_backlog_prefers_agent_flow_when_installed() -> None:
    assert bootstrap.resolve_backlog("auto", which=_which(True)) == ("agent-flow", False)
    assert bootstrap.resolve_backlog("auto", which=_which(False)) == ("local-markdown", False)
    assert bootstrap.resolve_backlog("github-issues", which=_which(True)) == ("github-issues", True)
    assert bootstrap.resolve_backlog("agent-flow", which=_which(False)) == ("agent-flow", True)


class _Recorder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail_on = fail_on

    def __call__(self, argv: list[str], cwd: Path):
        import subprocess

        self.calls.append(argv)
        code = 1 if self.fail_on and argv[1] == self.fail_on else 0
        return subprocess.CompletedProcess(argv, code, stdout="", stderr="boom: not allowed\n" if code else "")


def test_setup_agent_flow_runs_init_then_framework_install(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    run = _Recorder()
    assert bootstrap.setup_agent_flow(tmp_path, run=run, which=_which(True)) is None
    assert [c[1] for c in run.calls] == ["init", "install"]
    assert run.calls[1][2:4] == ["--framework", str(tmp_path)]


def test_setup_agent_flow_skips_init_when_already_initialised(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".agent-flow").mkdir()
    (tmp_path / ".agent-flow" / "config.json").write_text("{}", encoding="utf-8")
    run = _Recorder()
    assert bootstrap.setup_agent_flow(tmp_path, run=run, which=_which(True)) is None
    assert [c[1] for c in run.calls] == ["install"]


def test_setup_agent_flow_reports_missing_cli_git_and_failures(tmp_path: Path) -> None:
    assert "not on PATH" in bootstrap.setup_agent_flow(tmp_path, run=_Recorder(), which=_which(False))
    run = _Recorder()
    assert "not a git repository" in bootstrap.setup_agent_flow(tmp_path, run=run, which=_which(True))
    assert run.calls == []
    (tmp_path / ".git").mkdir()
    problem = bootstrap.setup_agent_flow(tmp_path, run=_Recorder(fail_on="init"), which=_which(True))
    assert problem == "`agent-flow init` failed: boom: not allowed"


@pytest.mark.parametrize("provider, explicit, problem, expected", [
    ("agent-flow", True, None, "agent-flow is set up"),
    ("agent-flow", True, "x", "requested but not set up (x)"),
    ("agent-flow", False, None, "it is the default provider"),
    ("local-markdown", False, None, "Local Markdown"),
    ("github-projects", True, None, "GitHub Projects TODO"),
])
def test_backlog_next_step_wording(provider: str, explicit: bool, problem: str | None, expected: str) -> None:
    assert expected in bootstrap.backlog_next_step(provider, explicit, problem)


def test_auto_backlog_recommends_without_running_agent_flow(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(bootstrap.shutil, "which", _which(True))
    calls: list[list[str]] = []
    monkeypatch.setattr(bootstrap, "_run_cmd", lambda argv, cwd: calls.append(argv))
    target = run_bootstrap(tmp_path, "generic")
    out = capsys.readouterr().out
    assert "agent-flow is installed, so it is the default provider" in out
    assert calls == []
    assert not (target / ".agent-flow").exists()


def test_explicit_local_markdown_names_the_items_file(tmp_path: Path, capsys) -> None:
    run_bootstrap(tmp_path, "generic", ["--backlog", "local-markdown"])
    assert "Backlog: Local Markdown (.agent/backlog/items.md)" in capsys.readouterr().out
