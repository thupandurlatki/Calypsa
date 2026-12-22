from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[1]


def test_discord_voice_dependencies_use_patched_pynacl_without_voice_extra():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()

    assert "discord.py>=2.7.1,<2.8" in dependencies
    assert "discord.py>=2.7.1,<2.8" in requirements
    expected = {
        "PyNaCl>=1.6.2,<1.7",
        "davey>=0.1.7,<0.2.0",
    }
    assert expected.issubset(set(dependencies))
    assert expected.issubset(set(requirements))
    assert not any("[voice]" in item.lower() for item in dependencies + requirements)
    assert not any(item.lower().startswith("pynacl==1.5.0") for item in dependencies + requirements)



def test_voice_runtime_imports_and_reports_required_capabilities():
    import discord
    from calypsa.voice_support import voice_runtime_report

    report = voice_runtime_report()
    assert report["discord.py"] == "2.7.1"
    assert report["PyNaCl"] == "1.6.2"
    assert str(report["davey"]).startswith("0.1.")
    assert report["pynacl_ready"] is True
    assert report["davey_ready"] is True
    assert hasattr(discord.VoiceClient, "play")
    assert hasattr(discord, "FFmpegOpusAudio")
