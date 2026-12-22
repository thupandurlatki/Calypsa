import tomllib
from pathlib import Path


def test_httpx_is_a_production_runtime_dependency() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    assert any(dependency.lower().startswith("httpx>=") for dependency in dependencies)


def test_discord_voice_extra_is_enabled_for_the_worker() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    assert any(dependency.lower().startswith("discord.py[voice]>=") for dependency in dependencies)
    assert any(dependency.lower().startswith("pynacl>=1.6.2") for dependency in dependencies)


def test_requirements_manifest_matches_api_and_voice_runtime_dependencies() -> None:
    requirements = {
        line.strip().lower()
        for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert any(item.startswith("httpx>=") for item in requirements)
    assert any(item.startswith("discord.py[voice]>=") for item in requirements)
    assert any(item.startswith("pynacl>=1.6.2") for item in requirements)
