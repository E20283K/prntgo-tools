"""Claude Code + VectorCraft MCP + Skills & Assets Service for PrintHub."""

from __future__ import annotations

import codecs
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import fitz  # PyMuPDF

from app.config import (
    BASE_DIR,
    CLAUDE_ASSETS_DIR,
    CLAUDE_AUTH_ENV_PATH,
    CLAUDE_HOME_DIR,
    CLAUDE_MD_PATH,
    CLAUDE_MCP_CONFIG_PATH,
    CLAUDE_OUTPUTS_DIR,
    CLAUDE_SKILLS_DIR,
    CLAUDE_UPLOADS_DIR,
    CLAUDE_WORKSPACE_DIR,
    FONTS_DIR,
    TOOLS_BIN_DIR,
    TOOLS_DIR,
    TOOLS_NODE_BIN_DIR,
    TOOLS_NPM_BIN_DIR,
    VECTORCRAFT_WEB_DIR,
)
from app.jobs import (
    bundle_job_outputs_zip,
    create_job,
    get_job_dir,
    get_job_output_file,
    load_job_meta,
    save_job_meta,
)
from app.telegram_bridge import enqueue_error_notice, enqueue_job_delivery, is_valid_recipient

logger = logging.getLogger("printhub.claude_design")

PT_PER_MM = 72.0 / 25.4
OSC8_URL_RE = re.compile(
    r"\x1B\]8;[^;\x07\x1B\x9C]*;(https?://[^\x00-\x1F\x7F\x9C\s\"'<>`]+)(?:\x07|\x1B\\|\x9C)"
)
ANSI_ESCAPE_RE = re.compile(
    r"\x1B\][^\x07\x1B\x9C]*(?:\x07|\x1B\\|\x9C)"       # 7-bit OSC sequences (OSC 8 hyperlinks, titles)
    r"|\x9D[^\x07\x1B\x9C]*(?:\x07|\x1B\\|\x9C)"        # 8-bit C1 OSC sequences
    r"|\x1B[PX^_][^\x1B\x07\x9C]*(?:\x1B\\|\x07|\x9C)"  # DCS / SOS / PM / APC sequences
    r"|\x1B\[[0-?]*[ -/]*[@-~]"                         # 7-bit CSI sequences
    r"|\x9B[0-?]*[ -/]*[@-~]"                           # 8-bit CSI sequences
    r"|\x1B[ #%()*+\-./][0-~]"                          # 3-byte ESC sequences (charset, etc.)
    r"|\x1B[@-OQ-WY-Z\\=<>78c]"                         # 2-byte ESC sequences (not [, ], P, X, ^, _)
)
INCOMPLETE_TRAILING_ESC_RE = re.compile(
    r"\x1B(?:\][^\x07\x1B\x9C]*|[PX^_][^\x1B\x07\x9C]*|\[[0-?]*[ -/]*|[ #%()*+\-./])?$"
)
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
URL_RE = re.compile(r"https://[^\s\x00-\x1f\x7f\"'<>`]+")
_CLAUDE_AUTH_ROOT_DOMAINS = ("claude.ai", "claude.com", "anthropic.com")
_CLAUDE_NON_AUTH_HOST_PREFIXES = ("docs.", "support.", "status.", "blog.", "www.")
_URL_CONT_LINE_RE = re.compile(r"^[A-Za-z0-9\-._~%!$&'()*+,;=:@/?]+$")
_PLAIN_WORD_RE = re.compile(r"^[A-Za-z]+[.:!?]*$")
PRINT_FONTS_PACK_DIR = FONTS_DIR / "print_pack"
CLAUDE_FONTS_CATALOG_PATH = CLAUDE_WORKSPACE_DIR / "fonts_catalog.json"
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".woff2"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VECTOR_EXTENSIONS = {".vectorcraft", ".svg", ".ai", ".eps"}
BUILTIN_SKILL_SLUGS = {
    "vectorcraft-master",
    "label-packaging-design",
    "vector-asset-sourcing",
    "pdf-vector-rebuilder",
}
_PDF_VECTORIZE_HINT_RE = re.compile(
    r"(vektor|vector|rastr|raster|rebuild|asl\s+o['’`]?lcham|krivoy|qayta\s+yig|tozala|k100|cmyk|100%)",
    re.IGNORECASE,
)
_REDESIGN_NEW_SIZE_HINT_RE = re.compile(
    r"(qayta\s+dizayn|redesign|yangi\s+dizayn|o['’`]?lchamini\s+o['’`]?zgartir|boshqa\s+o['’`]?lcham)",
    re.IGNORECASE,
)

DEFAULT_MCP_CONFIG: Dict[str, Any] = {
    "mcpServers": {
        "vectorcraft": {
            "command": "vectorcraft-cli",
            "args": ["mcp", "--headless"],
        }
    }
}

DEFAULT_CLAUDE_MD = """# PrintGoo AI Design Studio (Claude Code + VectorCraft MCP)

Siz **PrintGoo (PrintHub)** poligrafiya va etiketka platformasining bosh dizayner-agentisiz.
Sizning asosiy vazifangiz — foydalanuvchi so'roviga asosan `.claude/skills/` ichidagi maxsus skillar, `assets/` papkasidagi doimiy fayllar, `fonts_catalog.json` dagi poligrafiya shriftlari hamda **VectorCraft MCP (`mcp__vectorcraft__*`)** vositalaridan foydalanib bosmaga tayyor CMYK vektorli dizaynlar yaratishdir.

## Ishchi muhit tuzilishi
- `.claude/skills/` — Maxsus dizayn skillari (`SKILL.md` va yordamchi skriptlar/shablonlar). Vazifani bajarishdan oldin tegishli skill qoidalarini o'qing.
- `fonts_catalog.json` — Serverda o'rnatilgan barcha poligrafiya shriftlari (Lotin, Rus va O'zbek Kirill `Ў Қ Ғ Ҳ` qamrovi bilan) va tavsiya etilgan shrift juftliklari.
- `assets/` — Serverda doimiy saqlanadigan fayllar (logotiplar, shablonlar, `.vectorcraft`, `.svg`, `.pdf`, yuklangan maxsus `.ttf/.otf` shriftlar).
- `uploads/` — Foydalanuvchi terminalga biriktirgan fayllar va skrinshotlar (`@uploads/...`).
- `outputs/` — Interaktiv terminalda yaratilgan tayyor dizaynlar saqlanadigan papka (`outputs/<nomi>.vectorcraft` va `outputs/<nomi>.pdf`).
- `.mcp.json` — `vectorcraft` MCP serveri (`vectorcraft-cli mcp --headless`).

## Majburiy Natija va Vizual QA Qoidasi
Har bir dizayn buyurtmasi yakunida natijani `outputs/` (yoki belgilangan job chiqish papkasi) ga saqlashingiz SHART:
1. **Noldan yoki fotodan yaratilgan dizaynlar (VectorCraft MCP):**
   - Hujjatni DOIM **CMYK** (`colorMode: "cmyk"`, `rasterEffectsPpi: 300`) rejimida yarating, qora matn/belgilar uchun sof **K100** (`{"c": 0, "m": 0, "y": 0, "k": 100}`) ishlating.
   - Murakkab ikonka, care-belgi, EAC/CE/recycling marklari va ornamentlarni qo'lda chizmasdan `vector-asset-sourcing` skilli orqali haqiqiy SVG olib `file.place` + `set_paint` (CMYK) qiling.
   - Ikkala formatda saqlang: **`.vectorcraft`** (tahrirlanadigan live text) va **`.pdf`** (bosma vektor).
   - **MAJBURIY VIZUAL QAYTA TEKSHIRUV:** Birinchi eksportdan so'ng `.claude/skills/vectorcraft-master/scripts/render_audit.py` skriptini yurgizing, hosil bo'lgan `page_001_clean.png` va `page_001_qa_grid.png` rasmlarini **`Read` tool bilan ko'zdan kechiring**; matn to'qnashuvi, safe-margin buzilishi, kesilib qolish, kirill glif xatosi yoki kompozitsiya kamchiligi bo'lsa — tuzatib qayta eksport qiling!
2. **Aralash (vektor+rastr) yoki ko'p sahifali PDF fayllarni 100% vektorga o'tkazish (`pdf-vector-rebuilder` skilli):**
   - `inspect_pdf.py` -> in-place PyMuPDF CMYK K100 vektor almashtirish (`svg_k100.py`, `ean13_k100.py`, `trace_raster.py --mode auto`) -> `verify_pdf.py` + `Read` vizual solishtirish ketma-ketligini bajaring.

## O'lcham va Birliklar
- VectorCraft koordinatalari **points (pt)** da ishlaydi (`1 mm = 2.83464567 pt`, `72 pt = 25.4 mm`).
- `file.new` da `"width": "60 mm", "height": "40 mm", "units": "Millimeters", "colorMode": "cmyk"` yoki aniq `mm * 72 / 25.4` pt qiymatini ishlating.

## Skillar va Fayllarni Boshqarish Huquqi
- Siz `.claude/skills/<skill-nomi>/SKILL.md` ichidagi barcha skillarni o'qish, tahrirlash (`Edit`/`Write`) va foydalanuvchi so'raganda yangi skilllar yaratish hamda `assets/` papkasiga qayta ishlatiladigan shablon/fayllarni saqlash bo'yicha to'liq huquqqa egasiz.
"""

WORKSPACE_SEED_VERSION = "4"

DEFAULT_CLAUDE_SETTINGS: Dict[str, Any] = {
    "permissions": {
        "allow": [
            "Read",
            "Write",
            "Edit",
            "MultiEdit",
            "Glob",
            "Grep",
            "LS",
            "Bash",
            "Skill",
            "mcp__vectorcraft__*",
        ],
        "defaultMode": "acceptEdits",
    },
    "enableAllProjectMcpServers": True,
}

DEFAULT_SKILL_VECTORCRAFT = """---
name: vectorcraft-master
description: VectorCraft MCP serveri orqali CMYK poligrafiya standartlarida professional vektorli dizayn yaratish, SVG asset joylashtirish, shrift tanlash, eksport qilish va majburiy vizual qayta tekshiruv o'tkazish bo'yicha to'liq qo'llanma.
---

# VectorCraft MCP Master Skill (CMYK + Visual Self-Critique)

1. Yangi hujjatni DOIM CMYK bilan oching: `file.new` -> `{"width": "<W> mm", "height": "<H> mm", "units": "Millimeters", "colorMode": "cmyk", "rasterEffectsPpi": 300, "title": "<name>"}`.
2. Murakkab ikonka, care-belgi, EAC/CE/recycling marklari va ornamentlarni qo'lda chizmasdan `vector-asset-sourcing` skilli orqali olib `file.place` + `set_paint` (CMYK, qora uchun K100 `{"c": 0, "m": 0, "y": 0, "k": 100}`) qiling.
3. Shriftlarni `fonts_catalog.json` dan tanlang; `.vectorcraft` ichida matnni live text (`add_text`) holida saqlang.
4. Saqlash va eksportdan so'ng `.claude/skills/vectorcraft-master/scripts/render_audit.py` ni yurgizing va `page_001_clean.png` + `page_001_qa_grid.png` ni `Read` bilan ko'rib kamchiliklarni tuzatib qayta eksport qiling.
"""

DEFAULT_SKILL_PRINT_LABEL = """---
name: label-packaging-design
description: Poligrafiya etiketkalari, stikerlar, birkalar (hang-tag) va qadoqlash dizaynlarini bosma standartlar asosida tayyorlash qoidalari.
---

# Poligrafiya Etiketka va Qadoqlash Dizayni

1. Safe Margin: kesish chizig'idan kamida 2.5-3 mm (hang-tag 3-4 mm) ichkarida matn va logotiplarni joylashtiring.
2. Dieline: alohida `Dieline` qatlamida `fill: "none"`, CMYK Magenta `{"c": 0, "m": 100, "y": 0, "k": 0}`, `strokeWidth: 0.75` bilan chizing.
3. Shriftlarni `fonts_catalog.json` dan tanlang (maksimal 2 ta shrift oilasi, 2-3 ta CMYK rang, kamida 20-30% whitespace).
4. Yakunda `render_audit.py` + `Read` bilan vizual tekshiring.
"""

# Curated OFL print font families downloaded once via Google Fonts CSS2 into persistent /app/data/fonts/print_pack
_PRINT_FONT_PACK_SPECS: List[Tuple[str, str]] = [
    ("Montserrat", "Montserrat:wght@400;600;700"),
    ("CormorantGaramond", "Cormorant+Garamond:wght@400;600;700"),
    ("Oswald", "Oswald:wght@400;600;700"),
    ("Caveat", "Caveat:wght@400;700"),
    ("PlayfairDisplay", "Playfair+Display:ital,wght@0,400;0,700;1,400"),
]

_SYSTEM_PRINT_FAMILY_PREFIXES = (
    "pt sans",
    "pt serif",
    "pt mono",
    "roboto",
    "open sans",
    "eb garamond",
    "inter",
    "lobster",
    "lato",
    "montserrat",
    "cormorant",
    "playfair",
    "oswald",
    "caveat",
    "liberation",
    "dejavu",
    "arial",
    "ocr-b",
)

_FONT_CATALOG_CACHE: Optional[Dict[str, Any]] = None


def _inspect_font_file(font_path: Path, source: str) -> Optional[Dict[str, Any]]:
    try:
        f = fitz.Font(fontfile=str(font_path))
        name = (f.name or font_path.stem).strip()
        if not name:
            return None
        ru_ok = all(f.has_glyph(ord(ch)) > 0 for ch in "БДЖЯя")
        uz_ok = ru_ok and all(f.has_glyph(ord(ch)) > 0 for ch in "ЎҚҒҲўқғҳ")
        return {
            "name": name,
            "file": font_path.name,
            "path": str(font_path.resolve()),
            "source": source,
            "ru_cyrillic": ru_ok,
            "uz_cyrillic": uz_ok,
        }
    except Exception:
        return None


