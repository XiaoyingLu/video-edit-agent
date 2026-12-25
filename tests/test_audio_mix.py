from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from video_edit_agent.artifact_tracking import register_artifact
from video_edit_agent.rendering.audio_mix import (
    AudioMixError,
    append_music_input,
    append_music_mix,
    resolve_selected_music,
)
from video_edit_agent.rendering.shot_renderer import _build_shot_render_command


def test_append_music_input_loops_track_and_returns_next_input_index(tmp_path: Path) -> None:
    music = tmp_path / "music.wav"
    music.write_bytes(b"audio")
    command = ["ffmpeg", "-i", "video.mp4"]

    index = append_music_input(command, music)

    assert index == 1
    assert command[-4:] == ["-stream_loop", "-1", "-i", str(music)]


def test_blend_graph_includes_fades_and_sidechain_ducking() -> None:
    filters: list[str] = []

    output = append_music_mix(
        filters,
        base_label="baseaudio",
        music_input_index=2,
        duration_seconds=12,
        mode="blend",
        volume=0.18,
        fade_in_seconds=0.8,
        fade_out_seconds=1.2,
        ducking=True,
    )

    graph = ";".join(filters)
    assert output == "audiomix"
    assert "atrim=duration=12.000000" in graph
    assert "volume=0.1800" in graph
    assert "afade=t=in:st=0:d=0.800000" in graph
    assert "afade=t=out:st=10.800000:d=1.200000" in graph
    assert "sidechaincompress=threshold=0.025:ratio=8" in graph
    assert "[mixbase][duckedmusic]amix=inputs=2" in graph
    assert graph.count("[baseaudio]") == 1
    assert "alimiter=limit=0.95[audiomix]" in graph


def test_loudness_normalization_is_appended_after_blend() -> None:
    filters: list[str] = []

    output = append_music_mix(
        filters,
        base_label="baseaudio",
        music_input_index=1,
        duration_seconds=5,
        mode="blend",
        loudness_normalization=True,
        target_lufs=-14,
        true_peak_db=-1.0,
        loudness_range=9,
    )

    assert output == "normalized_audio"
    assert filters[-1] == (
        "[audiomix]loudnorm=I=-14.0:TP=-1.0:LRA=9.0:linear=false[normalized_audio]"
    )


def test_music_only_graph_does_not_mix_original_audio() -> None:
    filters: list[str] = []

    output = append_music_mix(
        filters,
        base_label="baseaudio",
        music_input_index=1,
        duration_seconds=5,
        mode="music_only",
        loudness_normalization=True,
    )

    assert output == "audiomix"
    assert filters[-1] == "[musicbed]loudnorm=I=-16.0:TP=-1.5:LRA=11.0:linear=false[audiomix]"
    assert not any("amix=" in item for item in filters)


def test_loudness_targets_are_validated() -> None:
    with pytest.raises(AudioMixError, match="target_lufs"):
        append_music_mix(
            [], base_label="baseaudio", music_input_index=1, duration_seconds=5, target_lufs=-30
        )


def test_original_mode_preserves_original_audio() -> None:
    filters: list[str] = []

    output = append_music_mix(
        filters,
        base_label="baseaudio",
        music_input_index=1,
        duration_seconds=5,
        mode="original",
    )

    assert output == "baseaudio"
    assert filters == []


def test_music_only_requires_a_selected_track() -> None:
    with pytest.raises(AudioMixError, match="requires a selected soundtrack"):
        append_music_mix(
            [],
            base_label="baseaudio",
            music_input_index=None,
            duration_seconds=5,
            mode="music_only",
        )


def test_resolve_selected_music_accepts_only_project_local_audio(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    music = root / "music.wav"
    music.write_bytes(b"audio")

    assert resolve_selected_music(root, music_path=Path("music.wav")) == music.resolve()

    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"audio")
    with pytest.raises(AudioMixError, match="inside the project"):
        resolve_selected_music(root, music_path=outside)


def test_resolve_selected_music_reads_tracked_generated_selection(tmp_path: Path) -> None:
    root = tmp_path / "project"
    artifact_dir = root / ".video-agent"
    artifact_dir.mkdir(parents=True)
    music = artifact_dir / "generated.wav"
    music.write_bytes(b"audio")
    selection_file = artifact_dir / "soundtrack-selection.json"
    selection_file.write_text(
        json.dumps(
            {
                "project_path": str(root.resolve()),
                "candidate": {"asset_path": ".video-agent/generated.wav"},
            }
        ),
        encoding="utf-8",
    )
    register_artifact(root, selection_file)

    assert resolve_selected_music(root) == music.resolve()


