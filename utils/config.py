"""YAML configuration loader and path resolver."""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - surfaced with actionable error on load
    yaml = None  # type: ignore[assignment]


def get_project_root() -> Path:
    """Return the root directory of quickcommerce-detergent-intel."""
    return Path(__file__).resolve().parent.parent


def load_yaml(path: str | Path) -> dict[str, Any]:
    """Load and validate a YAML file that represents a mapping."""
    if yaml is None:
        raise ModuleNotFoundError(
            "PyYAML is required to load configuration files. "
            "Install project dependencies via: pip install -r requirements.txt"
        )

    yaml_path = Path(path)
    if not yaml_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {yaml_path}")

    with yaml_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in YAML file {yaml_path}, got {type(data).__name__}")
    return data


def load_settings(settings_path: str | Path | None = None) -> dict[str, Any]:
    """Load settings.yaml from the given path or default config location."""
    root = get_project_root()
    path = Path(settings_path) if settings_path else (root / "config" / "settings.yaml")
    return load_yaml(path)


def load_locations(config_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load locations list from config/locations.yaml."""
    base = Path(config_dir) if config_dir else (get_project_root() / "config")
    data = load_yaml(base / "locations.yaml")
    locations = data.get("locations", [])
    if not isinstance(locations, list):
        raise ValueError("locations.yaml must contain a 'locations' list.")
    return locations


def load_keywords(config_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load keywords list from config/keywords.yaml."""
    base = Path(config_dir) if config_dir else (get_project_root() / "config")
    data = load_yaml(base / "keywords.yaml")
    keywords = data.get("keywords", [])
    if not isinstance(keywords, list):
        raise ValueError("keywords.yaml must contain a 'keywords' list.")
    return keywords


def load_brand_map(config_dir: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Load brand alias mapping from config/brand_map.yaml."""
    base = Path(config_dir) if config_dir else (get_project_root() / "config")
    data = load_yaml(base / "brand_map.yaml")
    brands = data.get("brands", {})
    if not isinstance(brands, dict):
        raise ValueError("brand_map.yaml must contain a 'brands' mapping.")
    return brands


def resolve_path(relative_or_abs: str | Path, project_root: Path | None = None) -> Path:
    """Resolve a path relative to the project root if it is not already absolute."""
    path = Path(relative_or_abs)
    if path.is_absolute():
        return path
    root = project_root or get_project_root()
    return root / path
