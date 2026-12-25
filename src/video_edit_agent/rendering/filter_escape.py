"""Escaping of values placed in FFmpeg filter graphs."""

from __future__ import annotations

import re


def escape_filter_value(value: str) -> str:
    """Escape a value once as a filter option and again as part of a filter graph.

    Use the result without quotes around it: FFmpeg has no escapes inside single quotes, so an
    apostrophe there ends the quoted text (#206).
    """
    option = re.sub(r"([\\':])", r"\\\1", value)
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)