def discover_available_fonts() -> List[Dict[str, Any]]:
    """Scan bundled, print_pack, custom uploaded assets, and curated system print fonts."""
    found: Dict[str, Dict[str, Any]] = {}

    def _scan_dir(root: Path, source: str, filter_prefix: bool = False) -> None:
        if not root.is_dir():
            return
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (".ttf", ".otf"):
                continue
            if filter_prefix:
                low_stem = p.stem.lower().replace("_", " ").replace("-", " ")
                if not any(low_stem.startswith(pref) or pref.replace(" ", "") in low_stem.replace(" ", "") for pref in _SYSTEM_PRINT_FAMILY_PREFIXES):
                    continue
            info = _inspect_font_file(p, source)
            if info and info["name"] not in found:
                found[info["name"]] = info

    # Priority order: user custom assets -> print_pack -> bundled data/fonts -> Linux system print fonts
    _scan_dir(CLAUDE_ASSETS_DIR, "custom_asset", filter_prefix=False)
    _scan_dir(PRINT_FONTS_PACK_DIR, "print_pack", filter_prefix=False)
    _scan_dir(FONTS_DIR, "bundled", filter_prefix=False)
    if os.name == "posix":
        _scan_dir(Path("/usr/share/fonts/truetype"), "system", filter_prefix=True)
        _scan_dir(Path("/usr/share/fonts/opentype"), "system", filter_prefix=True)

    return sorted(found.values(), key=lambda x: (0 if x["source"] == "custom_asset" else 1, x["name"].lower()))


