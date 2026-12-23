"""Configuration manager with safe defaults and JSON persistence."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Optional

from .page_layout import parse_page_selection

DEFAULT_CONFIG: dict[str, Any] = {
    "general": {
        "input_dir": "pdf",
        "output_dir": "output",
        "log_dir": "logs",
        "log_level": "INFO",
        "temp_cleanup": True,
        "organize_by_format": True,
        "use_metadata_title_filename": True,
    },
    "epub": {
        "continuous_flow": True,
        "format_dialogue": True,
        "preserve_display_pages_as_image": True,
        "non_latin_as_image": False,
        "center_align_as_image": False,
        "display_page_font_ratio": 1.65,
        "display_page_dpi": 180,
        "image_only_pages": [],
        "exclude_pages": [],
        "remove_blank_pages": True,
        "cover_image_path": "",
        "preserve_font_styles": True,
        "remove_page_numbers": True,
        "separate_footnotes": True,
        "footnote_font_ratio": 0.82,
        "use_headings": False,
        "toc_from_metadata_only": True,
        "auto_toc": True,
        "fallback_toc_title": "Mulai Membaca",
        "extract_images": True,
        "optimize_images": True,
        "image_max_width": 1200,
        "image_max_height": 1600,
        "image_quality": 82,
        "image_format": "JPEG",
        "cover_from_first_page": True,
        "cover_dpi": 150,
        "cover_max_width": 1200,
        "cover_quality": 88,
        "base_font_size_em": 1.0,
        "line_height": 1.55,
        "validate_epubcheck": True,
        "default_language": "id",
        "default_publisher": "Universal PDF Multi-Format Ebook Converter",
    },
    "ocr": {
        "enabled": True,
        "languages": "eng+ind",
        "dpi": 300,
        "min_text_chars_per_page": 35,
        "min_ocr_confidence": 40.0,
        "fallback_render_page_on_failure": True,
        "tesseract_psm": 3,
        "tesseract_oem": 3,
        "mask_embedded_images": True,
        "filter_diagram_noise": True,
    },
    "page_numbers": {
        "margin_top_ratio": 0.11,
        "margin_bottom_ratio": 0.11,
        "margin_left_ratio": 0.12,
        "margin_right_ratio": 0.12,
        "remove_roman_numerals": True,
        "remove_arabic_numerals": True,
        "remove_labeled_page_markers": True,
    },
    "footnotes": {
        "bottom_zone_ratio": 0.72,
        "max_font_ratio_to_body": 0.92,
        "link_in_text_markers": True,
    },
    "kindle": {
        "enabled": True,
        "backend": "ebook-convert",
        "extra_args": ["--output-profile", "kindle_pw3", "--smarten-punctuation"],
    },
    "xteink": {
        "enabled": True,
        "device_preset": "xteink-x4",
        "width": 480,
        "height": 800,
        "dithering": True,
        "xtcz_block_size": 4096,
        "render_dpi": 150,
        "reading_direction": 0,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override values into a copy of base."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class ConfigManager:
    """Loads, validates, updates, and saves JSON configuration."""

    def __init__(self, config_path: Optional[Path | str] = None, overrides: Optional[dict[str, Any]] = None):
        self.config_path = Path(config_path) if config_path else self._default_config_path()
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load()
        if overrides:
            self.apply_overrides(overrides)
        self._sanitize()

    @staticmethod
    def _default_config_path() -> Path:
        return Path(__file__).resolve().parents[2] / "config" / "settings.json"

    def load(self) -> dict[str, Any]:
        """Load JSON config if it exists, falling back cleanly to defaults."""
        if self.config_path and self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = _deep_merge(DEFAULT_CONFIG, loaded)
            except (json.JSONDecodeError, OSError):
                self.data = copy.deepcopy(DEFAULT_CONFIG)
        return self.data

    def apply_overrides(self, overrides: dict[str, Any]) -> None:
        self.data = _deep_merge(self.data, overrides)
        self._sanitize()

    def _sanitize(self) -> None:
        """Keep critical numeric settings inside safe bounds."""
        epub = self.data["epub"]
        ratio = float(epub.get("footnote_font_ratio", 0.82))
        epub["footnote_font_ratio"] = max(0.65, min(0.95, ratio))
        epub["image_quality"] = max(30, min(98, int(epub.get("image_quality", 82))))
        epub["cover_quality"] = max(40, min(98, int(epub.get("cover_quality", 88))))
        epub["image_max_width"] = max(200, int(epub.get("image_max_width", 1200)))
        epub["image_max_height"] = max(200, int(epub.get("image_max_height", 1600)))
        epub["display_page_font_ratio"] = max(1.2, min(4.0, float(epub.get("display_page_font_ratio", 1.65))))
        epub["display_page_dpi"] = max(100, min(300, int(epub.get("display_page_dpi", 180))))
        epub["image_only_pages"] = sorted(parse_page_selection(epub.get("image_only_pages", [])))
        epub["exclude_pages"] = sorted(parse_page_selection(epub.get("exclude_pages", [])))

        ocr = self.data["ocr"]
        ocr["dpi"] = max(72, min(600, int(ocr.get("dpi", 300))))
        ocr["min_ocr_confidence"] = max(0.0, min(100.0, float(ocr.get("min_ocr_confidence", 40.0))))

        xt = self.data["xteink"]
        xt["width"] = max(120, min(4096, int(xt.get("width", 480))))
        xt["height"] = max(120, min(4096, int(xt.get("height", 800))))
        xt["xtcz_block_size"] = max(512, min(65536, int(xt.get("xtcz_block_size", 4096))))

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.data.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> None:
        self.data.setdefault(section, {})[key] = value
        self._sanitize()

    def save(self, target_path: Optional[Path | str] = None) -> Path:
        path = Path(target_path) if target_path else self.config_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path
