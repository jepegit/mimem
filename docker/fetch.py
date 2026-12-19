"""Download a file at image build time and refuse it unless its SHA-256 matches.

Used by the Dockerfile for the Piper voice and for Node. Standard library only, so the image
needs neither curl nor xz-utils, and the build reaches no Debian mirror at all.

    python fetch.py URL SHA256 DEST_DIR     # downloads, checks, unpacks .tar.gz / .tar.xz
"""

from __future__ import annotations

import hashlib
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path


def main(url: str, sha256: str, dest: str) -> None:
    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / url.rsplit("/", 1)[-1]
        with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        actual = hashlib.sha256(archive.read_bytes()).hexdigest()
        if actual != sha256:
            sys.exit(f"checksum mismatch for {url}: expected {sha256}, got {actual}")
        with tarfile.open(archive) as tar:
            tar.extractall(target, filter="data")
    print(f"fetched {url} -> {target} (sha256 ok)")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
