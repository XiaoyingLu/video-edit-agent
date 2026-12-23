"""Convert HDR Clips to ordinary (bt709) color, the way Chrome shows them.

Chrome's conversion was measured with a chart of 729 colors in each HDR format. The steps below
reproduce it to within about one level in 255 on average, and five at worst (#205). It is applied
as a lookup table because FFmpeg's own ``tonemap`` can't follow the same curve, and because
``zscale``, which it needs, is missing from some FFmpeg builds.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from .renderer import RenderError

_LUT_SIZE = 65
# Brightness of white paper in HDR video, and of the brightest highlight kept, in nits.
_REFERENCE_WHITE = 203.0
_PEAK = 1000.0
_BT2020_LUMINANCE = np.array([0.2627, 0.6780, 0.0593])
_BT2020_TO_BT709 = np.array(
    [
        [1.660491, -0.587641, -0.072850],
        [-0.124550, 1.132900, -0.008349],
        [-0.018151, -0.100579, 1.118730],
    ]
)


def _hlg_to_light(signal: np.ndarray) -> np.ndarray:
    """Turn HLG levels (iPhone HDR) into light, where 1 is reference white (ITU-R BT.2100)."""
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    scene = np.where(signal <= 0.5, signal**2 / 3, (np.exp((signal - c) / a) + b) / 12)
    luminance = scene @ _BT2020_LUMINANCE
    return scene * luminance[:, None] ** 0.2 * (_PEAK / _REFERENCE_WHITE)


def _pq_to_light(signal: np.ndarray) -> np.ndarray:
    """Turn PQ levels (HDR10) into light, where 1 is reference white (SMPTE ST 2084)."""
    m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 32, 3424 / 4096, 2413 / 128, 2392 / 128
    power = signal ** (1 / m2)
    nits = 10000 * (np.maximum(power - c1, 0) / (c2 - c3 * power)) ** (1 / m1)
    return nits / _REFERENCE_WHITE


_TO_LIGHT = {"arib-std-b67": _hlg_to_light, "smpte2084": _pq_to_light}


def _compress_highlights(light: np.ndarray) -> np.ndarray:
    """Halve everything up to reference white, then ease highlights into the room left above it.

    The upper part is a quadratic Bezier curve from (1, 0.5) through (1.65, 0.825) to (peak, 1).
    """
    peak = _PEAK / _REFERENCE_WHITE
    bend = peak - 2 * 1.65 + 1
    above_white = np.maximum(light - 1, 0)
    position = np.clip((-0.65 + np.sqrt(0.65**2 + bend * above_white)) / bend, 0, 1)
    return np.where(light <= 1, light * 0.5, 0.5 + 0.65 * position - 0.15 * position**2)


def _to_sdr(signal: np.ndarray, transfer: str) -> np.ndarray:
    """Convert rows of bt2020 HDR red, green and blue levels to ordinary ones."""
    light = _TO_LIGHT[transfer](signal)
    # Scaling all three channels by the brightest one keeps the hue.
    brightest = light.max(axis=1, keepdims=True)
    light = light * _compress_highlights(brightest) / np.maximum(brightest, 1e-9)
    light = np.clip(light @ _BT2020_TO_BT709.T, 0, 1)
    # Browsers show bt709 video with the sRGB curve, so encode with it.
    return np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055)


def _write_lut(path: Path, transfer: str) -> None:
    levels = np.linspace(0, 1, _LUT_SIZE)
    blue, green, red = np.meshgrid(levels, levels, levels, indexing="ij")  # Red changes fastest.
    signal = np.stack([red.ravel(), green.ravel(), blue.ravel()], axis=1)
    with path.open("w", encoding="ascii") as stream:
        stream.write(f"LUT_3D_SIZE {_LUT_SIZE}\n")
        np.savetxt(stream, _to_sdr(signal, transfer), fmt="%.5f")


def _escape(path: Path) -> str:
    """Escape a path once as a filter option and again as part of a filter graph."""
    option = re.sub(r"([\\':])", r"\\\1", path.as_posix())
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def _is_hdr(stream: dict[str, Any]) -> bool:
    return stream.get("color_transfer") in _TO_LIGHT


# Without accurate rounding, FFmpeg 7 on ARM darkens bt601 video by several levels.
_BT709_OUTPUT = (
    "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,"
    "format=yuv420p,"
    "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
)


def _ordinary_clip_filter(stream: dict[str, Any]) -> str:
    """Match an ordinary Clip to the converted ones, which FFmpeg would otherwise guess at."""
    if stream.get("color_space", "unknown") == "unknown":
        # Players take unmarked video for bt709, but FFmpeg takes it for bt601.
        return f"setparams=colorspace=bt709,{_BT709_OUTPUT}"
    return _BT709_OUTPUT


@contextmanager
def bt709_filters(video_streams: list[dict[str, Any]]) -> Iterator[list[str] | None]:
    """Yield the FFmpeg filters that turn each Clip's frames into ordinary color.

    Takes the probed video stream of every Clip in the film. Yields None if none of them is HDR,
    so those films are left alone. The filters need their lookup tables, which last as long as
    the context. Frames must already have an even size (#200).
    """
    if not any(_is_hdr(stream) for stream in video_streams):
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="video-agent-color-") as folder:
        filters = []
        for stream in video_streams:
            if not _is_hdr(stream):
                filters.append(_ordinary_clip_filter(stream))
                continue
            transfer = stream["color_transfer"]
            lut = Path(folder) / f"{transfer}.cube"
            if not lut.exists():
                try:
                    _write_lut(lut, transfer)
                except OSError as exc:
                    raise RenderError(f"could not prepare HDR color conversion: {exc}") from exc
            filters.append(
                "scale=in_color_matrix=bt2020:out_range=pc,format=gbrp12le,"
                f"lut3d=file={_escape(lut)}:interp=tetrahedral,"
                # The last filter drops HDR notes to the screen, which no longer apply.
                f"setparams=range=pc:colorspace=gbr,{_BT709_OUTPUT},sidedata=mode=delete"
            )
        yield filters
