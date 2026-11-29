"""YAML configuration loader and path resolver."""

from __future__ import annotations

from pathlib import Path
import re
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


_PLACEHOLDER_AUTH_TOKENS = frozenset(
    {
        "placeholder",
        "tbd",
        "todo",
        "none",
        "null",
        "n/a",
        "na",
        "test",
        "fake",
        "dummy",
        "sample",
        "example",
        "true",
        "false",
        "yes",
        "no",
        "1",
        "0",
        "xxx",
        "pending",
        "unknown",
    }
)


_EMAIL_ADDRESS_RE = re.compile(
    r"^(?:mailto:)?<?[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}>?$",
    re.IGNORECASE,
)


def is_email_address(value: Any) -> bool:
    """Return True when value looks like a bare email address rather than an approval reference."""
    raw = str(value or "").strip()
    return bool(raw and _EMAIL_ADDRESS_RE.fullmatch(raw))


def is_valid_reference(value: Any) -> bool:
    """Return True when value is a non-empty, non-placeholder, non-email written reference."""
    ref = str(value or "").strip()
    if len(ref) < 4 or ref.casefold() in _PLACEHOLDER_AUTH_TOKENS or is_email_address(ref):
        return False
    return True


def effective_collection_config(settings: dict[str, Any], project_root: Path | None = None) -> dict[str, Any]:
    """Merge optional untracked config/authorisation.local.yaml onto settings['collection']."""
    coll_cfg = dict(settings.get("collection", {}) or {})
    if project_root is not None:
        local_auth = project_root / "config" / "authorisation.local.yaml"
        if local_auth.is_file():
            loaded = load_yaml(local_auth)
            local_coll = loaded.get("collection", loaded) if isinstance(loaded, dict) else {}
            if isinstance(local_coll, dict):
                coll_cfg.update(local_coll)
    return coll_cfg


def evaluate_platform_authorisation(
    settings: dict[str, Any],
    project_root: Path | None = None,
) -> tuple[bool, str]:
    """Accept explicit research-use responsibility or validate written authorization metadata."""
    coll_cfg = effective_collection_config(settings, project_root=project_root)
    if coll_cfg.get("research_use_accepted") is True:
        return True, "research-use self-attested; platform permission not verified"
    if coll_cfg.get("written_authorisation_confirmed") is not True:
        return (
            False,
            "written_authorisation_confirmed is not set to true in config/settings.yaml or config/authorisation.local.yaml",
        )

    ref = str(coll_cfg.get("written_authorisation_ref") or "").strip()
    if is_email_address(ref):
        return (
            False,
            "written_authorisation_ref cannot be an arbitrary email address; provide a formal written approval reference (and optional written_authorisation_file)",
        )
    if not is_valid_reference(ref):
        return (
            False,
            "valid written_authorisation_ref is missing or a placeholder (confirmation flag alone does not authorise collection)",
        )

    auth_file = str(
        coll_cfg.get("written_authorisation_file")
        or coll_cfg.get("written_authorisation_evidence")
        or ""
    ).strip()
    if auth_file:
        if project_root is None:
            return False, "written_authorisation_file specified without project_root for local verification"
        base = project_root.resolve()
        candidate = (base / auth_file).resolve()
        if not candidate.is_relative_to(base) or not candidate.is_file() or candidate.stat().st_size == 0:
            return False, f"configured written_authorisation_file missing or empty inside project root: {auth_file}"

    return True, ref


def resolve_path(relative_or_abs: str | Path, project_root: Path | None = None) -> Path:
    """Resolve a path relative to the project root if it is not already absolute."""
    path = Path(relative_or_abs)
    if path.is_absolute():
        return path
    root = project_root or get_project_root()
    return root / path
