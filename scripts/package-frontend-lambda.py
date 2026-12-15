"""Build only the lightweight frontend-serving Lambda ZIP."""
from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "backend" / "commerce"
OUTPUT = ROOT / "dist" / "packages" / "novamind-commerce-dev-frontend.zip"


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    files = [SOURCE / "__init__.py", SOURCE / "frontend.py"]
    if not all(path.is_file() for path in files):
        raise SystemExit("Frontend Lambda source files are missing")
    with zipfile.ZipFile(OUTPUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            archive.write(path, path.relative_to(ROOT / "backend").as_posix())
    digest = hashlib.sha256(OUTPUT.read_bytes()).hexdigest()
    print(f"{OUTPUT}\nsha256={digest} bytes={OUTPUT.stat().st_size}")


if __name__ == "__main__":
    main()
