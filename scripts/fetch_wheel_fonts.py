"""CI-only helper to fetch OFL-1.1 JetBrainsMono Nerd Fonts into package assets for wheel builds."""

from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

NERD_FONTS_VERSION = "v3.3.0"
NERD_FONTS_URL = (
    f"https://github.com/ryanoasis/nerd-fonts/releases/download/{NERD_FONTS_VERSION}/JetBrainsMono.tar.xz"
)
TARGET_MEMBERS = (
    "JetBrainsMonoNerdFont-Regular.ttf",
    "JetBrainsMonoNLNerdFont-Regular.ttf",
)
TARGET_DIR = Path(__file__).resolve().parent.parent / "src" / "llama_mcp_gui" / "assets" / "fonts"


def extract_fonts_from_tar_xz(archive_bytes: bytes, *, target_dir: Path = TARGET_DIR) -> list[Path]:
    """Extract ``TARGET_MEMBERS`` from a ``JetBrainsMono.tar.xz`` archive into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:xz") as tf:
        by_name = {Path(m.name).name: m for m in tf.getmembers() if m.isfile()}
        for member_name in TARGET_MEMBERS:
            if member_name not in by_name:
                raise FileNotFoundError(f"Missing {member_name} in archive")
            file_obj = tf.extractfile(by_name[member_name])
            if file_obj is None:  # pragma: no cover
                raise FileNotFoundError(f"Could not extract {member_name}")
            data = file_obj.read()
            digest = hashlib.sha256(data).hexdigest()
            out_path = target_dir / member_name
            out_path.write_bytes(data)
            print(f"Extracted {out_path} (sha256={digest})")
            extracted.append(out_path)
    return extracted


def fetch_wheel_fonts(*, url: str = NERD_FONTS_URL, target_dir: Path = TARGET_DIR) -> list[Path]:
    """Download ``JetBrainsMono.tar.xz`` and extract both ligature and NL Nerd Font TTFs."""
    with urllib.request.urlopen(url, timeout=120) as resp:
        archive_bytes = resp.read()
    return extract_fonts_from_tar_xz(archive_bytes, target_dir=target_dir)


if __name__ == "__main__":
    fetch_wheel_fonts()
