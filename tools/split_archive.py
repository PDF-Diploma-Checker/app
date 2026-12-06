"""Cut an archive above GitHub's 2 GiB per release file into <archive>.001, .002, ... (as the release files of the
window version, see prepare_release_assets.py) and write <archive>.sha256 with the checksum of the whole archive.
A smaller archive is left as it is. Used by .github/workflows/build_cli.yml for the terminal version.

Usage: python tools/split_archive.py DiplomaChecker-linux-cli-gpu.tar.gz
"""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_release_assets import PART_SIZE, split_file  # noqa: E402


def main(argv=None):
    archive = Path((argv or sys.argv[1:])[0])
    if archive.stat().st_size <= PART_SIZE:
        print(f"{archive.name}: one file")
        return 0
    digest = hashlib.sha256()
    with open(archive, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            digest.update(chunk)
    Path(f"{archive}.sha256").write_text(f"{digest.hexdigest()}  {archive.name}\n", encoding="utf-8")
    parts = split_file(archive)
    print(f"{archive.name}: {len(parts)} parts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
