"""Relevance filtering to retain liquid laundry detergents only."""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from utils.logging_config import get_logger

EXCLUSION_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "fabric_softener_conditioner",
        re.compile(r"\b(fabric\s+conditioner|fabric\s+softener|after\s*wash|softener)\b", re.IGNORECASE),
    ),
    (
        "dishwash",
        re.compile(r"\b(dish\s*wash|dishwashing|utensil|scrubber|vim|pril)\b", re.IGNORECASE),
    ),
    (
        "machine_descaler_cleaner",
        re.compile(r"\b(de[\-\s]*scalers?|descaler|machine\s+cleaner|drum\s+cleaner|tub\s+clean)\b", re.IGNORECASE),
    ),
    (
        "disinfectant_antiseptic_surface",
        re.compile(
            r"\b(disinfectant|antiseptic|floor\s+cleaner|toilet\s+cleaner|bathroom\s+cleaner|"
            r"glass\s+cleaner|surface\s+cleaner|multipurpose\s+cleaner|phenyl|harpic|lizol)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "detergent_pods_capsules_tablets_sheets",
        re.compile(r"\b(pods?|capsules?|tablets?|laundry\s+sheets?|detergent\s+sheets?)\b", re.IGNORECASE),
    ),
    (
        "detergent_powder",
        re.compile(r"\b(powder|washing\s+powder|detergent\s+powder)\b", re.IGNORECASE),
    ),
    (
        "detergent_bar_cake_soap",
        re.compile(r"\b(detergent\s+bar|washing\s+bar|laundry\s+bar|bar\s+soap|detergent\s+cake|scouring\s+bar)\b", re.IGNORECASE),
    ),
    (
        "starch_bleach_stain_remover_only",
        re.compile(r"\b(fabric\s+whitener|laundry\s+bleach|starch|revive|neel|stain\s+remover\s+spray)\b", re.IGNORECASE),
    ),
]

LIQUID_LAUNDRY_POSITIVE_RE = re.compile(
    r"\b(liquid|gel|detergent|laundry|matic|woollen|woolen|ezee|genteel)\b",
    re.IGNORECASE,
)


def classify_relevance(product_name: str, pack_size_raw: str = "") -> tuple[bool, str]:
    """Return (is_relevant, reason) for a single product title and pack string."""
    name = (product_name or "").strip()
    pack = (pack_size_raw or "").strip()
    combined = f"{name} {pack}".strip()

    for reason, pattern in EXCLUSION_RULES:
        if pattern.search(combined):
            return False, reason

    # Exclude generic bar items (e.g. 'Surf Excel Bar') when liquid/gel is not present
    if re.search(r"\b(bar|bars|cake|cakes)\b", name, re.IGNORECASE) and not re.search(
        r"\b(liquid|gel)\b", name, re.IGNORECASE
    ):
        return False, "detergent_bar_cake_soap"

    # Exclude personal handwash soap unless explicitly labeled detergent/laundry
    if re.search(r"\bhand\s*wash\b", name, re.IGNORECASE) and not re.search(
        r"\b(detergent|laundry)\b", name, re.IGNORECASE
    ):
        return False, "personal_handwash"

    # Exclude pieces/tablets packs without liquid/weight if neither liquid nor detergent keyword matches
    if not LIQUID_LAUNDRY_POSITIVE_RE.search(name):
        return False, "non_liquid_laundry_detergent"

    return True, "relevant"


def filter_relevant_detergents(
    df: pd.DataFrame,
    removed_csv_path: Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep liquid laundry detergents only; log and save excluded rows with removal_reason."""
    logger = get_logger("etl.relevance")
    classifications = [
        classify_relevance(str(row.get("product_name", "")), str(row.get("pack_size_raw", "")))
        for _, row in df.iterrows()
    ]
    keep_mask = [c[0] for c in classifications]
    reasons = [c[1] for c in classifications]

    df_with_reason = df.copy()
    df_with_reason["relevance_reason"] = reasons

    df_kept = df_with_reason.loc[keep_mask].drop(columns=["relevance_reason"]).reset_index(drop=True)
    df_removed = (
        df_with_reason.loc[[not k for k in keep_mask]]
        .rename(columns={"relevance_reason": "removal_reason"})
        .reset_index(drop=True)
    )

    if removed_csv_path is not None:
        removed_csv_path.parent.mkdir(parents=True, exist_ok=True)
        df_removed.to_csv(removed_csv_path, index=False)

    reason_counts = df_removed["removal_reason"].value_counts().to_dict() if not df_removed.empty else {}
    logger.info(
        "Relevance filter kept %d/%d rows; removed %d rows (%s)",
        len(df_kept),
        len(df),
        len(df_removed),
        reason_counts,
    )
    return df_kept, df_removed
