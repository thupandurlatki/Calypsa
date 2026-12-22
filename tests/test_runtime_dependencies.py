import tomllib
from pathlib import Path


def test_httpx_is_a_production_runtime_dependency() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    assert any(dependency.lower().startswith("httpx>=") for dependency in dependencies)


def test_requirements_manifest_includes_httpx_runtime_dependency() -> None:
    requirements = {
        line.strip().lower()
        for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert any(item.startswith("httpx>=") for item in requirements)



def test_aiohttp_is_a_production_runtime_dependency() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    assert any(dependency.lower().startswith("aiohttp>=") for dependency in dependencies)


def test_requirements_manifest_includes_aiohttp_runtime_dependency() -> None:
    requirements = {
        line.strip().lower()
        for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert any(item.startswith("aiohttp>=") for item in requirements)
