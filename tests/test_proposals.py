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
    [line] = [x for x in toml.splitlines() if x.startswith("# prepare = ")]
    probe = f"docker compose -p {project} ps --status running --services | grep -qx"
    assert line == "# prepare = " + '"' + " && ".join(["uv sync --frozen", *(f"{probe} {s}" for s in services)]) + '"'
    # done as the comment says (review of work order 6: uncommenting beside the proposed prepare made a duplicate key,
    # and every command that loads config.toml failed)
    assert "put this line in place of the prepare line above" in toml
    done = toml.replace('prepare = "uv sync --frozen"\n', "").replace(line, line[2:])
    assert tomllib.loads(done)["verify"]["prepare"].endswith(f"{probe} {services[-1]}")
    profile_lines = [x for x in toml.splitlines() if x.startswith("# profile services")]
    assert [s for s in profiled if any(f"{probe} {s}" in x for x in profile_lines)] == profiled
    assert bool(profile_lines) == bool(profiled)


def test_no_prepare_still_gets_a_verify_table_for_the_comments(tmp_path: Path) -> None:
    (tmp_path / COMPOSE_FILES[0]).write_text(PLAIN)
    toml = Proposal(checks={"unit": "make test"}, services=compose_services(tmp_path)).toml()
    assert "[verify]" in toml and tomllib.loads(toml)["verify"] == {}
    assert toml.count("# prepare = ") == 1 and '"docker compose -p ' in toml and "and uncomment:" in toml
    [line] = [x for x in toml.splitlines() if x.startswith("# prepare = ")]
    assert "docker compose" in tomllib.loads(toml.replace(line, line[2:]))["verify"]["prepare"]


def test_init_proposes_them_with_the_checks(tmp_path: Path) -> None:
    from benchbook.checks.proposals import propose

    (tmp_path / "Makefile").write_text("test:\n\tpytest\n")
    (tmp_path / "compose.yaml").write_text(WITH_PROFILE)
    prop = propose(tmp_path)
    assert prop.checks and prop.services is not None and prop.services.services == ["db"]
    assert any(n.startswith("compose.yaml publishes ports for db, storage: ") for n in prop.notes)
    assert "# prepare = " in prop.toml()


def test_without_published_ports_nothing_is_proposed(tmp_path: Path) -> None:
    (tmp_path / "compose.yml").write_text("services:\n  worker:\n    build: .\n    ports: []\n")
    assert compose_services(tmp_path) is None
    assert compose_services(tmp_path / "missing") is None
