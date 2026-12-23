"""Where a report came from: the source file, its SHA-256 hash and when it was hashed.

SHA-256 turns a file into a 64-character fingerprint. If even one byte of the
file changes, the fingerprint changes, so anyone with the log can check that a
report was made from exactly that file. It does not prove who made the log, or
that nobody edited it before it reached this tool.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

HASH_ALGORITHM = "SHA-256"


@dataclass(frozen=True)
class Provenance:
    """The source file and its fingerprint. ``hashed_at`` is in UTC."""

    file_name: str
    size_bytes: int
    digest: str
    hashed_at: datetime
    algorithm: str = HASH_ALGORITHM

    @property
    def line(self) -> str:
        """One sentence naming the source file, for the report."""
        return (
            f"Made from {self.file_name} ({self.size_bytes:,} bytes) by flight-log-analyzer {__version__}. "
            f"{self.algorithm} calculated on {self.hashed_at:%Y-%m-%d at %H:%M:%S} UTC."
        )


def hash_file(path: Path | str) -> Provenance:
    """Hash the file as it is on disk now. It is read in pieces, so a large log does not fill memory."""
    path = Path(path)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        size = f.tell()
    return Provenance(path.name, size, digest, datetime.now(timezone.utc))
