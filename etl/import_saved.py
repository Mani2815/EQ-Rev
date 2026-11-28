"""Preview and append manually supplied Blinkit JSON using a user manifest.

No network requests are made. Source JSON remains under the ignored raw_json
directory and each appended observation links to that original saved file.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from etl.parse_raw import RAW_LISTINGS_COLUMNS, _extract_blinkit_rows
from etl.verification import SESSION
from utils.config import get_project_root, load_keywords

MAX_BYTES = 10 * 1024 * 1024
ALLOWED_CITIES = {"Chennai", "Delhi", "Hyderabad", "Mumbai"}
CONFLICTING_CITIES = {"bengaluru", "bangalore", "chennai", "delhi", "hyderabad", "mumbai"}
KEYS = ("platform", "pincode", "keyword", "product_id", "scrape_ts")


@dataclass
class Capture:
    source: Path
    content: bytes
    sha256: str
    destination: Path
    rows: list[dict[str, Any]]
    resolved_location: str = ""
    confirmed_pincode: str = ""
    location_evidence: str = ""
    pagination_complete: bool = False
    pagination_evidence: str = ""


def _timestamp(value: str) -> tuple[str, str]:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("capture_timestamp must be an ISO 8601 UTC timestamp ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise ValueError("capture_timestamp is invalid") from exc
    if parsed.microsecond:
        raise ValueError("capture_timestamp must have whole-second precision")
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ"), parsed.strftime("%Y%m%dT%H%M%SZ")


def prepare_manifest(manifest_path: Path, project_root: Path) -> list[Capture]:
    """Validate all entries before any source or observation is written."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("captures"), list) or not manifest["captures"]:
        raise ValueError("Manifest must contain a non-empty captures list")
    keywords = {str(item["term"]): str(item.get("slug") or "_".join(str(item["term"]).split())) for item in load_keywords(project_root / "config")}
    captures, digests = [], set()
    for entry in manifest["captures"]:
        if not isinstance(entry, dict):
            raise ValueError("Each capture must be an object")
        city, pin, keyword = entry.get("city"), entry.get("pincode"), entry.get("keyword")
        if city not in ALLOWED_CITIES or not isinstance(pin, str) or not re.fullmatch(r"\d{6}", pin):
            raise ValueError("Each capture needs one of the four target cities and a six-digit string PIN")
        if keyword not in keywords or not re.fullmatch(r"[a-zA-Z0-9_-]+", keywords[keyword]):
            raise ValueError("Keyword must match config/keywords.yaml and have a safe slug")
        timestamp, compact = _timestamp(entry.get("capture_timestamp"))
        if not isinstance(entry.get("file"), str):
            raise ValueError("Each capture needs a JSON file path")
        source = (manifest_path.parent / entry["file"]).resolve()
        if source.suffix.lower() != ".json" or not source.is_file() or source.stat().st_size > MAX_BYTES:
            raise ValueError(f"Source must be a JSON file no larger than 10 MB: {source.name}")
        content = source.read_bytes()
        if not content:
            raise ValueError(f"Source is empty: {source.name}")
        digest = hashlib.sha256(content).hexdigest()
        if digest in digests:
            raise ValueError("The manifest contains duplicate file content")
        digests.add(digest)
        try:
            payload = json.loads(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON: {source.name}") from exc
        response = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or payload.get("is_success") is not True or not isinstance(response, dict) or not isinstance(response.get("snippets"), list):
            raise ValueError(f"Blinkit response shape does not match docs/api_mapping.md: {source.name}")
        primary = [x for x in response["snippets"] if isinstance(x, dict) and x.get("widget_type") == "product_card_snippet_type_2"]
        if not primary:
            raise ValueError(f"No primary Blinkit product cards in {source.name}")
        relative = Path("data/raw_json/blinkit") / city / pin / keywords[keyword] / f"{compact}_{digest[:16]}.json"
        metadata = dict(platform="blinkit", city=city, pincode=pin, keyword=keyword, scrape_ts=timestamp, raw_json_file=relative.as_posix())
        try:
            rows = _extract_blinkit_rows(payload, metadata, logging.getLogger(__name__))
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Malformed Blinkit primary card in {source.name}") from exc
        if rows is None or len(rows) != len(primary) or any(not row.get("product_id") or not row.get("product_name") or not isinstance(row.get("rank"), int) or row["rank"] < 1 for row in rows):
            raise ValueError(f"Primary card fields do not match the documented mapping: {source.name}")

        resolved_loc = str(entry.get("resolved_location") or "").strip()
        if resolved_loc:
            norm_res = " ".join(re.findall(r"\w+", resolved_loc.casefold()))
            others = CONFLICTING_CITIES - {city.casefold()}
            if f" {city.casefold()} " not in f" {norm_res} " or any(f" {other} " in f" {norm_res} " for other in others):
                raise ValueError(f"Resolved location does not match requested city {city}: {resolved_loc!r}")
            pins_in_res = re.findall(r"(?<!\d)\d{6}(?!\d)", resolved_loc)
            if pins_in_res and any(p != pin for p in pins_in_res):
                raise ValueError(f"Resolved location displays conflicting PIN for {pin}: {resolved_loc!r}")

        loc_evidence = str(entry.get("location_evidence") or "").strip()
        confirmed_pin = str(entry.get("confirmed_pincode") or "").strip()
        if loc_evidence:
            ev_path = (project_root / loc_evidence).resolve()
            if not ev_path.is_relative_to(project_root.resolve()) or not ev_path.is_file() or ev_path.stat().st_size == 0:
                raise ValueError(f"Location evidence file missing or empty inside project root: {loc_evidence}")
            if confirmed_pin and confirmed_pin != pin:
                raise ValueError("confirmed_pincode must match requested pincode")

        pag_evidence = str(entry.get("pagination_evidence") or "").strip()
        pag_complete = bool(entry.get("capture_complete", False))
        if pag_complete:
            if not pag_evidence:
                raise ValueError("capture_complete=true requires a project-local pagination_evidence file")
            ev_path = (project_root / pag_evidence).resolve()
            if not ev_path.is_relative_to(project_root.resolve()) or not ev_path.is_file() or ev_path.stat().st_size == 0:
                raise ValueError(f"Pagination evidence file missing or empty inside project root: {pag_evidence}")

        captures.append(
            Capture(
                source,
                content,
                digest,
                relative,
                rows,
                resolved_location=resolved_loc,
                confirmed_pincode=confirmed_pin if loc_evidence else "",
                location_evidence=loc_evidence,
                pagination_complete=pag_complete,
                pagination_evidence=pag_evidence,
            )
        )
    return captures


def append_captures(captures: list[Capture], project_root: Path) -> int:
    """Save sources and append only previously unseen observation keys."""
    raw_csv = project_root / "data/raw/raw_listings.csv"
    if not raw_csv.is_file():
        raise ValueError("Existing raw listings CSV is required; restore it before importing")
    with raw_csv.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != RAW_LISTINGS_COLUMNS:
            raise ValueError("Raw CSV schema differs from the existing pipeline; no files were imported")
        existing = {tuple(str(row.get(k) or "") for k in KEYS) for row in reader}
    existing_hashes = {hashlib.sha256(path.read_bytes()).hexdigest() for path in (project_root / "data/raw_json").rglob("*.json")}
    if any(capture.sha256 in existing_hashes for capture in captures):
        raise ValueError("A source with identical content is already in the saved evidence")
    new_rows = []
    for capture in captures:
        if (project_root / capture.destination).exists():
            raise ValueError(f"Source destination already exists: {capture.destination}")
        for row in capture.rows:
            key = tuple(str(row.get(k) or "") for k in KEYS)
            if key not in existing:
                existing.add(key)
                new_rows.append(row)
    if not new_rows:
        raise ValueError("All observations are already present; no files were imported")
    for capture in captures:
        destination = project_root / capture.destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as file:
            file.write(capture.content)
    with raw_csv.open("a", newline="", encoding="utf-8") as file:
        csv.DictWriter(file, fieldnames=RAW_LISTINGS_COLUMNS, extrasaction="ignore").writerows(new_rows)
    _write_optional_sidecars(captures, project_root)
    return len(new_rows)


def _append_sidecar(path: Path, fieldnames: list[str], key_cols: list[str], new_records: list[dict[str, str]]) -> None:
    if not new_records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_rows: list[dict[str, str]] = []
    seen: set[tuple[str, ...]] = set()
    if path.exists() and path.stat().st_size > 0:
        with path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                existing_rows.append(row)
                seen.add(tuple(str(row.get(k, "")).strip() for k in key_cols))
    to_add = [r for r in new_records if tuple(str(r.get(k, "")).strip() for k in key_cols) not in seen]
    if not to_add and path.exists():
        return
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerows(to_add)


def _write_optional_sidecars(captures: list[Capture], project_root: Path) -> None:
    loc_rows: list[dict[str, str]] = []
    comp_rows: list[dict[str, str]] = []
    for capture in captures:
        if not capture.rows:
            continue
        meta = capture.rows[0]
        session = {k: str(meta.get(k, "")).strip() for k in SESSION}
        if capture.location_evidence and capture.confirmed_pincode:
            loc_rows.append(
                {
                    **session,
                    "location_verified": "true",
                    "confirmed_city": session["city"],
                    "confirmed_pincode": capture.confirmed_pincode,
                    "location_evidence": capture.location_evidence,
                    "resolved_location": capture.resolved_location,
                }
            )
        if capture.pagination_complete and capture.pagination_evidence:
            comp_rows.append(
                {
                    **session,
                    "completeness_verified": "true",
                    "pagination_evidence": capture.pagination_evidence,
                }
            )
    _append_sidecar(
        project_root / "data/verification/location_verifications.csv",
        SESSION + ["location_verified", "confirmed_city", "confirmed_pincode", "location_evidence", "resolved_location"],
        SESSION,
        loc_rows,
    )
    _append_sidecar(
        project_root / "data/verification/session_completeness.csv",
        SESSION + ["completeness_verified", "pagination_evidence"],
        SESSION,
        comp_rows,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, help="User-supplied JSON manifest")
    parser.add_argument("--confirm", action="store_true", help="Save validated JSON and append observations")
    args = parser.parse_args()
    root = get_project_root()
    try:
        captures = prepare_manifest(args.manifest.resolve(), root)
        for capture in captures:
            print(f"{capture.destination}: {len(capture.rows)} primary products; SHA-256 {capture.sha256}")
        print("Manifest locations and source positions are unverified; no live collection is performed.")
        if args.confirm:
            print(f"Appended {append_captures(captures, root)} observations. Run process, analyse and report next.")
        else:
            print("Preview only. Add --confirm to save the supplied sources and append observations.")
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
