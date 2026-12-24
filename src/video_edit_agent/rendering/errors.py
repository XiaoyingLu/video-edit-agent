"""Errors shared by the renderers and the modules they use."""

from ..media_runner import MediaError


class RenderError(MediaError):
    """Raised when a reviewed timeline cannot safely be rendered or verified."""