def write_fonts_catalog() -> Dict[str, Any]:
    """Rebuild and persist `fonts_catalog.json` inside CLAUDE_WORKSPACE_DIR."""
    global _FONT_CATALOG_CACHE
    fonts = discover_available_fonts()
    families: Dict[str, Dict[str, Any]] = {}
    for item in fonts:
        # Derive clean base family name (strip style suffixes like Regular/Bold/Italic)
        fam = re.sub(
            r"[\s_-]+(Regular|Bold|Italic|BoldItalic|Bold Italic|Medium|SemiBold|Light|Thin|Black|ExtraBold|Condensed|Narrow)$",
            "",
            item["name"],
            flags=re.IGNORECASE,
        ).strip() or item["name"]
        entry = families.setdefault(
            fam,
            {
                "family": fam,
                "styles": [],
                "ru_cyrillic": False,
                "uz_cyrillic": False,
                "sources": [],
            },
        )
        if item["name"] not in entry["styles"]:
            entry["styles"].append(item["name"])
        entry["ru_cyrillic"] = entry["ru_cyrillic"] or bool(item["ru_cyrillic"])
        entry["uz_cyrillic"] = entry["uz_cyrillic"] or bool(item["uz_cyrillic"])
        if item["source"] not in entry["sources"]:
            entry["sources"].append(item["source"])

    catalog: Dict[str, Any] = {
        "updated_at": round(time.time(), 1),
        "total_font_files": len(fonts),
        "families": sorted(families.values(), key=lambda x: x["family"].lower()),
        "recommended_pairings": {
            "luxury_cosmetic": {
                "heading": ["Cormorant Garamond", "EB Garamond", "PT Serif"],
                "body": ["Montserrat", "Inter", "PT Sans"],
                "note": "Cormorant Garamond va PT Serif O'zbek kirill (Ў Қ Ғ Ҳ) ni 100% qo'llaydi.",
            },
            "fashion_hangtag": {
                "heading": ["Montserrat", "Oswald", "Cormorant Garamond"],
                "body": ["Inter", "Roboto", "PT Sans"],
            },
            "food_craft_organic": {
                "heading": ["Lobster", "Caveat", "PT Serif"],
                "body": ["Montserrat", "Open Sans", "PT Sans"],
            },
            "satin_care_label": {
                "heading": ["PT Sans", "Roboto", "Arial"],
                "body": ["PT Sans", "Arial", "Liberation Sans"],
                "barcode": ["OCR-B 10 BT"],
            },
            "promo_badge": {
                "heading": ["Oswald", "Montserrat", "Roboto"],
                "body": ["Montserrat", "Inter", "PT Sans"],
            },
        },
        "fonts": fonts,
    }
    try:
        CLAUDE_WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        CLAUDE_FONTS_CATALOG_PATH.write_text(
            json.dumps(catalog, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass
    _FONT_CATALOG_CACHE = catalog
    return catalog


def get_fonts_catalog(force_refresh: bool = False) -> Dict[str, Any]:
    global _FONT_CATALOG_CACHE
    if _FONT_CATALOG_CACHE is not None and not force_refresh:
        return _FONT_CATALOG_CACHE
    if not force_refresh and CLAUDE_FONTS_CATALOG_PATH.is_file():
        try:
            data = json.loads(CLAUDE_FONTS_CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("families"), list):
                _FONT_CATALOG_CACHE = data
                return data
        except Exception:
            pass
    return write_fonts_catalog()


def refresh_font_cache() -> Dict[str, Any]:
    """Refresh system fontconfig cache (Linux) and regenerate fonts_catalog.json."""
    if os.name == "posix":
        fc_bin = shutil.which("fc-cache")
        if fc_bin:
            try:
                subprocess.run([fc_bin, "-f"], capture_output=True, timeout=30, check=False)
            except Exception:
                pass
    return write_fonts_catalog()


def _install_print_font_pack() -> int:
    """Download curated static OFL Google Fonts TTFs into persistent `/app/data/fonts/print_pack/`."""
    import urllib.request

    PRINT_FONTS_PACK_DIR.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    for prefix, css_family in _PRINT_FONT_PACK_SPECS:
        existing = list(PRINT_FONTS_PACK_DIR.glob(f"{prefix}*.ttf"))
        if existing:
            continue
        try:
            url = f"https://fonts.googleapis.com/css2?family={css_family}"
            req = urllib.request.Request(url, headers={"User-Agent": "curl/7.81.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                css = resp.read().decode("utf-8", errors="replace")
            ttf_urls = re.findall(r"https://[^\s\)]+\.ttf", css)
            for idx, ttf_url in enumerate(ttf_urls, start=1):
                ttf_req = urllib.request.Request(ttf_url, headers={"User-Agent": "PrintGoo-PrintHub/1.0"})
                with urllib.request.urlopen(ttf_req, timeout=20) as t_resp:
                    raw = t_resp.read()
                if len(raw) > 5000:
                    dest = PRINT_FONTS_PACK_DIR / f"{prefix}_{idx}.ttf"
                    dest.write_bytes(raw)
                    downloaded += 1
        except Exception as exc:
            logger.warning("Print font yuklashda xato (%s): %s", prefix, exc)
            continue

    if downloaded > 0:
        refresh_font_cache()
    return downloaded


def get_prompt_fonts_summary() -> str:
    """Compact bullet summary of installed print font families for Claude design prompts."""
    cat = get_fonts_catalog()
    families = cat.get("families") or []
    if not families:
        return "Liberation Sans, Liberation Serif, DejaVu Sans, Arial"

    custom_fams = [f["family"] for f in families if "custom_asset" in (f.get("sources") or [])]
    uz_fams = [f["family"] for f in families if f.get("uz_cyrillic") and f["family"] not in custom_fams]
    other_fams = [f["family"] for f in families if not f.get("uz_cyrillic") and f["family"] not in custom_fams]

    lines: List[str] = []
    if custom_fams:
        lines.append(f"- Mijoz yuklagan maxsus shriftlar (`assets/`): {', '.join(custom_fams[:10])}")
    if uz_fams:
        lines.append(f"- O'zbek + Rus Kirill (`Ў Қ Ғ Ҳ`) va Lotin to'liq qo'llovchi shriftlar: {', '.join(uz_fams[:16])}")
    if other_fams:
        lines.append(f"- Qo'shimcha Lotin/Display shriftlar: {', '.join(other_fams[:10])}")
    lines.append(f"- To'liq katalog va juftliklar: `{CLAUDE_FONTS_CATALOG_PATH.resolve()}`")
    return "\n".join(lines)


def route_skills_for_job(
    prompt: str,
    input_filenames: List[str],
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    available_skills: Optional[List[str]] = None,
    requested_skills: Optional[List[str]] = None,
    auto_route: bool = True,
) -> Dict[str, Any]:
    """
    Deterministic Smart Skill Router:
    Prevents conflicting or irrelevant skills from being forced into Claude's context.
    - `pdf_vectorize`: PDF input without explicit new-size redesign -> `pdf-vector-rebuilder` + `vector-asset-sourcing`
    - `photo_redesign`: raster photo/screenshot input -> `vectorcraft-master` + `vector-asset-sourcing` + `label-packaging-design`
    - `vector_edit`: `.vectorcraft`/`.svg`/`.ai` input -> `vectorcraft-master` + `label-packaging-design` + `vector-asset-sourcing`
    - `from_scratch`: text brief -> `vectorcraft-master` + `label-packaging-design` + `vector-asset-sourcing`
    User-created custom skills (outside `BUILTIN_SKILL_SLUGS`) are always preserved.
    """
    avail = list(available_skills) if available_skills is not None else [s["slug"] for s in list_skills()]
    avail_set = set(avail)
    req = [Path(s).name for s in (requested_skills or []) if Path(s).name in avail_set]

    exts = [Path(fn).suffix.lower() for fn in input_filenames if fn]
    has_pdf = any(e == ".pdf" for e in exts)
    has_image = any(e in IMAGE_EXTENSIONS for e in exts)
    has_vector = any(e in VECTOR_EXTENSIONS for e in exts)
    has_explicit_size = bool(width_mm and height_mm and width_mm > 0 and height_mm > 0)

    if has_pdf and (
        not has_explicit_size
        or (bool(_PDF_VECTORIZE_HINT_RE.search(prompt)) and not bool(_REDESIGN_NEW_SIZE_HINT_RE.search(prompt)))
    ):
        mode = "pdf_vectorize"
        preferred_builtins = ["pdf-vector-rebuilder", "vector-asset-sourcing"]
        reason = "PDF kiruvchi fayl asl o'lchamida 100% CMYK vektorga o'tkaziladi (pdf-vector-rebuilder)."
    elif has_image:
        mode = "photo_redesign"
        preferred_builtins = ["vectorcraft-master", "vector-asset-sourcing", "label-packaging-design"]
        reason = "Rasm/foto namunasidan VectorCraft MCP + haqiqiy SVG assetlar bilan vektor dizayn yaratiladi."
    elif has_vector:
        mode = "vector_edit"
        preferred_builtins = ["vectorcraft-master", "label-packaging-design", "vector-asset-sourcing"]
        reason = "Mavjud vektor fayl VectorCraft MCP orqali tahrirlanadi."
    else:
        mode = "from_scratch"
        preferred_builtins = ["vectorcraft-master", "label-packaging-design", "vector-asset-sourcing"]
        reason = "Noldan CMYK vektor dizayn VectorCraft MCP + poligrafiya qoidalari bilan yaratiladi."

    if not auto_route and requested_skills is not None:
        selected = req
        skipped = [s for s in avail if s not in selected]
        return {
            "mode": mode,
            "skills": selected,
            "skipped_skills": skipped,
            "reason": "Qo'lda tanlangan skillar ishlatildi.",
            "auto_routed": False,
        }

    # Preserve any custom user-created skills (from requested_skills if provided, else all available custom skills)
    custom_pool = req if requested_skills is not None else avail
    custom_skills = [s for s in custom_pool if s not in BUILTIN_SKILL_SLUGS and s in avail_set]

    selected = [s for s in preferred_builtins if s in avail_set]
    for cs in custom_skills:
        if cs not in selected:
            selected.append(cs)

    skipped = [s for s in avail if s not in selected]
    return {
        "mode": mode,
        "skills": selected,
        "skipped_skills": skipped,
        "reason": reason,
        "auto_routed": True,
    }


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return s or "custom-skill"


def _strip_ansi(text: str) -> str:
    cleaned = ANSI_ESCAPE_RE.sub("", text)
    cleaned = INCOMPLETE_TRAILING_ESC_RE.sub("", cleaned)
    return CONTROL_CHARS_RE.sub("", cleaned)


def _normalize_extracted_url(url: str) -> str:
    return url.strip().rstrip(".,;:)]}>")


def _score_claude_auth_url(url: str, *, from_osc8: bool = False) -> Optional[Tuple[int, int, int, int, str]]:
    clean = _normalize_extracted_url(url)
    if not clean or any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in clean):
        return None
    try:
        parsed = urlparse(clean)
    except Exception:
        return None
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if not any(host == d or host.endswith("." + d) for d in _CLAUDE_AUTH_ROOT_DOMAINS):
        return None
    if any(host.startswith(pref) for pref in _CLAUDE_NON_AUTH_HOST_PREFIXES):
        return None

    path = (parsed.path or "").lower()
    query = parsed.query or ""
    if "/oauth/authorize" in path or "/authorize" in path:
        if not query:
            return None
        priority = 3
    elif "/oauth/" in path or "/login" in path:
        priority = 2
    elif query:
        priority = 1
    else:
        return None

    low_query = query.lower()
    non_localhost_bonus = 0 if ("localhost" in low_query or "127.0.0.1" in low_query) else 1
    return (priority, non_localhost_bonus, 1 if from_osc8 else 0, len(clean), clean)


def _extract_claude_oauth_url(raw_text: str, *, final: bool = False) -> Optional[str]:
    """Extract the cleanest Claude OAuth sign-in URL from raw PTY/stdout output (OSC 8 or plain text)."""
    candidates: List[Tuple[int, int, int, int, str]] = []

    # 1. Complete OSC 8 hyperlinks carry the exact, unwrapped URL in their URI field.
    for m in OSC8_URL_RE.finditer(raw_text):
        scored = _score_claude_auth_url(m.group(1), from_osc8=True)
        if scored:
            candidates.append(scored)

    # 2. Fallback: plain text after properly stripping ANSI/OSC escape sequences.
    cleaned = _strip_ansi(raw_text)
    lines = cleaned.splitlines()
    ends_with_delim = final or (len(cleaned) > 0 and cleaned[-1].isspace())

    for idx, line in enumerate(lines):
        for m in URL_RE.finditer(line):
            is_last_line = idx == len(lines) - 1
            # Wait for trailing whitespace/newline so an in-flight plain-text URL is never truncated.
            if is_last_line and m.end() == len(line) and not ends_with_delim:
                continue

            url = m.group(0)
            # Reconstruct hard-wrapped multi-line full OAuth URLs (only when query params with '=' exist)
            if "/authorize?" in url and "=" in url and m.end() == len(line.rstrip()):
                j = idx + 1
                prev_len = len(line.strip())
                while j < len(lines):
                    nxt = lines[j].strip()
                    if not nxt or " " in nxt or "\t" in nxt:
                        break
                    if nxt.startswith(("http://", "https://")):
                        break
                    if not _URL_CONT_LINE_RE.fullmatch(nxt):
                        break
                    has_query_sig = any(ch in nxt for ch in ("&", "=", "%"))
                    if not has_query_sig:
                        if prev_len < 60 or nxt.endswith((".", ":", "!", "?")) or _PLAIN_WORD_RE.fullmatch(nxt):
                            break
                    if j == len(lines) - 1 and not ends_with_delim:
                        url = ""
                        break
                    url += nxt
                    prev_len = len(nxt)
                    j += 1

            if url:
                scored = _score_claude_auth_url(url, from_osc8=False)
                if scored:
                    candidates.append(scored)

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return candidates[-1][4]


def _clean_login_output_lines(raw_text: str) -> List[str]:
    cleaned = _strip_ansi(raw_text).replace("\r\n", "\n")
    lines: List[str] = []
    for raw_line in cleaned.split("\n"):
        parts = [p.strip() for p in raw_line.split("\r") if p.strip()]
        if not parts:
            continue
        line = parts[-1]
        if not lines or lines[-1] != line:
            lines.append(line)
    return lines[-30:]


def _merge_claude_settings(settings_file: Path) -> None:
    """Seed or non-destructively merge required permission entries into settings.json."""
    if not settings_file.is_file():
        settings_file.write_text(
            json.dumps(DEFAULT_CLAUDE_SETTINGS, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return
    try:
        current = json.loads(settings_file.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            return
        perms = current.setdefault("permissions", {})
        if isinstance(perms, dict):
            allow = perms.setdefault("allow", [])
            if isinstance(allow, list):
                changed = False
                for entry in DEFAULT_CLAUDE_SETTINGS["permissions"]["allow"]:
                    if entry not in allow:
                        allow.append(entry)
                        changed = True
                if changed:
                    settings_file.write_text(
                        json.dumps(current, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
    except Exception:
        pass


def ensure_claude_workspace() -> None:
    """Seed default .mcp.json, CLAUDE.md, and built-in skills; sync upgrades safely on persistent volumes."""
    CLAUDE_HOME_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    version_marker = CLAUDE_WORKSPACE_DIR / ".workspace_seed_version"
    current_seed_ver = version_marker.read_text(encoding="utf-8").strip() if version_marker.is_file() else ""
    needs_upgrade = current_seed_ver != WORKSPACE_SEED_VERSION

    if not CLAUDE_MCP_CONFIG_PATH.is_file():
        CLAUDE_MCP_CONFIG_PATH.write_text(
            json.dumps(DEFAULT_MCP_CONFIG, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    if not CLAUDE_MD_PATH.is_file():
        CLAUDE_MD_PATH.write_text(DEFAULT_CLAUDE_MD.strip() + "\n", encoding="utf-8")
    elif needs_upgrade:
        existing_md = CLAUDE_MD_PATH.read_text(encoding="utf-8", errors="ignore")
        if "render_audit.py" not in existing_md:
            CLAUDE_MD_PATH.write_text(DEFAULT_CLAUDE_MD.strip() + "\n", encoding="utf-8")

    # Seed or merge .claude/settings.json for automatic permissions on skills, files, and VectorCraft MCP
    for settings_dir in (CLAUDE_WORKSPACE_DIR / ".claude", CLAUDE_HOME_DIR / ".claude"):
        settings_dir.mkdir(parents=True, exist_ok=True)
        _merge_claude_settings(settings_dir / "settings.json")

    # Seed bundled directory skills from data_seed/default_skills or data/default_skills
    # (vectorcraft-master + render_audit.py, label-packaging-design, vector-asset-sourcing, pdf-vector-rebuilder)
    for seed_root in (BASE_DIR / "data_seed" / "default_skills", BASE_DIR / "data" / "default_skills"):
        if not seed_root.is_dir():
            continue
        for src_skill_dir in sorted(seed_root.iterdir()):
            if not src_skill_dir.is_dir():
                continue
            dest_skill_dir = CLAUDE_SKILLS_DIR / src_skill_dir.name
            if not (dest_skill_dir / "SKILL.md").is_file() or needs_upgrade:
                shutil.copytree(src_skill_dir, dest_skill_dir, dirs_exist_ok=True)

    # Fallback if bundled directories were missing for any reason
    vc_dir = CLAUDE_SKILLS_DIR / "vectorcraft-master"
    if not (vc_dir / "SKILL.md").is_file():
        vc_dir.mkdir(parents=True, exist_ok=True)
        (vc_dir / "SKILL.md").write_text(DEFAULT_SKILL_VECTORCRAFT.strip() + "\n", encoding="utf-8")

    lbl_dir = CLAUDE_SKILLS_DIR / "label-packaging-design"
    if not (lbl_dir / "SKILL.md").is_file():
        lbl_dir.mkdir(parents=True, exist_ok=True)
        (lbl_dir / "SKILL.md").write_text(DEFAULT_SKILL_PRINT_LABEL.strip() + "\n", encoding="utf-8")

    if needs_upgrade or not CLAUDE_FONTS_CATALOG_PATH.is_file():
        try:
            write_fonts_catalog()
        except Exception:
            pass

    if needs_upgrade:
        try:
            version_marker.write_text(WORKSPACE_SEED_VERSION + "\n", encoding="utf-8")
        except Exception:
            pass


# Initialize workspace on module load
ensure_claude_workspace()


# ---------------------------------------------------------------------------
# Environment & Authentication Helpers
# ---------------------------------------------------------------------------
def load_saved_auth_env() -> Dict[str, str]:
    if not CLAUDE_AUTH_ENV_PATH.is_file():
        return {}
    try:
        data = json.loads(CLAUDE_AUTH_ENV_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if v}
    except Exception:
        pass
    return {}


def save_auth_env(oauth_token: Optional[str] = None, api_key: Optional[str] = None) -> Dict[str, Any]:
    current = load_saved_auth_env()
    if oauth_token is not None:
        tok = oauth_token.strip()
        if tok:
            current["CLAUDE_CODE_OAUTH_TOKEN"] = tok
        else:
            current.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    if api_key is not None:
        key = api_key.strip()
        if key:
            current["ANTHROPIC_API_KEY"] = key
        else:
            current.pop("ANTHROPIC_API_KEY", None)

    CLAUDE_HOME_DIR.mkdir(parents=True, exist_ok=True)
    CLAUDE_AUTH_ENV_PATH.write_text(
        json.dumps(current, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return get_system_status()


def _build_claude_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["HOME"] = str(CLAUDE_HOME_DIR)
    env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_HOME_DIR / ".claude")
    env["CI"] = "true"
    env["TERM"] = "dumb"
    saved = load_saved_auth_env()
    for k, v in saved.items():
        if v:
            env[k] = v
    return env


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 10:
        return "***"
    return f"{val[:6]}...{val[-4:]}"


# ---------------------------------------------------------------------------
# Interactive `claude login` session manager
# ---------------------------------------------------------------------------
class _LoginSession:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: Optional[subprocess.Popen] = None
        self.master_fd: Optional[int] = None
        self.output_lines: List[str] = []
        self.oauth_url: Optional[str] = None
        self.status: str = "idle"  # idle | waiting_for_code | completed | error
        self.message: str = ""

    def reset_unlocked(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except Exception:
                pass
        self.proc = None
        self.master_fd = None
        self.output_lines = []
        self.oauth_url = None
        self.status = "idle"
        self.message = ""


_LOGIN_SESSION = _LoginSession()


def _update_login_session_from_raw(p: subprocess.Popen, raw_text: str, *, final: bool = False) -> None:
    lines = _clean_login_output_lines(raw_text)
    candidate_url = _extract_claude_oauth_url(raw_text, final=final)
    with _LOGIN_SESSION.lock:
        if _LOGIN_SESSION.proc is not p:
            return
        _LOGIN_SESSION.output_lines = lines
        if candidate_url:
            _LOGIN_SESSION.oauth_url = candidate_url
            _LOGIN_SESSION.message = (
                "Quyidagi havolani ochib, Claude obunangiz bilan kiring va tasdiqlash kodini kiriting."
            )


def start_claude_login() -> Dict[str, Any]:
    """Launch `claude auth login` (or `claude login`) and capture the OAuth URL."""
    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError(
            "Claude Code CLI ('claude') topilmadi. Docker konteynerda '@anthropic-ai/claude-code' o'rnatilganligini tekshiring."
        )

    with _LOGIN_SESSION.lock:
        _LOGIN_SESSION.reset_unlocked()
        _LOGIN_SESSION.status = "waiting_for_code"
        _LOGIN_SESSION.message = "Claude login jarayoni boshlandi..."

        env = _build_claude_env()
        env.pop("CI", None)
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env["TERM"] = "xterm-256color"
        env["COLUMNS"] = "600"
        env["BROWSER"] = "false" if os.name == "posix" else "echo"
        env.setdefault("CLAUDE_CODE_FULL_SIGN_IN_LINK", "1")

        # Use pty on POSIX (Linux VPS / Docker) so interactive CLI prints OAuth URL properly
        if os.name == "posix":
            import fcntl
            import pty
            import struct
            import termios

            master_fd, slave_fd = pty.openpty()
            try:
                winsize = struct.pack("HHHH", 40, 600, 0, 0)
                fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
            except Exception:
                pass

            proc = subprocess.Popen(
                [claude_bin, "auth", "login"],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(CLAUDE_WORKSPACE_DIR),
                env=env,
                close_fds=True,
            )
            os.close(slave_fd)
            _LOGIN_SESSION.proc = proc
            _LOGIN_SESSION.master_fd = master_fd

            def _reader_posix(fd: int, p: subprocess.Popen) -> None:
                decoder = codecs.getincrementaldecoder("utf-8")("replace")
                raw_buf = ""
                while True:
                    try:
                        chunk = os.read(fd, 4096)
                        if not chunk:
                            break
                        raw_buf += decoder.decode(chunk, final=False)
                        if len(raw_buf) > 65536:
                            raw_buf = raw_buf[-65536:]
                        _update_login_session_from_raw(p, raw_buf, final=False)
                    except OSError:
                        break
                tail = decoder.decode(b"", final=True)
                if tail:
                    raw_buf += tail
                _update_login_session_from_raw(p, raw_buf, final=True)
                rc = p.wait()
                with _LOGIN_SESSION.lock:
                    if _LOGIN_SESSION.proc is not p:
                        return
                    if rc == 0:
                        _LOGIN_SESSION.status = "completed"
                        _LOGIN_SESSION.message = "Claude Code muvaffaqiyatli ulandi!"
                    elif _LOGIN_SESSION.status == "waiting_for_code":
                        _LOGIN_SESSION.status = "error"
                        _LOGIN_SESSION.message = f"Login jarayoni yakunlandi (kod: {rc})."

            threading.Thread(target=_reader_posix, args=(master_fd, proc), daemon=True).start()
        else:
            proc = subprocess.Popen(
                [claude_bin, "auth", "login"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=str(CLAUDE_WORKSPACE_DIR),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _LOGIN_SESSION.proc = proc

            def _reader_win(p: subprocess.Popen) -> None:
                assert p.stdout is not None
                raw_buf = ""
                for raw_line in p.stdout:
                    raw_buf += raw_line
                    if len(raw_buf) > 65536:
                        raw_buf = raw_buf[-65536:]
                    _update_login_session_from_raw(p, raw_buf, final=False)
                _update_login_session_from_raw(p, raw_buf, final=True)
                rc = p.wait()
                with _LOGIN_SESSION.lock:
                    if _LOGIN_SESSION.proc is not p:
                        return
                    if rc == 0:
                        _LOGIN_SESSION.status = "completed"
                        _LOGIN_SESSION.message = "Claude Code muvaffaqiyatli ulandi!"
                    elif _LOGIN_SESSION.status == "waiting_for_code":
                        _LOGIN_SESSION.status = "error"
                        _LOGIN_SESSION.message = f"Login jarayoni yakunlandi (kod: {rc})."

            threading.Thread(target=_reader_win, args=(proc,), daemon=True).start()

    # Wait up to 10 seconds for the OAuth URL to appear
    deadline = time.time() + 10.0
    while time.time() < deadline:
        with _LOGIN_SESSION.lock:
            if _LOGIN_SESSION.oauth_url or _LOGIN_SESSION.status in ("completed", "error"):
                break
        time.sleep(0.15)

    return get_login_session_state()


def submit_claude_login_code(code: str) -> Dict[str, Any]:
    """Send the OAuth verification code to the active `claude auth login` process."""
    clean_code = code.strip()
    if not clean_code:
        raise ValueError("Tasdiqlash kodini kiriting.")

    with _LOGIN_SESSION.lock:
        proc = _LOGIN_SESSION.proc
        master_fd = _LOGIN_SESSION.master_fd
        if not proc or proc.poll() is not None:
            raise RuntimeError("Faol login jarayoni topilmadi. Qaytadan 'Login boshlash' tugmasini bosing.")

        if master_fd is not None:
            os.write(master_fd, clean_code.encode("utf-8"))
        elif proc.stdin is not None:
            proc.stdin.write(clean_code + "\n")
            proc.stdin.flush()

    if master_fd is not None:
        # Send Enter (\r) separately so raw-mode TUI inputs treat it as submit rather than pasted text
        time.sleep(0.15)
        with _LOGIN_SESSION.lock:
            if _LOGIN_SESSION.proc is proc and _LOGIN_SESSION.master_fd == master_fd and proc.poll() is None:
                try:
                    os.write(master_fd, b"\r")
                except OSError:
                    pass

    # Wait up to 8 seconds for completion
    deadline = time.time() + 8.0
    while time.time() < deadline:
        with _LOGIN_SESSION.lock:
            if _LOGIN_SESSION.proc is not proc or _LOGIN_SESSION.status in ("completed", "error"):
                break
        time.sleep(0.25)

    return get_login_session_state()


def get_login_session_state() -> Dict[str, Any]:
    with _LOGIN_SESSION.lock:
        return {
            "status": _LOGIN_SESSION.status,
            "oauth_url": _LOGIN_SESSION.oauth_url,
            "message": _LOGIN_SESSION.message,
            "output": "\n".join(_LOGIN_SESSION.output_lines[-20:]),
        }


# ---------------------------------------------------------------------------
# System Status & One-Time Persistent Volume Tools Bootstrap (/app/data/tools)
# ---------------------------------------------------------------------------
_BOOTSTRAP_LOCK = threading.Lock()
_BOOTSTRAP_STATE: Dict[str, Any] = {
    "running": False,
    "step": "",
    "error": "",
}
NODE_VERSION = "22.14.0"
VECTORCRAFT_VERSION = "0.24.1"


def _bootstrap_tools_worker() -> None:
    """
    One-time background installer that places Node.js, Claude Code CLI,
    vectorcraft-cli, and vectorcraft-web inside the persistent `/app/data` volume
    so `docker compose build` takes <45 seconds and tools persist across all deploys.
    """
    import platform
    import tarfile
    import urllib.request

    try:
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        TOOLS_BIN_DIR.mkdir(parents=True, exist_ok=True)
        machine = platform.machine().lower()
        is_arm = machine in ("aarch64", "arm64")

        # 1. Install Node.js into /app/data/tools/node if not present (Linux)
        if os.name == "posix" and not shutil.which("node"):
            _BOOTSTRAP_STATE["step"] = "Node.js 22 yuklanmoqda..."
            node_arch = "arm64" if is_arm else "x64"
            node_url = f"https://nodejs.org/dist/v{NODE_VERSION}/node-v{NODE_VERSION}-linux-{node_arch}.tar.xz"
            node_archive = TOOLS_DIR / f"node-v{NODE_VERSION}.tar.xz"
            node_dest = TOOLS_DIR / "node"
            logger.info("Persistent volume ichiga Node.js yuklanmoqda: %s", node_url)
            urllib.request.urlretrieve(node_url, str(node_archive))
            node_dest.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["tar", "-xJf", str(node_archive), "-C", str(node_dest), "--strip-components=1"],
                check=True,
                timeout=120,
            )
            node_archive.unlink(missing_ok=True)

        # 2. Install @anthropic-ai/claude-code into /app/data/tools/npm-global if not present
        if os.name == "posix" and not shutil.which("claude"):
            npm_bin = shutil.which("npm") or str(TOOLS_NODE_BIN_DIR / "npm")
            if Path(npm_bin).is_file():
                _BOOTSTRAP_STATE["step"] = "Claude Code CLI o'rnatilmoqda..."
                npm_prefix = TOOLS_DIR / "npm-global"
                npm_prefix.mkdir(parents=True, exist_ok=True)
                logger.info("Persistent volume ichiga @anthropic-ai/claude-code o'rnatilmoqda...")
                subprocess.run(
                    [
                        npm_bin,
                        "install",
                        "-g",
                        "--prefix",
                        str(npm_prefix),
                        "@anthropic-ai/claude-code",
                        "--no-audit",
                        "--no-fund",
                    ],
                    check=True,
                    timeout=300,
                    env=_build_claude_env(),
                )

        # 3. Install vectorcraft-cli into /app/data/tools/bin/vectorcraft-cli if not present
        if os.name == "posix" and not shutil.which("vectorcraft-cli"):
            _BOOTSTRAP_STATE["step"] = "VectorCraft CLI (MCP) yuklanmoqda..."
            vc_arch = "aarch64" if is_arm else "x86_64"
            tar_name = f"vectorcraft-{VECTORCRAFT_VERSION}-linux-{vc_arch}.tar.gz"
            vc_url = f"https://github.com/storytold/vectorcraft/releases/download/v{VECTORCRAFT_VERSION}/{tar_name}"
            vc_archive = TOOLS_DIR / tar_name
            logger.info("Persistent volume ichiga vectorcraft-cli yuklanmoqda: %s", vc_url)
            urllib.request.urlretrieve(vc_url, str(vc_archive))
            member_path = f"vectorcraft-{VECTORCRAFT_VERSION}-linux-{vc_arch}/bin/vectorcraft-cli"
            with tarfile.open(str(vc_archive), "r:gz") as tf:
                member = tf.getmember(member_path)
                fobj = tf.extractfile(member)
                if fobj:
                    dest_bin = TOOLS_BIN_DIR / "vectorcraft-cli"
                    dest_bin.write_bytes(fobj.read())
                    dest_bin.chmod(0o755)
            vc_archive.unlink(missing_ok=True)

        # 4. Install vectorcraft-web into /app/data/vectorcraft_web if not present
        if not (VECTORCRAFT_WEB_DIR / "index.html").is_file():
            _BOOTSTRAP_STATE["step"] = "VectorCraft Web (WASM) yuklanmoqda..."
            logger.info("Persistent volume ichiga vectorcraft-web yuklanmoqda...")
            install_vectorcraft_web_bundle()

        # 5. Install curated OFL Google Print Font Pack into /app/data/fonts/print_pack if not present
        if not any(PRINT_FONTS_PACK_DIR.glob("*.ttf")):
            _BOOTSTRAP_STATE["step"] = "Poligrafiya shriftlari yuklanmoqda..."
            logger.info("Persistent volume ichiga OFL print shriftlar yuklanmoqda...")
            _install_print_font_pack()

        _BOOTSTRAP_STATE["step"] = ""
        _BOOTSTRAP_STATE["error"] = ""
        logger.info("Barcha AI va VectorCraft vositalari /app/data ichida tayyor!")
    except Exception as exc:
        logger.warning("Tools bootstrap xatosi: %s", exc)
        _BOOTSTRAP_STATE["error"] = str(exc)
    finally:
        _BOOTSTRAP_STATE["running"] = False


def start_background_tools_bootstrap() -> None:
    """Start the non-blocking background installer if any tool is missing on Linux."""
    if os.name != "posix":
        return
    need_install = (
        not shutil.which("claude")
        or not shutil.which("vectorcraft-cli")
        or not (VECTORCRAFT_WEB_DIR / "index.html").is_file()
        or not any(PRINT_FONTS_PACK_DIR.glob("*.ttf"))
    )
    if not need_install:
        return
    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAP_STATE["running"]:
            return
        _BOOTSTRAP_STATE["running"] = True
        _BOOTSTRAP_STATE["step"] = "Tekshirilmoqda..."
        threading.Thread(target=_bootstrap_tools_worker, daemon=True).start()


def _detect_binary_version(cmd: List[str]) -> Tuple[bool, str]:
    exe = shutil.which(cmd[0])
    if not exe:
        if _BOOTSTRAP_STATE["running"]:
            return False, _BOOTSTRAP_STATE["step"] or "Orqa fonda o'rnatilmoqda..."
        return False, "O'rnatilmagan"
    try:
        res = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            env=_build_claude_env(),
        )
        out = (res.stdout or res.stderr or "").strip()
        first_line = out.splitlines()[0].strip() if out else "O'rnatilgan"
        return True, first_line
    except Exception as exc:
        return True, f"Mavjud ({exc})"


def _check_claude_auth(claude_installed: bool) -> Dict[str, Any]:
    saved = load_saved_auth_env()
    env = _build_claude_env()
    oauth_tok = env.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    api_key = env.get("ANTHROPIC_API_KEY", "")

    cred_files = [
        CLAUDE_HOME_DIR / ".claude" / ".credentials.json",
        CLAUDE_HOME_DIR / ".claude.json",
    ]
    has_cred_file = any(p.is_file() and p.stat().st_size > 10 for p in cred_files)

    auth_method = "none"
    authenticated = False
    account_info = ""

    if oauth_tok:
        authenticated = True
        auth_method = "oauth_token"
        account_info = f"CLAUDE_CODE_OAUTH_TOKEN ({_mask_secret(oauth_tok)})"
    elif api_key:
        authenticated = True
        auth_method = "api_key"
        account_info = f"ANTHROPIC_API_KEY ({_mask_secret(api_key)})"

    if claude_installed:
        claude_bin = shutil.which("claude")
        if claude_bin:
            try:
                res = subprocess.run(
                    [claude_bin, "auth", "status"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=6,
                    env=env,
                    cwd=str(CLAUDE_WORKSPACE_DIR),
                )
                raw = _strip_ansi((res.stdout or "") + "\n" + (res.stderr or "")).strip()
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        logged_in = bool(parsed.get("loggedIn") or parsed.get("authenticated"))
                        if logged_in:
                            authenticated = True
                            auth_method = parsed.get("authMethod") or parsed.get("subscriptionType") or "subscription"
                            email = parsed.get("email") or parsed.get("account", {}).get("email") or ""
                            sub = parsed.get("subscriptionType") or ""
                            account_info = " · ".join(x for x in [email, sub, auth_method] if x) or "Claude Subscription"
                except Exception:
                    low = raw.lower()
                    if "logged in" in low or "authenticated" in low or "subscription" in low:
                        if "not logged in" not in low:
                            authenticated = True
                            auth_method = "subscription"
                            account_info = raw.splitlines()[0] if raw else "Claude Subscription"
            except Exception:
                pass

    if not authenticated and has_cred_file:
        # Check if .credentials.json has oauth data
        cred_path = CLAUDE_HOME_DIR / ".claude" / ".credentials.json"
        if cred_path.is_file():
            try:
                cdata = json.loads(cred_path.read_text(encoding="utf-8"))
                if cdata.get("claudeAiOauth"):
                    authenticated = True
                    auth_method = "subscription"
                    sub_type = cdata["claudeAiOauth"].get("subscriptionType", "Pro/Max")
                    account_info = f"Claude Obuna ({sub_type})"
            except Exception:
                pass

    return {
        "authenticated": authenticated,
        "auth_method": auth_method,
        "account_info": account_info or ("Ulangan" if authenticated else "Ulanmagan"),
        "has_saved_oauth_token": bool(saved.get("CLAUDE_CODE_OAUTH_TOKEN")),
        "has_saved_api_key": bool(saved.get("ANTHROPIC_API_KEY")),
        "masked_oauth_token": _mask_secret(saved.get("CLAUDE_CODE_OAUTH_TOKEN", "")),
        "masked_api_key": _mask_secret(saved.get("ANTHROPIC_API_KEY", "")),
        "login_session": get_login_session_state(),
    }


def get_system_status() -> Dict[str, Any]:
    ensure_claude_workspace()
    start_background_tools_bootstrap()
    claude_ok, claude_ver = _detect_binary_version(["claude", "--version"])
    vc_ok, vc_ver = _detect_binary_version(["vectorcraft-cli", "--version"])
    vc_web_ok = (VECTORCRAFT_WEB_DIR / "index.html").is_file()

    auth_info = _check_claude_auth(claude_ok)
    skills = list_skills()
    assets = list_assets()
    fonts_cat = get_fonts_catalog()
    try:
        import vtracer  # type: ignore  # noqa: F401
        vtracer_ok = True
    except ImportError:
        vtracer_ok = False

    return {
        "claude_cli": {
            "installed": claude_ok,
            "version": claude_ver,
        },
        "vectorcraft_cli": {
            "installed": vc_ok,
            "version": vc_ver,
        },
        "vectorcraft_web": {
            "installed": vc_web_ok,
            "url": "/vectorcraft/",
        },
        "auth": auth_info,
        "workspace_dir": str(CLAUDE_WORKSPACE_DIR),
        "skills_count": len(skills),
        "assets_count": len(assets),
        "fonts_count": len(fonts_cat.get("families") or []),
        "vtracer_installed": vtracer_ok,
    }


# ---------------------------------------------------------------------------
# Skills Management (.claude/skills/<slug>/SKILL.md + files)
# ---------------------------------------------------------------------------
def _parse_skill_frontmatter(content: str, fallback_name: str) -> Tuple[str, str]:
    name = fallback_name
    description = ""
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            for line in fm.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip().lower()
                    v = v.strip().strip('"').strip("'")
                    if k == "name" and v:
                        name = v
                    elif k == "description" and v:
                        description = v
    return name, description


def list_skills() -> List[Dict[str, Any]]:
    ensure_claude_workspace()
    items: List[Dict[str, Any]] = []
    for folder in sorted(CLAUDE_SKILLS_DIR.iterdir()):
        if not folder.is_dir():
            continue
        skill_md = folder / "SKILL.md"
        content = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md.is_file() else ""
        name, description = _parse_skill_frontmatter(content, folder.name)
        extra_files = [
            {
                "name": f.relative_to(folder).as_posix(),
                "size_kb": round(f.stat().st_size / 1024.0, 1),
            }
            for f in sorted(folder.rglob("*"))
            if f.is_file() and f.name != "SKILL.md"
        ]
        items.append(
            {
                "slug": folder.name,
                "name": name,
                "description": description,
                "has_skill_md": skill_md.is_file(),
                "extra_files": extra_files,
                "updated_at": folder.stat().st_mtime,
            }
        )
    return items


def get_skill(slug: str) -> Dict[str, Any]:
    safe_slug = Path(slug).name
    folder = CLAUDE_SKILLS_DIR / safe_slug
    if not folder.is_dir():
        raise FileNotFoundError(f"Skill topilmadi: {safe_slug}")
    skill_md = folder / "SKILL.md"
    content = skill_md.read_text(encoding="utf-8", errors="replace") if skill_md.is_file() else ""
    name, description = _parse_skill_frontmatter(content, safe_slug)
    extra_files = [
        {
            "name": f.relative_to(folder).as_posix(),
            "size_kb": round(f.stat().st_size / 1024.0, 1),
        }
        for f in sorted(folder.rglob("*"))
        if f.is_file() and f.name != "SKILL.md"
    ]
    return {
        "slug": safe_slug,
        "name": name,
        "description": description,
        "content": content,
        "extra_files": extra_files,
    }


def save_skill(
    name: str,
    description: str,
    content: str,
    slug: Optional[str] = None,
) -> Dict[str, Any]:
    safe_slug = _slugify(slug or name)
    folder = CLAUDE_SKILLS_DIR / safe_slug
    folder.mkdir(parents=True, exist_ok=True)

    body = content.strip()
    if not body.startswith("---"):
        clean_name = name.strip() or safe_slug
        clean_desc = description.strip() or "Maxsus dizayn skilli"
        body = f"---\nname: {clean_name}\ndescription: {clean_desc}\n---\n\n{body}"

    (folder / "SKILL.md").write_text(body + "\n", encoding="utf-8")
    return get_skill(safe_slug)


def delete_skill(slug: str) -> Dict[str, Any]:
    safe_slug = Path(slug).name
    folder = CLAUDE_SKILLS_DIR / safe_slug
    if not folder.is_dir():
        raise FileNotFoundError(f"Skill topilmadi: {safe_slug}")
    shutil.rmtree(folder)
    return {"ok": True, "deleted": safe_slug}


def upload_skill_file(slug: str, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    safe_slug = _slugify(slug)
    folder = CLAUDE_SKILLS_DIR / safe_slug
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    if not safe_name:
        raise ValueError("Fayl nomi noto'g'ri.")

    # If a ZIP archive is uploaded and contains SKILL.md, extract it into the skill folder
    if safe_name.lower().endswith(".zip"):
        import io

        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            skill_md_entries = [n for n in names if Path(n).name == "SKILL.md"]
            if skill_md_entries:
                root_prefix = Path(skill_md_entries[0]).parent.as_posix()
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    rel_posix = Path(member.filename).as_posix()
                    if root_prefix and root_prefix != "." and rel_posix.startswith(root_prefix + "/"):
                        rel_posix = rel_posix[len(root_prefix) + 1 :]
                    rel_parts = [p for p in Path(rel_posix).parts if p not in ("", ".", "..")]
                    if rel_parts:
                        dest = folder.joinpath(*rel_parts)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(zf.read(member))
                return get_skill(safe_slug)

    target = folder / safe_name
    target.write_bytes(raw_bytes)
    return get_skill(safe_slug)


def delete_skill_file(slug: str, filename: str) -> Dict[str, Any]:
    safe_slug = Path(slug).name
    folder = (CLAUDE_SKILLS_DIR / safe_slug).resolve()
    rel_parts = [p for p in Path(filename).parts if p not in ("", ".", "..")]
    if not rel_parts:
        raise FileNotFoundError("Fayl nomi noto'g'ri")
    target = folder.joinpath(*rel_parts).resolve()
    if not str(target).startswith(str(folder)) or not target.is_file():
        raise FileNotFoundError(f"Fayl topilmadi: {filename}")
    target.unlink()
    return get_skill(safe_slug)


# ---------------------------------------------------------------------------
# Server Assets Management (/app/data/claude_workspace/assets/)
# ---------------------------------------------------------------------------
def list_assets() -> List[Dict[str, Any]]:
    ensure_claude_workspace()
    items: List[Dict[str, Any]] = []
    for p in sorted(CLAUDE_ASSETS_DIR.iterdir()):
        if not p.is_file():
            continue
        items.append(
            {
                "name": p.name,
                "ext": p.suffix.lower(),
                "size_kb": round(p.stat().st_size / 1024.0, 1),
                "updated_at": p.stat().st_mtime,
            }
        )
    return items


def save_asset(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    ensure_claude_workspace()
    safe_name = Path(filename).name
    if not safe_name:
        raise ValueError("Fayl nomi bo'sh bo'lishi mumkin emas.")
    target = CLAUDE_ASSETS_DIR / safe_name
    target.write_bytes(raw_bytes)
    if target.suffix.lower() in FONT_EXTENSIONS:
        refresh_font_cache()
    return {
        "name": target.name,
        "ext": target.suffix.lower(),
        "size_kb": round(len(raw_bytes) / 1024.0, 1),
    }


def delete_asset(filename: str) -> Dict[str, Any]:
    safe_name = Path(filename).name
    target = CLAUDE_ASSETS_DIR / safe_name
    if not target.is_file():
        raise FileNotFoundError(f"Asset topilmadi: {safe_name}")
    is_font = target.suffix.lower() in FONT_EXTENSIONS
    target.unlink()
    if is_font:
        refresh_font_cache()
    return {"ok": True, "deleted": safe_name}


def get_asset_path(filename: str) -> Path:
    safe_name = Path(filename).name
    target = CLAUDE_ASSETS_DIR / safe_name
    if not target.is_file():
        raise FileNotFoundError(f"Asset topilmadi: {safe_name}")
    return target


# ---------------------------------------------------------------------------
# Workspace Config (.mcp.json & CLAUDE.md)
# ---------------------------------------------------------------------------
def get_workspace_config() -> Dict[str, Any]:
    ensure_claude_workspace()
    mcp_text = (
        CLAUDE_MCP_CONFIG_PATH.read_text(encoding="utf-8", errors="replace")
        if CLAUDE_MCP_CONFIG_PATH.is_file()
        else json.dumps(DEFAULT_MCP_CONFIG, indent=2)
    )
    claude_md = (
        CLAUDE_MD_PATH.read_text(encoding="utf-8", errors="replace")
        if CLAUDE_MD_PATH.is_file()
        else DEFAULT_CLAUDE_MD
    )
    return {
        "mcp_json": mcp_text,
        "claude_md": claude_md,
    }


def save_workspace_config(mcp_json: Optional[str] = None, claude_md: Optional[str] = None) -> Dict[str, Any]:
    ensure_claude_workspace()
    if mcp_json is not None:
        # Validate JSON
        parsed = json.loads(mcp_json)
        CLAUDE_MCP_CONFIG_PATH.write_text(
            json.dumps(parsed, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    if claude_md is not None:
        CLAUDE_MD_PATH.write_text(claude_md.strip() + "\n", encoding="utf-8")
    return get_workspace_config()


# ---------------------------------------------------------------------------
# VectorCraft CLI Headless Conversion & Preview Helpers
# ---------------------------------------------------------------------------
def _run_vectorcraft_convert(in_path: Path, out_path: Path) -> Tuple[bool, str]:
    vc_bin = shutil.which("vectorcraft-cli")
    if not vc_bin:
        return False, "vectorcraft-cli o'rnatilmagan"
    try:
        res = subprocess.run(
            [vc_bin, "run", "--in", str(in_path), "--export", str(out_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if res.returncode == 0 and out_path.is_file():
            return True, "OK"
        return False, (res.stderr or res.stdout or f"Exit code {res.returncode}").strip()
    except Exception as exc:
        return False, str(exc)


def _render_pdf_preview_png(pdf_path: Path, png_path: Path, dpi: int = 180) -> bool:
    try:
        doc = fitz.open(str(pdf_path))
        if doc.page_count < 1:
            doc.close()
            return False
        page = doc[0]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        pix.save(str(png_path))
        doc.close()
        return png_path.is_file()
    except Exception as exc:
        logger.warning("PDF preview render xatosi (%s): %s", pdf_path.name, exc)
        return False


def _sanitize_pdf_capheight(pdf_path: Path) -> bool:
    """Ensure every /FontDescriptor in `pdf_path` has /CapHeight so CorelDRAW opens it cleanly."""
    try:
        raw = pdf_path.read_bytes()
        doc = fitz.open("pdf", raw)
        modified = False
        try:
            for xref in range(1, doc.xref_length()):
                try:
                    obj = doc.xref_object(xref, compressed=False)
                    if "/Type /FontDescriptor" in obj and "/CapHeight" not in obj:
                        ascent_type, ascent_val = doc.xref_get_key(xref, "Ascent")
                        cap_h = ascent_val if (ascent_type in ("int", "float") and ascent_val) else "700"
                        doc.xref_set_key(xref, "CapHeight", str(cap_h))
                        modified = True
                except Exception:
                    continue
            if modified:
                pdf_path.write_bytes(doc.tobytes(garbage=3, deflate=True))
                return True
        finally:
            doc.close()
    except Exception:
        pass
    return False


def _ensure_dual_outputs(out_dir: Path, preferred_stem: str) -> List[str]:
    """
    Ensure that for any generated design in `out_dir`, both `.vectorcraft` and `.pdf`
    exist (plus a `*_preview.png` rendered from the PDF).
    """
    notes: List[str] = []
    vc_files = sorted(out_dir.glob("*.vectorcraft"))
    pdf_files = sorted(out_dir.glob("*.pdf"))
    svg_files = sorted(out_dir.glob("*.svg"))

    # 1. If .vectorcraft exists but no .pdf for it, convert .vectorcraft -> .pdf
    for vc_file in vc_files:
        target_pdf = out_dir / f"{vc_file.stem}.pdf"
        if not target_pdf.is_file():
            ok, msg = _run_vectorcraft_convert(vc_file, target_pdf)
            if ok:
                notes.append(f"{vc_file.name} -> {target_pdf.name} eksport qilindi.")
            else:
                notes.append(f"{vc_file.name} dan PDF eksport xatosi: {msg}")

    # Refresh list
    vc_files = sorted(out_dir.glob("*.vectorcraft"))
    pdf_files = sorted(out_dir.glob("*.pdf"))

    # 2. If .svg exists and either .vectorcraft or .pdf is missing, convert via vectorcraft-cli or svglib
    for svg_file in svg_files:
        target_vc = out_dir / f"{svg_file.stem}.vectorcraft"
        target_pdf = out_dir / f"{svg_file.stem}.pdf"
        if not target_vc.is_file():
            ok, _ = _run_vectorcraft_convert(svg_file, target_vc)
            if ok:
                notes.append(f"{svg_file.name} -> {target_vc.name} konvertatsiya qilindi.")
        if not target_pdf.is_file():
            ok, _ = _run_vectorcraft_convert(svg_file, target_pdf)
            if not ok:
                # Fallback SVG -> PDF via svglib + reportlab
                try:
                    from reportlab.graphics import renderPDF
                    from svglib.svglib import svg2rlg

                    drawing = svg2rlg(str(svg_file))
                    if drawing:
                        renderPDF.drawToFile(drawing, str(target_pdf))
                        notes.append(f"{svg_file.name} -> {target_pdf.name} (svglib) yaratildi.")
                except Exception as exc:
                    logger.warning("SVG->PDF fallback xatosi: %s", exc)

    # Refresh list
    vc_files = sorted(out_dir.glob("*.vectorcraft"))
    pdf_files = sorted(out_dir.glob("*.pdf"))

    # 3. If .pdf exists but no .vectorcraft exists for it, convert .pdf -> .vectorcraft
    for pdf_file in pdf_files:
        target_vc = out_dir / f"{pdf_file.stem}.vectorcraft"
        if not target_vc.is_file():
            ok, msg = _run_vectorcraft_convert(pdf_file, target_vc)
            if ok:
                notes.append(f"{pdf_file.name} -> {target_vc.name} yaratildi.")

    # 4. CorelDRAW /CapHeight sanitization + PNG previews for all PDFs
    for pdf_file in sorted(out_dir.glob("*.pdf")):
        _sanitize_pdf_capheight(pdf_file)
        preview_png = out_dir / f"{pdf_file.stem}_preview.png"
        if not preview_png.is_file():
            _render_pdf_preview_png(pdf_file, preview_png)

    return notes


def _collect_job_outputs_payload(job_id: str, out_dir: Path) -> Dict[str, Any]:
    output_files: List[Dict[str, Any]] = []
    vectorcraft_file: Optional[str] = None
    pdf_file: Optional[str] = None
    preview_file: Optional[str] = None
    svg_file: Optional[str] = None

    all_files = sorted([p for p in out_dir.iterdir() if p.is_file()], key=lambda x: x.name)

    for p in all_files:
        ext = p.suffix.lower()
        if ext == ".zip":
            continue
        if p.name.endswith("_preview.png"):
            if not preview_file:
                preview_file = p.name
            continue

        item_preview: Optional[str] = None
        candidate_prev = out_dir / f"{p.stem}_preview.png"
        if candidate_prev.is_file():
            item_preview = candidate_prev.name
        elif ext == ".png":
            item_preview = p.name

        if ext == ".vectorcraft" and not vectorcraft_file:
            vectorcraft_file = p.name
        elif ext == ".pdf" and not pdf_file:
            pdf_file = p.name
            if not preview_file and item_preview:
                preview_file = item_preview
        elif ext == ".svg" and not svg_file:
            svg_file = p.name

        output_files.append(
            {
                "filename": p.name,
                "ext": ext,
                "size_kb": round(p.stat().st_size / 1024.0, 1),
                "preview_file": item_preview,
            }
        )

    zip_name: Optional[str] = None
    if len(output_files) > 1:
        zip_path = bundle_job_outputs_zip(job_id, [f["filename"] for f in output_files])
        zip_name = zip_path.name

    pdf_files_list = [f["filename"] for f in output_files if f["ext"] == ".pdf"]

    return {
        "output_files": output_files,
        "vectorcraft_file": vectorcraft_file,
        "pdf_file": pdf_file,
        "pdf_files": pdf_files_list,
        "svg_file": svg_file,
        "preview_file": preview_file,
        "zip_file": zip_name,
    }


# ---------------------------------------------------------------------------
# AI Design Generation via Claude Code CLI + VectorCraft MCP
# ---------------------------------------------------------------------------
AI_DESIGN_TIMEOUT_SEC = int(os.environ.get("AI_DESIGN_TIMEOUT_SEC", "600"))
_RUN_LOG_LIMIT = 5000
_RUN_RETENTION_SEC = 3600


class GenerationCancelled(RuntimeError):
    """Raised when the user stops an AI design generation."""


class GenerationRun:
    """In-memory state of one AI design generation: live logs, process handle, result."""

    def __init__(self) -> None:
        import uuid

        self.run_id = uuid.uuid4().hex[:12]
        self.created_at = time.time()
        self.finished_at: Optional[float] = None
        self.status = "running"  # running | done | error | cancelled
        self.job_id: Optional[str] = None
        self.result: Optional[Dict[str, Any]] = None
        self.error: Optional[str] = None
        self.telegram_delivery_id: Optional[str] = None
        self.proc: Optional[subprocess.Popen] = None
        self.cancel_event = threading.Event()
        self._logs: List[Dict[str, Any]] = []
        self._dropped = 0  # number of oldest log entries discarded (keeps seq stable)
        self._lock = threading.Lock()

    def log(self, text: str, kind: str = "info") -> None:
        text = _strip_ansi(str(text)).rstrip()
        if not text:
            return
        with self._lock:
            seq = self._dropped + len(self._logs)
            self._logs.append({"seq": seq, "t": round(time.time() - self.created_at, 1), "kind": kind, "text": text})
            if len(self._logs) > _RUN_LOG_LIMIT:
                overflow = len(self._logs) - _RUN_LOG_LIMIT
                del self._logs[:overflow]
                self._dropped += overflow

    def snapshot(self, since: int = 0) -> Dict[str, Any]:
        with self._lock:
            start = max(0, since - self._dropped)
            logs = self._logs[start:]
            next_seq = self._dropped + len(self._logs)
        return {
            "run_id": self.run_id,
            "status": self.status,
            "job_id": self.job_id,
            "elapsed_sec": round((self.finished_at or time.time()) - self.created_at, 1),
            "logs": logs,
            "next": next_seq,
            "result": self.result,
            "error": self.error,
            "telegram_delivery_id": self.telegram_delivery_id,
        }

    def cancel(self) -> None:
        self.cancel_event.set()
        _kill_process_tree(self.proc)


_RUNS: Dict[str, GenerationRun] = {}
_RUNS_LOCK = threading.Lock()


def _kill_process_tree(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=15,
            )
        else:
            import signal

            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception as e:  # pragma: no cover - best effort
        logger.warning("Claude jarayonini to'xtatishda xato: %s", e)
        try:
            proc.kill()
        except Exception:
            pass


def _short(value: Any, limit: int = 300) -> str:
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except Exception:
            value = str(value)
    value = value.replace("\r", "")
    return value if len(value) <= limit else value[:limit] + "…"


def _tool_result_text(content: Any) -> str:
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, dict):
                if c.get("type") == "text":
                    parts.append(str(c.get("text", "")))
                elif c.get("type") == "image":
                    parts.append("[rasm]")
            else:
                parts.append(str(c))
        return "\n".join(parts)
    return str(content or "")


def _run_claude_streaming(cmd: List[str], env: Dict[str, str], run: GenerationRun) -> Dict[str, Any]:
    """Run `claude -p --output-format stream-json`, pushing human-readable events to run.log()."""
    out: Dict[str, Any] = {
        "returncode": -1,
        "cancelled": False,
        "timed_out": False,
        "is_error": False,
        "result_text": "",
        "last_text": "",
        "cost_usd": None,
        "num_turns": None,
        "session_id": None,
        "raw_lines": [],
    }

    popen_kwargs: Dict[str, Any] = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    if run.cancel_event.is_set():
        out["cancelled"] = True
        return out

    proc = subprocess.Popen(
        cmd,
        cwd=str(CLAUDE_WORKSPACE_DIR),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **popen_kwargs,
    )
    run.proc = proc
    if run.cancel_event.is_set():  # cancelled while starting
        _kill_process_tree(proc)

    def handle_event(obj: Dict[str, Any]) -> None:
        etype = obj.get("type")
        if obj.get("session_id"):
            out["session_id"] = obj["session_id"]
        if etype == "system" and obj.get("subtype") == "init":
            servers = obj.get("mcp_servers") or []
            srv = ", ".join(f"{s.get('name')} ({s.get('status')})" for s in servers if isinstance(s, dict))
            run.log(f"Sessiya boshlandi. Model: {obj.get('model', '?')}" + (f" | MCP: {srv}" if srv else ""), kind="info")
        elif etype == "assistant":
            for block in (obj.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text", "").strip():
                    out["last_text"] = block["text"]
                    run.log(_short(block["text"], 4000), kind="assistant")
                elif block.get("type") == "tool_use":
                    name = str(block.get("name", "tool")).replace("mcp__vectorcraft__", "vectorcraft.")
                    run.log(f"{name} {_short(block.get('input', {}), 400)}", kind="tool")
                elif block.get("type") == "thinking" and block.get("thinking", "").strip():
                    run.log(_short(block["thinking"], 1500), kind="thinking")
        elif etype == "user":
            for block in (obj.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    text = _tool_result_text(block.get("content")).strip() or "(bo'sh natija)"
                    run.log(_short(text, 600), kind="error" if block.get("is_error") else "tool_result")
        elif etype == "result":
            out["result_text"] = str(obj.get("result") or "")
            out["cost_usd"] = obj.get("total_cost_usd") or obj.get("cost_usd")
            out["num_turns"] = obj.get("num_turns")
            out["is_error"] = bool(obj.get("is_error")) or obj.get("subtype") not in (None, "success")
            run.log(
                f"Claude yakunladi ({obj.get('subtype', 'result')}), qadamlar: {out['num_turns']}",
                kind="error" if out["is_error"] else "info",
            )

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            if line.startswith("{"):
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        handle_event(obj)
                        continue
                except Exception:
                    pass
            out["raw_lines"].append(line)
            run.log(line, kind="raw")

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    deadline = time.time() + AI_DESIGN_TIMEOUT_SEC
    while proc.poll() is None:
        if run.cancel_event.is_set():
            out["cancelled"] = True
            _kill_process_tree(proc)
            break
        if time.time() > deadline:
            out["timed_out"] = True
            run.log(f"Vaqt tugadi ({AI_DESIGN_TIMEOUT_SEC} s), jarayon to'xtatilmoqda...", kind="error")
            _kill_process_tree(proc)
            break
        time.sleep(0.3)

    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    t.join(timeout=5)
    out["returncode"] = proc.returncode if proc.returncode is not None else -1
    if run.cancel_event.is_set():
        out["cancelled"] = True
    run.proc = None
    return out


def _cleanup_old_runs() -> None:
    now = time.time()
    with _RUNS_LOCK:
        for rid in [r for r, v in _RUNS.items() if v.finished_at and now - v.finished_at > _RUN_RETENTION_SEC]:
            _RUNS.pop(rid, None)


def start_ai_design_run(
    job_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    notify_telegram_chat_id: Optional[int] = None,
    notify_note: str = "",
    **kwargs: Any,
) -> Dict[str, Any]:
    """Start a design job (new by default) in a background thread and return its run_id."""
    if notify_telegram_chat_id is not None and not is_valid_recipient(notify_telegram_chat_id):
        raise ValueError(
            "Tanlangan Telegram qabul qiluvchi topilmadi. Avval botga /start yuboring."
        )
    _cleanup_old_runs()
    run = GenerationRun()
    with _RUNS_LOCK:
        _RUNS[run.run_id] = run

    def worker() -> None:
        try:
            run.result = (job_fn or run_ai_design_job)(run=run, **kwargs)
            run.job_id = str((run.result or {}).get("job_id") or "") or None
            run.status = "done"
            if notify_telegram_chat_id is not None and run.job_id:
                try:
                    delivery = enqueue_job_delivery(
                        run.job_id,
                        notify_telegram_chat_id,
                        note=notify_note,
                        source="web_async",
                        title="AI Dizayn",
                    )
                    run.telegram_delivery_id = delivery["delivery_id"]
                    run.log("Natija Telegram botga yuborish navbatiga qo'yildi.", kind="success")
                except Exception as tg_exc:
                    run.log(f"Telegram yuborishda ogohlantirish: {tg_exc}", kind="error")
        except GenerationCancelled as e:
            run.status = "cancelled"
            run.error = str(e)
        except Exception as e:
            run.status = "cancelled" if run.cancel_event.is_set() else "error"
            run.error = str(e)
            run.log(str(e), kind="error")
            if run.status == "error" and notify_telegram_chat_id is not None:
                enqueue_error_notice(
                    notify_telegram_chat_id,
                    title="AI Dizayn",
                    error=str(e),
                    note=notify_note,
                    source="web_async",
                )
        finally:
            run.finished_at = time.time()

    threading.Thread(target=worker, daemon=True, name=f"ai-design-{run.run_id}").start()
    return {"run_id": run.run_id, "status": run.status}


def get_ai_design_run(run_id: str, since: int = 0) -> Dict[str, Any]:
    run = _RUNS.get(run_id)
    if not run:
        raise KeyError("Generatsiya topilmadi (server qayta ishga tushgan bo'lishi mumkin).")
    return run.snapshot(since)


def cancel_ai_design_run(run_id: str) -> Dict[str, Any]:
    run = _RUNS.get(run_id)
    if not run:
        raise KeyError("Generatsiya topilmadi.")
    if run.status == "running":
        run.log("To'xtatish so'rovi yuborildi...", kind="info")
        run.cancel()
    return {"run_id": run.run_id, "status": run.status}


def _build_design_cmd(
    claude_bin: str, prompt: str, model: Optional[str] = None, resume: Optional[str] = None
) -> List[str]:
    cmd = [
        claude_bin,
        "-p",
        prompt,
        "--mcp-config",
        str(CLAUDE_MCP_CONFIG_PATH),
        "--allowedTools",
        "mcp__vectorcraft__*,Read,Write,Edit,Glob,Grep,Bash,Skill",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if resume:
        cmd.extend(["--resume", resume, "--fork-session"])
    if model and model.strip():
        cmd.extend(["--model", model.strip()])
    return cmd


def run_ai_design_job(
    prompt: str,
    skill_slugs: Optional[List[str]] = None,
    asset_names: Optional[List[str]] = None,
    width_mm: Optional[float] = None,
    height_mm: Optional[float] = None,
    output_basename: str = "design",
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    source_job_id: Optional[str] = None,
    source_filename: Optional[str] = None,
    model: Optional[str] = None,
    auto_route_skills: bool = True,
    run: Optional["GenerationRun"] = None,
) -> Dict[str, Any]:
    """
    Execute Claude Code headlessly with VectorCraft MCP and workspace Skills/Assets
    to generate `.vectorcraft` and `.pdf` design files.
    """
    if run is None:
        run = GenerationRun()
    run.log("Ish joyi tayyorlanmoqda...", kind="info")
    ensure_claude_workspace()
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("Dizayn topshirig'ini (prompt) kiriting.")

    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError(
            "Serverda Claude Code CLI ('claude') o'rnatilmagan. Docker obrazni qayta yig'ing (rebuild) yoki 'claude' o'rnatilganligini tekshiring."
        )

    job_id, job_dir = create_job("vcraft")
    in_dir = job_dir / "inputs"
    out_dir = job_dir / "outputs"
    qa_dir = (job_dir / "qa").resolve()

    safe_stem = _slugify(Path(output_basename).stem or "design")

    saved_inputs: List[Path] = []
    if uploaded_files:
        for fname, fbytes in uploaded_files:
            safe_in = Path(fname).name
            if safe_in and fbytes:
                p = in_dir / safe_in
                p.write_bytes(fbytes)
                saved_inputs.append(p)

    if source_job_id and source_filename:
        src_path = get_job_output_file(source_job_id, source_filename)
        copied_src = in_dir / src_path.name
        shutil.copy2(src_path, copied_src)
        saved_inputs.append(copied_src)

    target_vc_path = (out_dir / f"{safe_stem}.vectorcraft").resolve()
    target_pdf_path = (out_dir / f"{safe_stem}.pdf").resolve()

    # Smart Skill Router — activate only relevant skills for this job mode
    routing = route_skills_for_job(
        prompt=clean_prompt,
        input_filenames=[p.name for p in saved_inputs],
        width_mm=width_mm,
        height_mm=height_mm,
        requested_skills=skill_slugs,
        auto_route=auto_route_skills,
    )
    active_skills: List[str] = routing["skills"]
    route_mode: str = routing["mode"]
    run.log(
        f"Smart Router: rejim={route_mode} | faol skillar: {', '.join(active_skills) or 'yo‘q'}",
        kind="info",
    )

    # Build instructions for Claude Code
    prompt_sections: List[str] = [
        "Siz PrintGoo platformasida bosmaga tayyor CMYK vektor dizaynlar yaratuvchi AI bosh dizaynersiz.",
        f"\n## Foydalanuvchi Topshirig'i:\n{clean_prompt}",
    ]

    pdf_inputs = [p for p in saved_inputs if p.suffix.lower() == ".pdf"]
    has_pdf_input = len(pdf_inputs) > 0
    is_multi_pdf_batch = len(pdf_inputs) > 1
    is_pdf_vectorize_mode = route_mode == "pdf_vectorize"

    batch_pdf_mappings: List[Tuple[Path, Path]] = []
    if is_multi_pdf_batch:
        used_names: set[str] = set()
        for idx_p, inp in enumerate(pdf_inputs, start=1):
            raw_stem = re.sub(r"^\d+_", "", inp.stem) or inp.stem
            pdf_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_stem).strip("_") or f"file_{idx_p}"
            cand = f"{pdf_stem}_vector.pdf"
            n = 2
            while cand.lower() in used_names:
                cand = f"{pdf_stem}_{n}_vector.pdf"
                n += 1
            used_names.add(cand.lower())
            batch_pdf_mappings.append((inp.resolve(), (out_dir / cand).resolve()))

    if width_mm and height_mm and width_mm > 0 and height_mm > 0:
        w_pt = round(width_mm * PT_PER_MM, 4)
        h_pt = round(height_mm * PT_PER_MM, 4)
        prompt_sections.append(
            f"\n## Aniq Dizayn O'lchami (CMYK):\n"
            f"- Kenglik (Width): **{width_mm} mm** (`{w_pt} pt`)\n"
            f"- Balandlik (Height): **{height_mm} mm** (`{h_pt} pt`)\n"
            f"VectorCraft'da yangi hujjat yaratishda `run_command` -> `file.new` ga "
            f"`{{\"width\": \"{width_mm:g} mm\", \"height\": \"{height_mm:g} mm\", \"units\": \"Millimeters\", \"colorMode\": \"cmyk\", \"rasterEffectsPpi\": 300}}` "
            f"(yoki pt qiymatlari `{w_pt}` × `{h_pt}` + `\"colorMode\": \"cmyk\"`) bering."
        )
    elif has_pdf_input:
        prompt_sections.append(
            "\n## Asl PDF O'lchami va Sahifalarini Saqlash (MAJBURIY):\n"
            "Foydalanuvchi maxsus kenglik/balandlik kiritmagan va `.pdf` fayl biriktirgan.\n"
            "Har bir kiruvchi PDF ning **aniq asl sahifa sonini, MediaBox/CropBox o'lchamini va elementlar joylashuvini** 100% saqlab qoling (`pdf-vector-rebuilder` skillidagi `inspect_pdf.py` va `verify_pdf.py` dan foydalaning)."
        )

    if active_skills:
        skill_paths = []
        for slug in active_skills:
            sp = (CLAUDE_SKILLS_DIR / Path(slug).name / "SKILL.md").resolve()
            if sp.is_file():
                skill_paths.append(f"- `{sp}` (Skill: `{slug}`)")
        if skill_paths:
            prompt_sections.append(
                f"\n## Foydalanish Shart Bo'lgan Maxsus Skillar (Rejim: `{route_mode}`):\n"
                "Ishni boshlashdan oldin quyidagi Skill fayllarini `Read` orqali o'qing va ulardagi qoidalarga amal qiling:\n"
                + "\n".join(skill_paths)
            )

    if not is_pdf_vectorize_mode:
        prompt_sections.append(
            "\n## Mavjud Poligrafiya Shriftlari:\n" + get_prompt_fonts_summary()
        )

    if asset_names:
        asset_paths = []
        for aname in asset_names:
            ap = (CLAUDE_ASSETS_DIR / Path(aname).name).resolve()
            if ap.is_file():
                asset_paths.append(f"- `{ap}`")
        if asset_paths:
            prompt_sections.append(
                "\n## Serverdagi Tanlangan Foydali Fayllar (Assets):\n"
                + "\n".join(asset_paths)
            )

    if saved_inputs:
        in_lines = [f"- `{p.resolve()}`" for p in saved_inputs]
        prompt_sections.append(
            "\n## Foydalanuvchi Yuklagan Kiruvchi (Input) Fayllar:\n"
            "- Agar kiruvchi fayl rasm (`.jpg`, `.jpeg`, `.png`, `.webp`) bo'lsa, uni avval `Read` tool orqali ko'rib, barcha matn, rang, shakl va joylashuvini tahlil qiling.\n"
            "- Agar kiruvchi fayl `.pdf` bo'lsa va uni tahlil qilib to'liq vektorga o'tkazish / qayta yig'ish kerak bo'lsa, **`pdf-vector-rebuilder`** skilli bo'yicha `inspect_pdf.py` -> in-place PyMuPDF CMYK K100 vektor almashtirish -> `verify_pdf.py` ketma-ketligini bajaring.\n"
            "- Agar kiruvchi fayl `.vectorcraft` yoki `.svg` bo'lsa, uni VectorCraft MCP `open_file` orqali ochib tahrirlashingiz mumkin:\n"
            + "\n".join(in_lines)
        )

    render_audit_script = (CLAUDE_SKILLS_DIR / "vectorcraft-master" / "scripts" / "render_audit.py").resolve()
    dim_flags = (
        f" --width-mm {width_mm:g} --height-mm {height_mm:g}"
        if (width_mm and height_mm and width_mm > 0 and height_mm > 0)
        else ""
    )

    if is_multi_pdf_batch:
        mapping_lines = [f"  - `{inp}` -> `{outp}`" for inp, outp in batch_pdf_mappings]
        prompt_sections.append(
            f"\n## MAJBURIY CHIQISH FAYLLARI — KO'P FAYLLI BATCH REJIMI ({len(batch_pdf_mappings)} ta PDF):\n"
            f"Foydalanuvchi **{len(batch_pdf_mappings)} ta PDF fayl** yuklagan. Har birini **alohida-alohida** 100% CMYK K100 vektorli PDF qilib, quyidagi mos manzillarga saqlang (fayllarni bittaga birlashtirmang):\n"
            + "\n".join(mapping_lines)
            + f"\n- **Konsistensiya qoidasi:** Agar fayllar bir xil brend/kolleksiyaga tegishli bo'lsa, umumiy logotipni **BIR MARTA** trace qiling (`trace_raster.py --mode auto`) va barcha PDF larda aynan bir xil `ginetex` SVG belgilar, CMYK K100 rang va `ean13_k100.py` uslubidan foydalaning.\n"
            f"- Har bir chiqish PDF ni `verify_pdf.py` bilan tekshiring (`0` ta rastr, asl sahifa soni va o'lchami aniq) va `compare_page_001.png` ni `Read` bilan ko'zdan kechiring.\n"
            f"- Barcha yakuniy fayllar `{out_dir.resolve()}` papkasi ichida bo'lishi shart. Yakunda har bir fayl bo'yicha o'zbek tilida qisqa hisobot yozing."
        )
    elif is_pdf_vectorize_mode:
        prompt_sections.append(
            f"\n## MAJBURIY CHIQISH FAYLLARI (Outputs):\n"
            f"- `pdf-vector-rebuilder` (PyMuPDF in-place / programmatik vektor yig'ish) orqali 100% vektorli yakuniy PDF faylni to'g'ridan-to'g'ri `{target_pdf_path}` manziliga saqlang (backend preview va `.vectorcraft` nusxasini avtomatik tayyorlaydi).\n"
            f"- `verify_pdf.py` ni yurgizing va `compare_page_001.png` ni `Read` bilan ko'zdan kechiring.\n"
            f"Barcha yakuniy fayllar `{out_dir.resolve()}` papkasi ichida bo'lishi shart. Yakunda bajargan ishlaringiz va `verify_pdf.py` natijasi haqida o'zbek tilida qisqa hisobot yozing."
        )
    else:
        prompt_sections.append(
            f"\n## MAJBURIY CHIQISH FAYLLARI VA VIZUAL QA (Visual Self-Critique Gate):\n"
            f"1. Dizaynni VectorCraft MCP orqali quyidagi IKKALA manzilga saqlang:\n"
            f"   - VectorCraft tahrirlanadigan fayli: `{target_vc_path}` (`save_file` -> `{{\"path\": \"{target_vc_path}\", \"preview\": true}}`)\n"
            f"   - Bosma PDF fayli: `{target_pdf_path}` (`export` -> `{{\"path\": \"{target_pdf_path}\", \"format\": \"pdf\"}}`)\n"
            f"2. **DARHOL yakunlamang!** Quyidagi deterministik QA + 240 DPI render skriptini `Bash` orqali ishga tushiring:\n"
            f"   ```bash\n"
            f"   python \"{render_audit_script}\" \"{target_pdf_path}\" --out \"{qa_dir}\"{dim_flags} --safe-mm 2.5\n"
            f"   ```\n"
            f"3. Hosil bo'lgan `{qa_dir / 'page_001_clean.png'}` va `{qa_dir / 'page_001_qa_grid.png'}` rasmlarini **`Read` tool bilan ochib KO'Z BILAN TEKSHIRING**:\n"
            f"   - Matnlar artboarddan chiqib ketmaganmi, safe-margin (ko'k chiziq) ichidami, bir-biriga tegmayaptimi?\n"
            f"   - Barcha Lotin/Kirill (`O'`, `G'`, `Ў`, `Қ`, `Ғ`, `Ҳ`) harflari to'g'ri chiqqanmi?\n"
            f"   - Kompozitsiya, balans, kontrast, shrift ierarxiyasi va SVG simvollar professional ko'rinishdami?\n"
            f"   - `qa_report.json` da `passed: true` va RGB/Rich Black muammolari yo'qmi?\n"
            f"4. Agar bitta ham kamchilik aniqlansa, VectorCraft'da tuzating, `.vectorcraft` va `.pdf` ni qayta saqlang, `render_audit.py` ni qayta yurgizing va yakuniy `page_001_clean.png` ni `Read` bilan tasdiqlang.\n"
            f"Barcha yakuniy fayllar `{out_dir.resolve()}` papkasi ichida bo'lishi shart. Yakunda dizayn va QA tekshiruvi haqida o'zbek tilida qisqa hisobot yozing."
        )

    full_prompt = "\n".join(prompt_sections)

    cmd = _build_design_cmd(claude_bin, full_prompt, model)

    started_at = time.time()
    env = _build_claude_env()
    run.job_id = job_id
    run.log(f"Job yaratildi: {job_id}. Claude Code ishga tushirilmoqda...", kind="info")

    stream = _run_claude_streaming(cmd, env, run)
    duration_sec = round(time.time() - started_at, 1)

    if stream["cancelled"]:
        run.log("Generatsiya foydalanuvchi tomonidan to'xtatildi.", kind="error")
        raise GenerationCancelled("Generatsiya to'xtatildi.")
    if stream["timed_out"]:
        raise RuntimeError(f"Claude Code javob kutish vaqti ({AI_DESIGN_TIMEOUT_SEC} soniya) tugadi.")

    assistant_reply = stream["result_text"] or stream["last_text"]
    cost_usd: Optional[float] = stream["cost_usd"]
    num_turns: Optional[int] = stream["num_turns"]
    is_error = stream["returncode"] != 0 or stream["is_error"]
    raw_stderr = "\n".join(stream["raw_lines"][-40:])

    if not assistant_reply and raw_stderr:
        assistant_reply = _strip_ansi(raw_stderr)

    run.log("Chiqish fayllari tekshirilmoqda (.vectorcraft + .pdf)...", kind="info")

    # Ensure both .vectorcraft and .pdf outputs exist if any design file was produced
    conversion_notes = _ensure_dual_outputs(out_dir, safe_stem)
    outputs_payload = _collect_job_outputs_payload(job_id, out_dir)

    if is_error and not outputs_payload["output_files"]:
        err_msg = assistant_reply or raw_stderr or f"Claude Code xatolik bilan yakunlandi (kod {stream['returncode']})."
        if "not logged in" in err_msg.lower() or "authentication" in err_msg.lower() or "oauth" in err_msg.lower():
            err_msg += "\n\nIltimos, 'Skills & Claude Sozlamalari' bo'limidan Claude obunangizga login qiling."
        raise RuntimeError(err_msg)

    meta = {
        "job_id": job_id,
        "tool": "vcraft",
        "created_at": time.time(),
        "prompt": clean_prompt,
        "skill_slugs": active_skills,
        "routing": routing,
        "asset_names": asset_names or [],
        "width_mm": width_mm,
        "height_mm": height_mm,
        "duration_sec": duration_sec,
        "assistant_reply": assistant_reply,
        "claude_session_id": stream["session_id"],
        "conversion_notes": conversion_notes,
        "outputs": [f["filename"] for f in outputs_payload["output_files"]],
    }
    save_job_meta(job_id, meta)
    run.log(
        f"Tayyor! {len(outputs_payload['output_files'])} ta fayl, {duration_sec} s"
        + (f", ${cost_usd:.4f}" if isinstance(cost_usd, (int, float)) else ""),
        kind="success",
    )

    return {
        "job_id": job_id,
        "assistant_reply": assistant_reply,
        "duration_sec": duration_sec,
        "cost_usd": cost_usd,
        "num_turns": num_turns,
        "conversion_notes": conversion_notes,
        "routing": routing,
        "width_mm": width_mm,
        "height_mm": height_mm,
        **outputs_payload,
    }


def _carry_forward_outputs(previous_dir: Path, out_dir: Path) -> List[str]:
    """Copy over every previous design (by file stem) that this revision did not rewrite."""
    rewritten = {p.stem.lower() for p in out_dir.iterdir() if p.is_file()}
    carried: List[str] = []
    for p in sorted(previous_dir.iterdir()):
        if p.is_file() and p.stem.lower().removesuffix("_preview") not in rewritten:
            shutil.copy2(p, out_dir / p.name)
            carried.append(p.name)
    return carried


def run_ai_design_refine(
    parent_job_id: str,
    prompt: str,
    uploaded_files: Optional[List[Tuple[str, bytes]]] = None,
    model: Optional[str] = None,
    run: Optional["GenerationRun"] = None,
) -> Dict[str, Any]:
    """
    Apply a follow-up change to a finished design job. The Claude Code session is resumed
    (forked, so any earlier version can be refined again) and the result is saved as a new job.
    """
    if run is None:
        run = GenerationRun()
    ensure_claude_workspace()
    clean_prompt = prompt.strip()
    if not clean_prompt:
        raise ValueError("Qanday o'zgartirish kerakligini yozing.")

    parent_dir = get_job_dir(parent_job_id)
    parent = load_job_meta(parent_job_id)
    if parent.get("tool") != "vcraft" or not parent.get("outputs"):
        raise ValueError("Bu job AI dizayn natijasi emas, uni davom ettirib bo'lmaydi.")

    claude_bin = shutil.which("claude")
    if not claude_bin:
        raise RuntimeError("Serverda Claude Code CLI ('claude') o'rnatilmagan.")

    job_id, job_dir = create_job("vcraft")
    in_dir = job_dir / "inputs"
    out_dir = (job_dir / "outputs").resolve()
    qa_dir = (job_dir / "qa").resolve()
    previous_dir = (in_dir / "previous").resolve()
    previous_dir.mkdir(parents=True, exist_ok=True)

    # Copy the sources into the new job so they outlive the parent's TTL cleanup
    for name in parent["outputs"]:
        src = parent_dir / "outputs" / Path(name).name
        if src.is_file():
            shutil.copy2(src, previous_dir / src.name)
    previous_files = sorted(p for p in previous_dir.iterdir() if p.is_file())
    if not previous_files:
        raise ValueError("Oldingi natija fayllari topilmadi (muddati o'tgan bo'lishi mumkin).")

    attachments: List[Path] = []
    for fname, fbytes in uploaded_files or []:
        safe_in = Path(fname).name
        if safe_in and fbytes:
            path = in_dir / safe_in
            path.write_bytes(fbytes)
            attachments.append(path.resolve())

    routing = parent.get("routing") or {}
    width_mm = parent.get("width_mm")
    height_mm = parent.get("height_mm")
    skills: List[str] = parent.get("skill_slugs") or []
    stem = Path(parent["outputs"][0]).stem

    sections = [
        "## Tuzatish so'rovi (oldingi dizaynning davomi)",
        clean_prompt,
        "\n## Oldingi natija fayllari (manba — ustidan yozmang)",
        "\n".join(f"- `{p}`" for p in previous_files),
        "\n## Qoidalar",
        "- Dizaynni noldan qayta yaratmang: oldingi faylni oching va FAQAT so'ralgan o'zgarishlarni kiriting.",
        f"- O'zgargan fayllarni AYNAN SHU nomlar bilan yangi `{out_dir}` papkasiga saqlang. "
        "Avval ko'rsatilgan chiqish manzillari endi amal qilmaydi.",
        "- O'zgarmagan fayllarni qayta saqlash shart emas, ularni backend o'zi ko'chiradi.",
    ]
    if attachments:
        sections.append(
            "\n## Qo'shimcha biriktirilgan fayllar (rasm bo'lsa `Read` bilan ko'ring)\n"
            + "\n".join(f"- `{p}`" for p in attachments)
        )
    if routing.get("mode") == "pdf_vectorize":
        sections.append(
            "\n## Tekshiruv\n- PDF ni joyida (PyMuPDF) tahrirlang, so'ng `verify_pdf.py` ni yurgizib, natija rasmini `Read` bilan ko'ring."
        )
    else:
        audit = (CLAUDE_SKILLS_DIR / "vectorcraft-master" / "scripts" / "render_audit.py").resolve()
        dims = f" --width-mm {width_mm:g} --height-mm {height_mm:g}" if width_mm and height_mm else ""
        sections.append(
            "\n## Tekshiruv\n- `.vectorcraft` va `.pdf` ni saqlang, so'ng quyidagini yurgizing va render rasmini `Read` bilan ko'ring:\n"
            f"  `python \"{audit}\" \"{out_dir / (stem + '.pdf')}\" --out \"{qa_dir}\"{dims} --safe-mm 2.5`"
        )
    sections.append("\nYakunda nimani o'zgartirganingizni o'zbek tilida qisqa yozing.")
    follow_up = "\n".join(sections)

    # Used when the old session cannot be resumed: hand Claude the context it would have had
    context = [
        "Siz PrintGoo platformasida bosmaga tayyor CMYK vektor dizaynlar yaratuvchi AI bosh dizaynersiz.",
        f"\n## Asl topshiriq\n{parent.get('prompt', '')}",
        f"\n## Oldingi hisobot\n{parent.get('assistant_reply', '')}",
    ]
    skill_paths = [(CLAUDE_SKILLS_DIR / Path(s).name / "SKILL.md").resolve() for s in skills]
    skill_lines = [f"- `{p}`" for p in skill_paths if p.is_file()]
    if skill_lines:
        context.append("\n## Avval o'qiladigan skillar\n" + "\n".join(skill_lines))
    fresh_prompt = "\n".join(context) + "\n\n" + follow_up

    env = _build_claude_env()
    run.job_id = job_id
    started_at = time.time()
    session_id = parent.get("claude_session_id")
    if session_id:
        run.log("Oldingi Claude sessiyasi davom ettirilmoqda...", kind="info")
        cmd = _build_design_cmd(claude_bin, follow_up, model, resume=session_id)
        stream = _run_claude_streaming(cmd, env, run)
        # Failed before the model said anything: the session is gone or unreadable
        resume_failed = (
            (stream["returncode"] != 0 or stream["is_error"])
            and not stream["last_text"]
            and not stream["cancelled"]
            and not stream["timed_out"]
            and not any(out_dir.iterdir())
        )
    if not session_id or resume_failed:
        run.log("Oldingi sessiya topilmadi, kontekst bilan yangi sessiya ochilmoqda...", kind="info")
        stream = _run_claude_streaming(_build_design_cmd(claude_bin, fresh_prompt, model), env, run)
    duration_sec = round(time.time() - started_at, 1)

    if stream["cancelled"]:
        run.log("Generatsiya foydalanuvchi tomonidan to'xtatildi.", kind="error")
        raise GenerationCancelled("Generatsiya to'xtatildi.")
    if stream["timed_out"]:
        raise RuntimeError(f"Claude Code javob kutish vaqti ({AI_DESIGN_TIMEOUT_SEC} soniya) tugadi.")

    raw_tail = _strip_ansi("\n".join(stream["raw_lines"][-40:]))
    assistant_reply = stream["result_text"] or stream["last_text"] or raw_tail
    changed = any(out_dir.iterdir())
    if (stream["returncode"] != 0 or stream["is_error"]) and not changed:
        raise RuntimeError(assistant_reply or f"Claude Code xatolik bilan yakunlandi (kod {stream['returncode']}).")

    conversion_notes = _ensure_dual_outputs(out_dir, stem)
    _carry_forward_outputs(previous_dir, out_dir)
    if not changed:
        conversion_notes.append("Fayllar o'zgarmadi: Claude faqat javob qaytardi.")
    outputs_payload = _collect_job_outputs_payload(job_id, out_dir)

    save_job_meta(
        job_id,
        {
            **parent,
            "job_id": job_id,
            "parent_job_id": parent_job_id,
            "created_at": time.time(),
            "prompt": f"{parent.get('prompt', '')}\n\nTuzatish: {clean_prompt}",
            "duration_sec": duration_sec,
            "assistant_reply": assistant_reply,
            "claude_session_id": stream["session_id"],
            "conversion_notes": conversion_notes,
            "outputs": [f["filename"] for f in outputs_payload["output_files"]],
        },
    )
    run.log(f"Tayyor! Yangi versiya: {job_id}, {duration_sec} s", kind="success")

    return {
        "job_id": job_id,
        "assistant_reply": assistant_reply,
        "duration_sec": duration_sec,
        "cost_usd": stream["cost_usd"],
        "num_turns": stream["num_turns"],
        "conversion_notes": conversion_notes,
        "routing": routing or None,
        "width_mm": width_mm,
        "height_mm": height_mm,
        **outputs_payload,
    }


def export_vectorcraft_document(
    filename: str,
    raw_bytes: bytes,
    save_to_assets: bool = False,
) -> Dict[str, Any]:
    """
    Take a `.vectorcraft` (or `.svg` / `.pdf`) file from the in-browser VectorCraft Web Editor
    or user upload, create a PrintHub job, and produce both `.vectorcraft` and `.pdf` outputs
    so the user can download them or send the PDF directly to Val Montaji / Varaq Montaji.
    """
    ensure_claude_workspace()
    safe_name = Path(filename).name or "editor_design.vectorcraft"
    stem = _slugify(Path(safe_name).stem or "editor_design")
    ext = Path(safe_name).suffix.lower() or ".vectorcraft"

    job_id, job_dir = create_job("vcraft_editor")
    out_dir = job_dir / "outputs"

    primary_path = out_dir / f"{stem}{ext}"
    primary_path.write_bytes(raw_bytes)

    if save_to_assets:
        save_asset(primary_path.name, raw_bytes)

    conversion_notes = _ensure_dual_outputs(out_dir, stem)
    outputs_payload = _collect_job_outputs_payload(job_id, out_dir)

    save_job_meta(
        job_id,
        {
            "job_id": job_id,
            "tool": "vcraft_editor",
            "created_at": time.time(),
            "outputs": [f["filename"] for f in outputs_payload["output_files"]],
        },
    )

    return {
        "job_id": job_id,
        "conversion_notes": conversion_notes,
        "saved_to_assets": save_to_assets,
        **outputs_payload,
    }


def save_job_file_to_assets(job_id: str, filename: str) -> Dict[str, Any]:
    """Copy a generated `.vectorcraft` or `.pdf` file from a job into persistent Server Assets."""
    path = get_job_output_file(job_id, filename)
    return save_asset(path.name, path.read_bytes())


VECTORCRAFT_WEB_RELEASE_URL = (
    "https://github.com/storytold/vectorcraft/releases/download/v0.24.1/vectorcraft-web-0.24.1.zip"
)


def install_vectorcraft_web_bundle() -> Dict[str, Any]:
    """Download and extract vectorcraft-web WASM bundle into VECTORCRAFT_WEB_DIR if not present."""
    import io
    import urllib.request

    VECTORCRAFT_WEB_DIR.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        VECTORCRAFT_WEB_RELEASE_URL,
        headers={"User-Agent": "PrintGoo-PrintHub/1.0"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        zip_bytes = resp.read()

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            # Strip top-level folder `vectorcraft-web-<ver>/` if present
            parts = Path(member.filename).parts
            rel_parts = parts[1:] if (len(parts) > 1 and parts[0].startswith("vectorcraft-web")) else parts
            if not rel_parts:
                continue
            dest = VECTORCRAFT_WEB_DIR.joinpath(*rel_parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(member))

    return get_system_status()


# ---------------------------------------------------------------------------
# Terminal Uploads (@uploads/...) and Workspace Outputs (outputs/...)
# ---------------------------------------------------------------------------
def save_terminal_upload(filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    """Save an uploaded file or pasted screenshot into `/app/data/claude_workspace/uploads/`."""
    ensure_claude_workspace()
    CLAUDE_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    orig = Path(filename).name or f"screenshot_{int(time.time())}.png"
    safe_stem = re.sub(r"[^a-zA-Z0-9_.-]+", "_", Path(orig).stem).strip("_") or "upload"
    ext = Path(orig).suffix.lower() or ".png"
    final_name = f"{safe_stem}{ext}"
    target = CLAUDE_UPLOADS_DIR / final_name
    if target.exists():
        final_name = f"{safe_stem}_{int(time.time()) % 10000}{ext}"
        target = CLAUDE_UPLOADS_DIR / final_name

    target.write_bytes(raw_bytes)
    return {
        "filename": final_name,
        "rel_path": f"uploads/{final_name}",
        "mention": f"@uploads/{final_name} ",
        "size_kb": round(len(raw_bytes) / 1024.0, 1),
    }


def list_terminal_uploads() -> List[Dict[str, Any]]:
    CLAUDE_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    items: List[Dict[str, Any]] = []
    for p in sorted(CLAUDE_UPLOADS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file():
            continue
        items.append(
            {
                "name": p.name,
                "ext": p.suffix.lower(),
                "mention": f"@uploads/{p.name} ",
                "size_kb": round(p.stat().st_size / 1024.0, 1),
                "updated_at": p.stat().st_mtime,
            }
        )
    return items[:40]


MAX_TERMINAL_OUTPUTS = 200


def _scan_terminal_outputs(root: Path) -> List[Tuple[str, Path, os.stat_result]]:
    """Files under `outputs/` (subfolders included) as (relative posix path, path, stat)."""
    found: List[Tuple[str, Path, os.stat_result]] = []
    # os.walk skips folders that disappear mid-scan (Claude may be writing while we poll).
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") or name.endswith("_preview.png"):
                continue
            path = Path(dirpath) / name
            try:
                if not path.is_file() or not path.resolve().is_relative_to(root):
                    continue
                stat = path.stat()
            except OSError:
                continue
            found.append((path.relative_to(root).as_posix(), path, stat))
    found.sort(key=lambda item: item[2].st_mtime, reverse=True)
    return found[:MAX_TERMINAL_OUTPUTS]


def list_terminal_outputs(sync_dual: bool = False) -> Dict[str, Any]:
    """List design files inside `/app/data/claude_workspace/outputs/` and its subfolders."""
    CLAUDE_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    notes: List[str] = []
    if sync_dual:
        notes = _ensure_dual_outputs(CLAUDE_OUTPUTS_DIR, "design")

    items: List[Dict[str, Any]] = []
    for rel_name, p, stat in _scan_terminal_outputs(CLAUDE_OUTPUTS_DIR.resolve()):
        preview_name: Optional[str] = None
        if p.with_name(f"{p.stem}_preview.png").is_file():
            preview_name = Path(rel_name).with_name(f"{p.stem}_preview.png").as_posix()
        items.append(
            {
                "filename": rel_name,
                "stem": p.stem,
                "ext": p.suffix.lower(),
                "size_kb": round(stat.st_size / 1024.0, 1),
                "updated_at": stat.st_mtime,
                "preview_file": preview_name,
            }
        )
    return {"outputs": items, "notes": notes}


def get_terminal_output_path(filename: str) -> Path:
    """Resolve a path relative to `outputs/`; anything that escapes that folder is rejected."""
    root = CLAUDE_OUTPUTS_DIR.resolve()
    try:
        target = (root / filename).resolve()
        found = target.is_relative_to(root) and target.is_file()
    except (OSError, ValueError):
        found = False
    if not found:
        raise FileNotFoundError(f"Output fayl topilmadi: {filename}")
    return target


def delete_terminal_output(filename: str) -> Dict[str, Any]:
    try:
        target = get_terminal_output_path(filename)
    except FileNotFoundError:
        return list_terminal_outputs(sync_dual=False)
    target.unlink(missing_ok=True)
    target.with_name(f"{target.stem}_preview.png").unlink(missing_ok=True)
    return list_terminal_outputs(sync_dual=False)


def promote_terminal_output_to_job(filename: str) -> Dict[str, Any]:
    """
    Package a file (and its sibling .vectorcraft / .pdf pair) from `claude_workspace/outputs/`
    into a PrintHub job so it can be sent to Val Montaji, Varaq Montaji, or CorelDRAW (.cdr).
    """
    src = get_terminal_output_path(filename)
    stem = src.stem
    job_id, job_dir = create_job("vcraft_term")
    out_dir = job_dir / "outputs"

    # Copy matching stem files (.vectorcraft, .pdf, .svg)
    for sibling in src.parent.glob(f"{glob.escape(stem)}.*"):
        if sibling.is_file():
            shutil.copy2(sibling, out_dir / sibling.name)

    notes = _ensure_dual_outputs(out_dir, stem)
    payload = _collect_job_outputs_payload(job_id, out_dir)
    save_job_meta(
        job_id,
        {
            "job_id": job_id,
            "tool": "vcraft_term",
            "created_at": time.time(),
            "outputs": [f["filename"] for f in payload["output_files"]],
        },
    )
    return {
        "job_id": job_id,
        "conversion_notes": notes,
        **payload,
    }