def test_resolve_selected_catalog_track_requires_local_download(tmp_path: Path) -> None:
    root = tmp_path / "project"
    artifact_dir = root / ".video-agent"
    artifact_dir.mkdir(parents=True)
    selection_file = artifact_dir / "soundtrack-selection.json"
    selection_file.write_text(
        json.dumps(
            {
                "project_path": str(root.resolve()),
                "candidate": {"asset_path": None},
            }
        ),
        encoding="utf-8",
    )
    register_artifact(root, selection_file)

    with pytest.raises(AudioMixError, match="not downloaded"):
        resolve_selected_music(root)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required")
def test_music_mix_filter_graph_renders_a_duration_bounded_audio_file(tmp_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    source = tmp_path / "source.wav"
    music = tmp_path / "music.wav"
    output = tmp_path / "mixed.wav"
    for destination, frequency, duration in (
        (source, 440, 2),
        (music, 660, 0.7),
    ):
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={frequency}:sample_rate=48000:duration={duration}",
                str(destination),
            ],
            check=True,
            capture_output=True,
        )

    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]
    music_index = append_music_input(command, music)
    filters = ["[0:a]atrim=duration=2,asetpts=PTS-STARTPTS[baseaudio]"]
    output_label = append_music_mix(
        filters,
        base_label="baseaudio",
        music_input_index=music_index,
        duration_seconds=2,
        mode="blend",
        volume=0.2,
        fade_in_seconds=0.1,
        fade_out_seconds=0.2,
        loudness_normalization=True,
    )
    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            f"[{output_label}]",
            "-t",
            "2",
            str(output),
        ]
    )
    subprocess.run(command, check=True, capture_output=True)

    assert output.is_file()
    probe = subprocess.run(
        [
            shutil.which("ffprobe") or "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert float(probe.stdout.strip()) == pytest.approx(2, abs=0.1)


def _render_ducked_film(folder: Path, tones: list[int | None]) -> np.ndarray:
    """Join one 2-second video per tone (None is silent) under dipping 1500 Hz music.

    Returns the film's sound as mono samples at 48 kHz.
    """

    def run(*arguments: str) -> bytes:
        # A healthy render takes about a second; the limit catches one that froze.
        command = ["ffmpeg", "-nostdin", "-v", "error", "-y", *arguments]
        return subprocess.run(command, check=True, capture_output=True, timeout=30).stdout

    clips = []
    for tone in tones:
        video = folder / f"{tone}.mp4"
        if not video.exists():
            sound = ["-f", "lavfi", "-i", f"sine=frequency={tone}:duration=2"] if tone else []
            picture = ["-f", "lavfi", "-i", "color=gray:s=160x90:r=30:d=2"]
            run(*picture, *sound, "-c:v", "libx264", "-preset", "ultrafast", str(video))
        clips.append((video, 0.0, 2.0, tone is not None, "cut", 0.0))
    music = folder / "music.wav"
    run("-f", "lavfi", "-i", "sine=frequency=1500:duration=5", str(music))
    film = folder / "film.mp4"
    command = _build_shot_render_command(
        "ffmpeg", clips, film, 160, 90, music_path=music, music_ducking=True
    )
    run(*command[command.index("-y") + 1 :])
    samples = run("-i", str(film), "-ac", "1", "-ar", "48000", "-f", "f32le", "-")
    return np.frombuffer(samples, dtype="<f4")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required")
@pytest.mark.parametrize(
    "tones",
    [[None], [None, 440], [440] * 10],
    ids=["silent", "silent-first", "many-clips"],
)
def test_ducked_film_renders_to_the_end(tmp_path: Path, tones: list[int | None]) -> None:
    sound = _render_ducked_film(tmp_path, tones)

    assert len(sound) / 48000 == pytest.approx(2 * len(tones), abs=0.1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required")
def test_ducking_keeps_every_clips_sound_and_dips_the_music_under_it(tmp_path: Path) -> None:
    sound = _render_ducked_film(tmp_path, [440, 880, None])

    def level(frequency: int, clip: int) -> float:
        # Half a second in the middle of a clip, once the music has dipped or come back.
        middle = sound[int((2 * clip + 0.9) * 48000) :][:24000]
        return float(np.abs(np.fft.rfft(middle))[frequency // 2])

    assert level(440, 0) > 100 * level(440, 1)
    assert level(880, 1) > 100 * level(880, 0)
    assert level(1500, 1) < 0.7 * level(1500, 2)
