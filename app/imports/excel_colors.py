"""Excel cell background fill color extraction (RGB, theme+tint, indexed) and semantic classification."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from openpyxl.styles.colors import COLOR_INDEX

# Fallback Office default theme colors (indices 0..9) if workbook theme XML is unavailable
DEFAULT_OFFICE_THEME_RGB = {
    0: "FFFFFF",  # lt1
    1: "000000",  # dk1
    2: "E7E6E6",  # lt2
    3: "44546A",  # dk2
    4: "4472C4",  # accent1 (blue)
    5: "ED7D31",  # accent2 (orange)
    6: "A5A5A5",  # accent3 (gray)
    7: "FFC000",  # accent4 (gold)
    8: "5B9BD5",  # accent5 (light blue)
    9: "70AD47",  # accent6 (green)
}


def extract_theme_palette(wb: Any) -> dict[int, str]:
    """Parse <a:clrScheme> from openpyxl workbook.loaded_theme XML if present."""
    palette = dict(DEFAULT_OFFICE_THEME_RGB)
    raw_theme = getattr(wb, "loaded_theme", None)
    if not raw_theme:
        return palette
    try:
        root = ET.fromstring(raw_theme)
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        scheme = root.find(".//a:clrScheme", ns)
        if scheme is None:
            return palette
        order = ["lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"]
        for idx, tag in enumerate(order):
            node = scheme.find(f"a:{tag}", ns)
            if node is None:
                continue
            srgb = node.find("a:srgbClr", ns)
            sysclr = node.find("a:sysClr", ns)
            if srgb is not None and srgb.attrib.get("val"):
                palette[idx] = srgb.attrib["val"].upper()
            elif sysclr is not None and sysclr.attrib.get("lastClr"):
                palette[idx] = sysclr.attrib["lastClr"].upper()
    except Exception:
        pass
    return palette


def _apply_tint(rgb_hex: str, tint: float) -> tuple[int, int, int]:
    r = int(rgb_hex[0:2], 16)
    g = int(rgb_hex[2:4], 16)
    b = int(rgb_hex[4:6], 16)
    if tint < 0:
        factor = 1.0 + tint
        return (int(r * factor), int(g * factor), int(b * factor))
    if tint > 0:
        return (
            int(r + (255 - r) * tint),
            int(g + (255 - g) * tint),
            int(b + (255 - b) * tint),
        )
    return (r, g, b)


def classify_rgb(r: int, g: int, b: int) -> str:
    """Classify an RGB fill into 'green', 'red', 'blue', 'yellow', 'orange', 'purple', or 'neutral'."""
    # White / very light / black / grayscale are neutral
    if (r >= 240 and g >= 240 and b >= 240) or (max(r, g, b) - min(r, g, b) < 20):
        return "neutral"
    # Yellow / gold (including light yellow theme tints like 255,230,153)
    if r >= 180 and g >= 165 and (r - b) >= 60 and (g - b) >= 45:
        return "yellow"
    # Orange / amber
    if r >= 180 and 85 <= g < 165 and b <= 110 and (r - g) >= 40 and (r - b) >= 80:
        return "orange"
    if g >= 110 and (g - r) >= 25 and (g - b) >= 20:
        return "green"
    if r >= 130 and (r - g) >= 35 and (r - b) >= 35:
        return "red"
    if b >= 130 and (b - r) >= 35 and (b - g) >= 15:
        return "blue"
    # Purple / violet / magenta
    if r >= 110 and b >= 110 and g <= min(r, b) - 35:
        return "purple"
    return "neutral"


def extract_cell_fill_color(cell: Any, theme_palette: dict[int, str] | None = None) -> str:
    """
    Extract semantic fill color ('green', 'red', 'blue', 'yellow', 'orange', 'purple', 'neutral', or '')
    from an openpyxl cell's background fill only (never inferred from cell comments/notes).
    """
    fill = getattr(cell, "fill", None)
    if not fill or not getattr(fill, "fill_type", None) or fill.fill_type == "none":
        return ""
    fg = getattr(fill, "fgColor", None) or getattr(fill, "start_color", None)
    if fg is None:
        return ""

    ctype = getattr(fg, "type", "")
    rgb_hex = ""
    if ctype == "rgb" and fg.rgb:
        raw = str(fg.rgb).upper()
        if raw == "00000000":
            return ""
        if len(raw) == 8:
            rgb_hex = raw[2:]
        elif len(raw) == 6:
            rgb_hex = raw
    elif ctype == "indexed" and fg.indexed is not None:
        idx = int(fg.indexed)
        # 64/65 are Excel system automatic foreground/background, not user highlight colours
        if idx >= 64:
            return ""
        if 0 <= idx < len(COLOR_INDEX):
            raw = str(COLOR_INDEX[idx]).upper()
            rgb_hex = raw[2:] if len(raw) == 8 else raw
    elif ctype == "theme" and fg.theme is not None:
        pal = theme_palette or DEFAULT_OFFICE_THEME_RGB
        base_hex = pal.get(int(fg.theme), "")
        if base_hex:
            r, g, b = _apply_tint(base_hex, float(getattr(fg, "tint", 0.0) or 0.0))
            return classify_rgb(r, g, b)

    if len(rgb_hex) == 6:
        try:
            r = int(rgb_hex[0:2], 16)
            g = int(rgb_hex[2:4], 16)
            b = int(rgb_hex[4:6], 16)
            return classify_rgb(r, g, b)
        except ValueError:
            return "neutral"
    return "neutral"
