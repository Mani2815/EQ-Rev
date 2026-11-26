"""Dimension-aware pack-size parsing: kilograms are never converted to litres."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from utils.logging_config import get_logger

VOLUME_UNITS = {"ml": ("L", .001), "millilitre": ("L", .001), "millilitres": ("L", .001), "milliliter": ("L", .001), "milliliters": ("L", .001), "l": ("L", 1), "ltr": ("L", 1), "ltrs": ("L", 1), "litre": ("L", 1), "litres": ("L", 1), "liter": ("L", 1), "liters": ("L", 1)}
WEIGHT_UNITS = {"g": ("kg", .001), "gm": ("kg", .001), "gms": ("kg", .001), "gram": ("kg", .001), "grams": ("kg", .001), "kg": ("kg", 1), "kgs": ("kg", 1), "kilogram": ("kg", 1), "kilograms": ("kg", 1)}
UNIT_PATTERN = r"ml|millilitres?|milliliters?|ltrs?|litres?|liters?|l|kgs?|kilograms?|gms?|grams?|g"
QUANTITY_RE = re.compile(rf"(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>{UNIT_PATTERN})\b", re.I)
MULTIPLIER_RE = re.compile(rf"(?:(?P<count>\d+)\s*[x×*]\s*(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>{UNIT_PATTERN})|(?P<qty2>\d+(?:\.\d+)?)\s*(?P<unit2>{UNIT_PATTERN})\s*[x×*]\s*(?P<count2>\d+))\b", re.I)
PACK_OF_RE = re.compile(r"\b(?:pack|set)\s+of\s*(?P<count>\d+)\b", re.I)

@dataclass(frozen=True)
class ParsedPack:
    quantity_value: float | None
    quantity_unit: str | None
    total_quantity: float | None
    standard_unit: str | None
    pack_count: int | None
    parsed_ok: bool
    ambiguous: bool = False

    @property
    def volume_ml(self) -> float | None:
        return self.quantity_value * 1000 if self.standard_unit == "L" and self.quantity_value is not None else None

def _normalise(qty: float, unit: str) -> tuple[str, float] | None:
    result = VOLUME_UNITS.get(unit.lower()) or WEIGHT_UNITS.get(unit.lower())
    if not result or qty <= 0:
        return None
    standard, factor = result
    return standard, round(qty * factor, 6)

def parse_pack_size(pack_raw: Any) -> ParsedPack:
    if pack_raw is None or (isinstance(pack_raw, float) and np.isnan(pack_raw)):
        return ParsedPack(None, None, None, None, None, False)
    text = str(pack_raw).strip()
    if not text:
        return ParsedPack(None, None, None, None, None, False)
    matches = list(QUANTITY_RE.finditer(text))
    if re.search(r"\b(?:or|/)\b", text, re.I) and len(matches) > 1:
        return ParsedPack(None, None, None, None, None, False, True)
    mult = MULTIPLIER_RE.search(text)
    if mult:
        qty, unit, count = mult.group("qty") or mult.group("qty2"), mult.group("unit") or mult.group("unit2"), mult.group("count") or mult.group("count2")
        value = _normalise(float(qty), unit)
        if value and int(count) > 0:
            standard, amount = value
            return ParsedPack(amount, unit.lower(), round(amount * int(count), 6), standard, int(count), True)
    values = [_normalise(float(x.group("qty")), x.group("unit")) for x in matches]
    values = [x for x in values if x]
    if not values or len({x[0] for x in values}) > 1:
        return ParsedPack(None, None, None, None, None, False, bool(values))
    if "+" in text and len(values) > 1:
        total = sum(x[1] for x in values)
        return ParsedPack(total, "combined", round(total, 6), values[0][0], 1, True)
    count_match = PACK_OF_RE.search(text)
    count = int(count_match.group("count")) if count_match else 1
    standard, amount = values[0]
    return ParsedPack(amount, matches[0].group("unit").lower(), round(amount * count, 6), standard, count, True)

def _label(value: float | None, unit: str | None) -> str:
    return f"{value:g} {unit}" if value is not None and not pd.isna(value) and unit else "Unparsed"

def apply_pack_size(df: pd.DataFrame) -> pd.DataFrame:
    """Add dimension-aware quantities and unit prices; leaves incompatible units blank."""
    out = df.copy()
    if "pack_size_raw" not in out:
        out["pack_size_raw"] = np.nan
    parsed = out["pack_size_raw"].apply(parse_pack_size)
    for col in ("quantity_value", "quantity_unit", "total_quantity", "standard_unit", "pack_count"):
        out[col] = [getattr(p, col) for p in parsed]
    out["pack_size_parsed"] = [p.parsed_ok for p in parsed]
    out["pack_size_ambiguous"] = [p.ambiguous for p in parsed]
    out["pack_size_label"] = [_label(p.total_quantity, p.standard_unit) for p in parsed]
    out["volume_ml"] = np.where(out.standard_unit.eq("L"), out.quantity_value * 1000, np.nan)
    out["total_volume_ml"] = np.where(out.standard_unit.eq("L"), out.total_quantity * 1000, np.nan)
    out["weight_g"] = np.where(out.standard_unit.eq("kg"), out.quantity_value * 1000, np.nan)
    out["total_weight_kg"] = np.where(out.standard_unit.eq("kg"), out.total_quantity, np.nan)
    price = pd.to_numeric(out.get("price"), errors="coerce")
    out["price_per_litre"] = np.where(out.standard_unit.eq("L") & (out.total_quantity > 0) & (price > 0), price / out.total_quantity, np.nan)
    out["price_per_kg"] = np.where(out.standard_unit.eq("kg") & (out.total_quantity > 0) & (price > 0), price / out.total_quantity, np.nan)
    out["price_per_litre"] = out.price_per_litre.round(2)
    out["price_per_kg"] = out.price_per_kg.round(2)
    get_logger("etl.pack_size").info("Pack size parsed=%d/%d", int(out.pack_size_parsed.sum()), len(out))
    return out
