"""Runtime checks and a bounded live loopback test for Discord voice support."""
from __future__ import annotations

import asyncio
import logging
import shutil
from importlib.metadata import PackageNotFoundError, version

import discord

log = logging.getLogger(__name__)


def _package_version(distribution: str) -> str:
    try:
        return version(distribution)
    except PackageNotFoundError:
        return "missing"


def voice_runtime_report() -> dict[str, str | bool]:
    """Return non-sensitive package and codec readiness details."""
    return {
        "discord.py": _package_version("discord.py"),
        "PyNaCl": _package_version("PyNaCl"),
        "davey": _package_version("davey"),
        "pynacl_ready": not discord.VoiceClient.warn_nacl,
        "davey_ready": not discord.VoiceClient.warn_dave,
        "opus_loaded": discord.opus.is_loaded(),
        "ffmpeg": shutil.which("ffmpeg") or "",
    }


async def run_voice_loopback_test(channel: discord.VoiceChannel) -> str:
    """Join the supplied voice channel, play a two-second generated tone, then leave."""
    if not isinstance(channel, discord.VoiceChannel):
        raise RuntimeError("Use a standard voice channel; Stage channels are not supported by this test.")
    report = voice_runtime_report()
    if not report["pynacl_ready"] or not report["davey_ready"]:
        raise RuntimeError("Voice cryptography dependencies are not ready; inspect the worker runtime report.")
    ffmpeg = str(report["ffmpeg"])
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed on the worker; audio playback cannot be tested.")
    guild = channel.guild
    bot_member = guild.me
    if bot_member is None:
        raise RuntimeError("Calypsa's server member state is unavailable.")
    permissions = channel.permissions_for(bot_member)
    if not permissions.connect or not permissions.speak:
        raise RuntimeError("Calypsa needs Connect and Speak permissions in that voice channel.")
    existing = guild.voice_client
    if existing is not None and existing.is_connected():
        raise RuntimeError("Calypsa is already connected to a voice channel; disconnect it before testing.")

    voice = await channel.connect(timeout=25.0, reconnect=False)
    try:
        loop = asyncio.get_running_loop()
        playback_done: asyncio.Future[None] = loop.create_future()

        def after_playback(error: Exception | None) -> None:
            def finish() -> None:
                if playback_done.done():
                    return
                if error is None:
                    playback_done.set_result(None)
                else:
                    playback_done.set_exception(
                        RuntimeError(f"FFmpeg/Opus playback failed ({type(error).__name__}).")
                    )
            loop.call_soon_threadsafe(finish)

        source = discord.FFmpegOpusAudio(
            "sine=frequency=440:duration=2",
            executable=ffmpeg,
            before_options="-f lavfi",
            options="-vn",
        )
        voice.play(source, after=after_playback)
        await asyncio.wait_for(playback_done, timeout=12.0)
    finally:
        if voice.is_connected():
            await voice.disconnect(force=True)

    log.info("Discord voice loopback test succeeded in guild %s, channel %s.", guild.id, channel.id)
    return "Voice test passed: DAVE connection established, a two-second Opus tone played, and Calypsa disconnected cleanly."
