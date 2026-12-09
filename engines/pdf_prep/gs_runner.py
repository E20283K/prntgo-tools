"""Cross-platform Ghostscript discovery and safe vector pdfwrite runner."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional


def find_ghostscript() -> Optional[str]:
    """Locates Ghostscript executable on Linux, macOS, and Windows."""
    env_bin = os.environ.get("GS_BINARY", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin

    for name in ("gs", "gswin64c", "gswin32c"):
        found = shutil.which(name)
        if found:
            return found

    # Common Windows install locations if not on PATH
    for base in (Path("C:/Program Files/gs"), Path("C:/Program Files (x86)/gs")):
        if base.is_dir():
            candidates = sorted(
                list(base.glob("gs*/bin/gswin64c.exe")) + list(base.glob("gs*/bin/gswin32c.exe")),
                reverse=True,
            )
            if candidates:
                return str(candidates[0])
    return None


@lru_cache(maxsize=1)
def get_ghostscript_info() -> Dict[str, Any]:
    """Returns `{available, path, version}` for Ghostscript on this host."""
    gs_path = find_ghostscript()
    if not gs_path:
        return {"available": False, "path": None, "version": None}
    version: Optional[str] = None
    try:
        proc = subprocess.run(
            [gs_path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            version = proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else None
    except Exception:
        version = None
    return {"available": True, "path": gs_path, "version": version}


def run_gs_pdfwrite(
    input_pdf: Path | str,
    output_pdf: Path | str,
    convert_to_curves: bool = True,
    color_mode: str = "keep",  # "keep" | "cmyk" | "grayscale"
    preserve_spot_colors: bool = True,
    timeout: int = 120,
) -> Path:
    """
    Runs Ghostscript `pdfwrite` to convert all fonts to 100% vector outlines (`-dNoOutputFonts`)
    and/or convert color spaces to CMYK or Grayscale without rasterizing vector artwork.
    """
    gs_path = find_ghostscript()
    if not gs_path:
        raise RuntimeError(
            "Ghostscript (gs / gswin64c) tizimda topilmadi. "
            "Shriftlarni egri chiziqqa (curves) o'girish uchun Ghostscript o'rnatilishi kerak."
        )

    in_path = Path(input_pdf)
    out_path = Path(output_pdf)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        gs_path,
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-dQUIET",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.5",
        "-dPDFSETTINGS=/prepress",
        "-dAutoRotatePages=/None",
    ]

    if convert_to_curves:
        cmd.append("-dNoOutputFonts")

    cmode = (color_mode or "keep").strip().lower()
    if cmode == "cmyk":
        cmd.extend([
            "-sColorConversionStrategy=CMYK",
            "-dProcessColorModel=/DeviceCMYK",
            "-dConvertCMYKImagesToRGB=false",
        ])
        if not preserve_spot_colors:
            cmd.append("-dPreserveSpotColors=false")
    elif cmode == "grayscale":
        cmd.extend([
            "-sColorConversionStrategy=Gray",
            "-dProcessColorModel=/DeviceGray",
        ])
    else:
        cmd.append("-sColorConversionStrategy=LeaveColorUnchanged")

    cmd.append(f"-sOutputFile={str(out_path)}")
    cmd.append(str(in_path))

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Ghostscript pdfwrite xatosi (kod={proc.returncode}): {err[:400]}")

    return out_path
