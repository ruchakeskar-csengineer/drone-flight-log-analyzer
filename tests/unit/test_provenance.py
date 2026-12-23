"""The report must name the exact file it was made from."""

import hashlib
from datetime import datetime, timezone

from flight_log_analyzer.provenance import hash_file


def test_known_sha256(tmp_path):
    path = tmp_path / "flight.bin"
    path.write_bytes(b"abc")
    # The published SHA-256 test value for "abc" (FIPS 180, the standard that defines it).
    digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    before = datetime.now(timezone.utc)
    source = hash_file(path)
    assert (source.algorithm, source.digest) == ("SHA-256", digest)
    assert (source.file_name, source.size_bytes) == ("flight.bin", 3)
    assert before <= source.hashed_at <= datetime.now(timezone.utc)
    assert "Made from flight.bin (3 bytes)" in source.line and "UTC" in source.line


def test_large_file_and_one_changed_byte(tmp_path, px4_ulg):
    data = bytearray(px4_ulg.read_bytes())
    assert hash_file(px4_ulg).digest == hashlib.sha256(data).hexdigest()
    data[-1] ^= 1
    changed = tmp_path / px4_ulg.name
    changed.write_bytes(data)
    assert hash_file(changed).digest != hash_file(px4_ulg).digest
