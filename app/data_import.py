"""Validate permitted offline observations without writing over saved evidence."""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd

from etl.brands import normalize_brands
from etl.clean import clean_listings
from etl.pack_size import apply_pack_size
from etl.parse_raw import RAW_LISTINGS_COLUMNS, _extract_blinkit_rows, _extract_zepto_rows
from etl.relevance import filter_relevant_detergents

MAX_BYTES = 10 * 1024 * 1024
REQUIRED = {"platform", "city", "pincode", "keyword", "scrape_ts", "product_id", "product_name", "price"}


def read_upload(content: bytes, filename: str, metadata: dict[str, str]) -> pd.DataFrame:
    """Read raw observation CSV, saved response JSON, or sanitised HAR in memory."""
    if not content or len(content) > MAX_BYTES:
        raise ValueError("The file is empty or exceeds the 10 MB limit.")
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        frame = pd.read_csv(io.BytesIO(content), dtype={"pincode": str, "product_id": str})
        missing = REQUIRED - set(frame.columns)
        if missing:
            raise ValueError("CSV is missing required fields: " + ", ".join(sorted(missing)))
    elif suffix in {".json", ".har"}:
        try:
            payload = json.loads(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("The file is not valid UTF-8 JSON.") from exc
        if not all(metadata.get(k, "").strip() for k in ("platform", "city", "pincode", "keyword", "scrape_ts")):
            raise ValueError("Enter the requested location, keyword, platform and capture time for a saved response.")
        if pd.isna(pd.to_datetime(metadata["scrape_ts"], errors="coerce", utc=True)):
            raise ValueError("Enter a valid capture timestamp with timezone, for example 2026-11-26T15:15:25Z.")
        if not metadata["scrape_ts"].endswith("Z") and "+" not in metadata["scrape_ts"][10:]:
            raise ValueError("Include a timezone in the capture timestamp.")
        meta = {**metadata, "raw_json_file": f"session-upload:{Path(filename).name}"}
        payloads = [payload]
        if suffix == ".har":
            entries = payload.get("log", {}).get("entries", []) if isinstance(payload, dict) else []
            payloads = []
            for entry in entries:
                content_obj = entry.get("response", {}).get("content", {})
                if content_obj.get("encoding") or not isinstance(content_obj.get("text"), str):
                    continue
                try:
                    payloads.append(json.loads(content_obj["text"]))
                except json.JSONDecodeError:
                    continue
        extract = _extract_blinkit_rows if metadata["platform"] == "blinkit" else _extract_zepto_rows
        rows: list[dict[str, Any]] = []
        for item in payloads:
            rows.extend(extract(item, meta, logging.getLogger(__name__)) or [])
        if not rows:
            raise ValueError("No recognised product cards were found for the selected platform.")
        frame = pd.DataFrame(rows)
    else:
        raise ValueError("Upload a CSV, saved JSON response, or sanitised HAR file.")
    if frame.empty or frame["product_name"].fillna("").astype(str).str.strip().eq("").any():
        raise ValueError("Each observation needs a product name.")
    if not frame["platform"].astype(str).str.lower().isin(["blinkit", "zepto"]).all():
        raise ValueError("Platform values must be blinkit or zepto.")
    if frame[["city", "pincode", "keyword", "product_id"]].fillna("").astype(str).apply(lambda col: col.str.strip().eq("")).any().any():
        raise ValueError("Each observation needs a requested city, PIN, keyword and product identifier.")
    if not frame["pincode"].astype(str).str.fullmatch(r"\d{6}").all():
        raise ValueError("Requested PIN codes must contain six digits.")
    if pd.to_datetime(frame["scrape_ts"], errors="coerce", utc=True).isna().any():
        raise ValueError("Each observation needs a valid capture timestamp.")
    for col in RAW_LISTINGS_COLUMNS:
        if col not in frame:
            frame[col] = pd.NA
    frame["raw_json_file"] = frame["raw_json_file"].fillna(f"session-upload:{Path(filename).name}")
    frame["capture_status"] = "partial"
    return frame[RAW_LISTINGS_COLUMNS + ["capture_status"]]


def process_upload(raw: pd.DataFrame, root: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Use the project ETL, retaining evidence gaps and invalid price rows."""
    clean = clean_listings(raw)
    clean = apply_pack_size(clean)
    clean = normalize_brands(clean, config_dir=root / "config")
    return filter_relevant_detergents(clean)
