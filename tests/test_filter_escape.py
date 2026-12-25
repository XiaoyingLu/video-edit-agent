"""Text and paths must reach FFmpeg exactly as written, whatever characters they contain."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from video_edit_agent.rendering.filter_escape import escape_filter_value
from video_edit_agent.rendering.overlay_filters import _append_title_overlay_filters
from video_edit_agent.rendering.title_overlays import TitleOverlay


def _has_filter(name: str) -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    listing = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, check=False
    )
    return f" {name} " in listing.stdout


def _frame(graph: str, output: str) -> bytes:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=640x360:d=1"]
    command += ["-filter_complex", graph, "-map", f"[{output}]"]
    command += ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    result = subprocess.run(command, capture_output=True, check=False, timeout=30)
    assert result.returncode == 0, result.stderr.decode()
    return result.stdout


@pytest.mark.skipif(not _has_filter("drawtext"), reason="FFmpeg with drawtext is required")
@pytest.mark.parametrize("kind", ["title", "lower_third"])
@pytest.mark.parametrize(
    "text",
    ["He hasn't", "'Quoted'", "Yes, 100%: ok", "[a]; b", "back\\slash", "it\\'s, a=b"],
)
def test_title_text_is_drawn_exactly_as_written(tmp_path: Path, text: str, kind: str) -> None:
    second_line = {"secondary_text": text} if kind == "lower_third" else {}
    overlay = TitleOverlay(
        overlay_id="title",
        overlay_kind=kind,
        text=text,
        start_seconds=0,
        end_seconds=1,
        animation="none",
        decision="approved",
        **second_line,
    )
    filters: list[str] = []
    output = _append_title_overlay_filters(filters, [overlay], 640, 360, "0:v")
    graph = ";".join(filters)

    # The same words read from a file need no escaping, so they show the right picture.
    words = tmp_path / "words.txt"
    words.write_text(text, encoding="utf-8")
    option = f"drawtext=text={escape_filter_value(text)}:"
    assert graph.count(option) == 1 + len(second_line)
    expected = graph.replace(option, f"drawtext=textfile={words}:")

    assert _frame(graph, output) == _frame(expected, output)


@pytest.mark.skipif(not _has_filter("subtitles"), reason="FFmpeg with subtitles is required")
def test_subtitles_load_from_a_folder_with_an_apostrophe(tmp_path: Path) -> None:
    folder = tmp_path / "Mum's trip, [2026]: day 1"
    folder.mkdir()
    subtitles = folder / "subtitles.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

    drawn = _frame(f"[0:v]subtitles=filename={escape_filter_value(str(subtitles))}[out]", "out")

    assert drawn != _frame("[0:v]null[out]", "out")
