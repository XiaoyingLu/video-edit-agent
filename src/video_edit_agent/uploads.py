"""Save the videos of an upload where they belong while they arrive.

FastAPI would first save all of them in the system's temporary folder. That takes the space twice,
and nothing could be refused before everything had arrived.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.concurrency import run_in_threadpool

FIELD = "files"


class UploadError(ValueError):
    """The request isn't an upload of files."""


@dataclass
class ArrivedFile:
    path: Path
    name: str
    size: int = 0


class _Receiver:
    """Writes each file of a multipart request to its own numbered file."""

    def __init__(self, boundary: bytes, folder: Path, check: Callable[[ArrivedFile], None]) -> None:
        self.files: list[ArrivedFile] = []
        self._folder = folder
        self._check = check
        self._output: BinaryIO | None = None
        self._header = b""
        self._value = b""
        self._disposition = b""
        self._has_ended = False
        self._parser = MultipartParser(
            boundary,
            {
                "on_part_begin": self._begin,
                "on_header_field": self._add_header,
                "on_header_value": self._add_value,
                "on_header_end": self._end_header,
                "on_headers_finished": self._open,
                "on_part_data": self._write,
                "on_part_end": self.close,
                "on_end": self._end,
            },
        )

    def receive(self, data: bytes) -> None:
        self._parser.write(data)

    def finish(self) -> None:
        self._parser.finalize()
        if not self._has_ended:
            raise UploadError("The upload ended too early")

    def close(self) -> None:
        output, self._output = self._output, None
        if output:
            output.close()  # This can write too, so it can find the disk full.

    def _begin(self) -> None:
        self._disposition = b""

    def _add_header(self, data: bytes, start: int, end: int) -> None:
        self._header += data[start:end]

    def _add_value(self, data: bytes, start: int, end: int) -> None:
        self._value += data[start:end]

    def _end_header(self) -> None:
        if self._header.lower() == b"content-disposition":
            self._disposition = self._value
        self._header = self._value = b""

    def _open(self) -> None:
        _, options = parse_options_header(self._disposition)
        if options.get(b"name") != FIELD.encode() or b"filename" not in options:
            return  # Something else than a file. Nothing is kept of it.
        sent_name = options[b"filename"].decode("utf-8", errors="replace")
        name = Path(sent_name.replace("\\", "/")).name  # Never a folder.
        file = ArrivedFile(self._folder / f"{len(self.files):04d}.upload", name)
        self._check(file)
        self.files.append(file)
        self._output = file.path.open("xb")

    def _write(self, data: bytes, start: int, end: int) -> None:
        if self._output:
            self.files[-1].size += end - start
            self._check(self.files[-1])
            self._output.write(data[start:end])

    def _end(self) -> None:
        self._has_ended = True


async def receive_files(
    content_type: str,
    stream: AsyncIterator[bytes],
    folder: Path,
    check: Callable[[ArrivedFile], None],
) -> list[ArrivedFile]:
    """Save the files of a request in a folder, and return them.

    ``check`` is called when a file begins and each time it grows, and refuses it by raising.
    """
    kind, options = parse_options_header(content_type)
    if kind != b"multipart/form-data" or not options.get(b"boundary"):
        raise UploadError("Choose at least one video file")
    receiver = _Receiver(options[b"boundary"], folder, check)
    try:
        async for data in stream:
            if data:
                await run_in_threadpool(receiver.receive, data)
        await run_in_threadpool(receiver.finish)
    except FormParserError as exc:
        raise UploadError("The upload could not be read") from exc
    finally:
        receiver.close()
    return receiver.files
