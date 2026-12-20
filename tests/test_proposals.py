"""Work order 6, W5: `benchbook init` proposes service checks for [verify] prepare from a compose file, as comments."""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from benchbook.checks.proposals import COMPOSE_FILES, Proposal, compose_services

PLAIN = """services:
  db:
    image: postgres:16
    ports:
      - "5432:5432"   # postgres
  worker:
    build: .
  cache:
    image: redis
    ports:
    - 6379:6379
"""
WITH_PROFILE = """name: shop
services:
  db:
    image: postgres:16
    ports: ["5432:5432"]
  storage:
    image: seaweedfs
    profiles: [storage]
    ports:
      - target: 8333
        published: 8333
volumes:
  data: {}
"""
PROFILE_ONLY = "services:\n  storage:\n    profiles: [storage]\n    ports: ['8333:8333']\n"


@pytest.fixture(autouse=True)
def _no_project_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("COMPOSE_PROJECT_NAME", "STACK_NAME"):
        monkeypatch.delenv(name, raising=False)


def probe(project: str, service: str) -> str:
    return f"docker compose -p {project} ps --status running --services | grep -Fqx -- {service}"


def lines(toml: str) -> list[str]:
    return [x for x in toml.splitlines() if x.startswith("# prepare = ")]


def applied(toml: str, line: str) -> dict[str, object]:
    """config.toml after doing what the comment says: the commented line in place of the proposed prepare."""
    return tomllib.loads("\n".join(x for x in toml.splitlines() if not x.startswith("prepare = ")).replace(
        line, line[2:]))


@pytest.mark.parametrize(("text", "file", "project", "services", "profiled"), [
    (PLAIN, "docker-compose.yml", "myrepo", ["db", "cache"], []),
    (WITH_PROFILE, "compose.yaml", "shop", ["db"], ["storage"]),
], ids=["no-profile", "profile"])
def test_services_with_ports_become_commented_probes(tmp_path: Path, text: str, file: str, project: str,
                                                     services: list[str], profiled: list[str]) -> None:
    root = tmp_path / "My.Repo"
    root.mkdir()
    (root / file).write_text(text)
    c = compose_services(root)
    assert c is not None and (c.file, c.project, c.services, c.profiled) == (file, project, services, profiled)
    prop = Proposal(checks={"unit": "uv run pytest -q --junitxml={junit}"}, guard_paths=["tests/**"],
                    prepare="uv sync --frozen", services=c)
    toml = prop.toml()
    assert tomllib.loads(toml)["verify"] == {"prepare": "uv sync --frozen"}  # nothing turned on
    assert "put one line in place of the prepare line above" in toml
    first, *more = lines(toml)
    # review of work order 6: uncommenting beside the proposed prepare made a duplicate key, and every command that
    # loads config.toml failed; done as the comment says, it parses
    assert applied(toml, first)["verify"] == {  # type: ignore[comparison-overlap]
        "prepare": " && ".join(["uv sync --frozen", *(probe(project, s) for s in services)])}
    if profiled:
        [with_profiles] = more
        assert applied(toml, with_profiles)["verify"]["prepare"].endswith(probe(project, profiled[-1]))  # type: ignore[index]
    else:
        assert more == []


def test_a_compose_file_with_only_profile_services_gets_a_line_to_use(tmp_path: Path) -> None:
    """External review of PR #78 (P3): a compose file whose services all have a profile got only a fragment."""
    (tmp_path / "compose.yml").write_text(PROFILE_ONLY)
    toml = Proposal(checks={"unit": "make test"}, services=compose_services(tmp_path)).toml()
    [line] = lines(toml)
    assert tomllib.loads(toml.replace(line, line[2:]))["verify"]["prepare"].endswith("grep -Fqx -- storage")


@pytest.mark.parametrize(("name", "dotenv", "shell", "project"), [
    (None, "", {}, "checkout"),  # the folder's name, which a re-run's worktree does not have
    ("shop", "", {}, "shop"),
    ("${STACK_NAME:-compose-fallback}", "", {}, "compose-fallback"),
    ("${STACK_NAME:-compose-fallback}", "STACK_NAME=blue\n", {}, "blue"),
    # external review of PR #78 (P2): compose read COMPOSE_PROJECT_NAME from .env first, and refused the
    # uninterpolated name the probe was given
    ("${STACK_NAME:-compose-fallback}", "COMPOSE_PROJECT_NAME=my-stack\n", {}, "my-stack"),
    ("shop", "COMPOSE_PROJECT_NAME=from-dotenv\n", {"COMPOSE_PROJECT_NAME": "From-Shell"}, "from-shell"),
    ("${STACK_NAME}", "", {}, None),  # no value: the line says to fill it in
], ids=["folder", "name", "default", "dotenv-var", "dotenv-project", "shell-first", "unknown"])
def test_the_probe_names_the_project_compose_would(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str | None,
                                                   dotenv: str, shell: dict[str, str], project: str | None) -> None:
    root = tmp_path / "Checkout"
    root.mkdir()
    for k, v in shell.items():
        monkeypatch.setenv(k, v)
    (root / ".env").write_text(dotenv)
    services = "services:\n  db.prod:\n    ports: [5432]\n"
    (root / "compose.yaml").write_text((f"name: {name}\n" if name else "") + services)
    c = compose_services(root)
    assert c is not None and c.project == project
    toml = Proposal(checks={"unit": "make test"}, services=c).toml()
    [line] = lines(toml)
    # a dot in the service's name is no pattern: db.prod, not dbXprod (grep -F)
    assert line.endswith("grep -Fqx -- db.prod\"") and (f"-p {project} " if project else "-p <project> ") in line
    assert ("Replace <project>" in toml) == (project is None)


def test_no_prepare_still_gets_a_verify_table_for_the_comments(tmp_path: Path) -> None:
    (tmp_path / COMPOSE_FILES[0]).write_text(PLAIN)
    toml = Proposal(checks={"unit": "make test"}, services=compose_services(tmp_path)).toml()
    assert "[verify]" in toml and tomllib.loads(toml)["verify"] == {}
    assert "uncomment one line:" in toml
    [line] = lines(toml)
    assert "docker compose" in tomllib.loads(toml.replace(line, line[2:]))["verify"]["prepare"]


def test_without_published_ports_nothing_is_proposed(tmp_path: Path) -> None:
    (tmp_path / "compose.yml").write_text("services:\n  worker:\n    build: .\n    ports: []\n")
    assert compose_services(tmp_path) is None
    assert compose_services(tmp_path / "missing") is None


@pytest.mark.parametrize(("prepare", "probes"), [
    ("uv sync && docker compose ps --status running --services | grep -qx db", True),
    ("uv sync && pg_isready -q -h 127.0.0.1", True),
    ("curl -sf http://127.0.0.1:8333/ >/dev/null", True),
    ("timeout 5 bash -c '</dev/tcp/127.0.0.1/5432'", True),
    ("uv sync && redis-cli ping", True),
    # external review of PR #78 (P3): a word in an echo counted as a probe
    ('uv sync && echo "docker compose is handled elsewhere"', False),
    ("curl -o x.tgz https://example.com/x.tgz", False),
    ("uv sync --frozen", False),
])
def test_what_counts_as_a_service_probe(prepare: str, probes: bool) -> None:
    from benchbook.cli.doctor import probes_a_service

    assert probes_a_service(prepare) == probes
