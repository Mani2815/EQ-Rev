"""Brand normalization against config/brand_map.yaml with unmapped-brand reporting."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from utils.config import load_brand_map
from utils.logging_config import get_logger


def _build_lookup(brand_map: dict[str, dict[str, Any]]) -> dict[str, tuple[str, bool]]:
    lookup: dict[str, tuple[str, bool]] = {}
    for alias, meta in brand_map.items():
        key = str(alias).strip().lower()
        if not key or not isinstance(meta, dict):
            continue
        canonical = str(meta.get("canonical_brand", alias)).strip()
        is_pl = bool(meta.get("is_private_label", False))
        lookup[key] = (canonical, is_pl)
    return lookup


def normalize_brands(
    df: pd.DataFrame,
    brand_map: dict[str, dict[str, Any]] | None = None,
    config_dir: Path | None = None,
    unmapped_csv_path: Path | None = None,
) -> pd.DataFrame:
    """Normalize brand_raw via brand_map.yaml; flag and report unmapped brands."""
    logger = get_logger("etl.brands")
    if brand_map is None:
        brand_map = load_brand_map(config_dir)

    lookup = _build_lookup(brand_map)
    out = df.copy()

    brands: list[str] = []
    private_flags: list[bool] = []
    mapped_flags: list[bool] = []

    for raw in out["brand_raw"].fillna(""):
        cleaned = str(raw).strip()
        key = cleaned.lower()
        if key in lookup:
            canonical, is_pl = lookup[key]
            brands.append(canonical)
            private_flags.append(is_pl)
            mapped_flags.append(True)
        else:
            brands.append(cleaned if cleaned else "Unmapped")
            private_flags.append(False)
            mapped_flags.append(False)

    out["brand"] = brands
    out["is_private_label"] = private_flags
    out["brand_mapped"] = mapped_flags

    unmapped_df = (
        out.loc[~out["brand_mapped"], ["platform", "brand_raw"]]
        .assign(brand_raw=lambda d: d["brand_raw"].fillna("").astype(str).str.strip())
        .groupby(["platform", "brand_raw"], dropna=False)
        .size()
        .reset_index(name="row_count")
        .sort_values("row_count", ascending=False)
    )

    if unmapped_csv_path is not None:
        unmapped_csv_path.parent.mkdir(parents=True, exist_ok=True)
        unmapped_df.to_csv(unmapped_csv_path, index=False)

    if not unmapped_df.empty:
        logger.warning(
            "Unmapped brand_raw values detected (%d distinct, %d rows): %s",
            len(unmapped_df),
            int(unmapped_df["row_count"].sum()),
            unmapped_df.to_dict(orient="records"),
        )
    else:
        logger.info("All %d rows matched config/brand_map.yaml (100%% brand coverage).", len(out))

    return out
