from __future__ import annotations

import io
import zipfile
from collections.abc import Callable, Iterator

MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_ENTRY_BYTES = 50 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 200 * 1024 * 1024


class UnsafeArchiveError(ValueError):
    """Raised when an archive exceeds entry-count or size limits (e.g. a zip bomb)."""


def iter_zip_texts(
    zip_bytes: bytes,
    *,
    max_entries: int = MAX_ZIP_ENTRIES,
    max_entry_bytes: int = MAX_ENTRY_BYTES,
    max_total_bytes: int = MAX_TOTAL_UNCOMPRESSED_BYTES,
    include: Callable[[str], bool] | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield ``(name, text)`` for each file in the zip, enforcing size limits.

    Sizes are enforced on the bytes actually read, not on the (forgeable) sizes
    declared in the zip headers. Entries rejected by ``include`` are neither read nor
    counted against the limits.
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zip_file:
        infos = [
            info
            for info in zip_file.infolist()
            if not info.filename.endswith("/") and (include is None or include(info.filename))
        ]
        if len(infos) > max_entries:
            raise UnsafeArchiveError(f"Archive has more than {max_entries} entries")
        total = 0
        for info in infos:
            with zip_file.open(info) as handle:
                data = handle.read(max_entry_bytes + 1)
            if len(data) > max_entry_bytes:
                raise UnsafeArchiveError(
                    f"Archive entry {info.filename!r} exceeds {max_entry_bytes} bytes"
                )
            total += len(data)
            if total > max_total_bytes:
                raise UnsafeArchiveError(
                    f"Archive exceeds {max_total_bytes} bytes uncompressed"
                )
            yield info.filename, data.decode("utf-8", errors="replace")
