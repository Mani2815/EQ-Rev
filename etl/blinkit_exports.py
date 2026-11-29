"""Repeatable Blinkit manual-import auditing and per-city clean CSV exports."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

import pandas as pd

from etl.parse_raw import _extract_blinkit_rows
from utils.logging_config import get_logger

AUDIT_COLUMNS = [
    "source_file",
    "sha256",
    "schema_valid",
    "primary_cards",
    "rank_min",
    "rank_max",
    "pagination_complete",
    "city",
    "pincode",
    "capture_timestamp_utc",
    "import_timestamp_utc",
    "verification_status",
    "already_imported",
    "import_status",
    "destination_raw_json",
    "metadata_notes",
]

MANUAL_JSON_NAME_RE = re.compile(r"_[0-9a-f]{16}\.json$", re.IGNORECASE)
IGNORED_ROOT_JSONS = {"manifest.json", "package.json", "tsconfig.json"}


def blinkit_city_slug(city: str) -> str:
    """Convert a verified city label into a safe lowercase CSV filename slug."""
    return re.sub(r"[^a-z0-9]+", "_", str(city).strip().lower()).strip("_")


def export_blinkit_city_csvs(
    df_clean: pd.DataFrame,
    project_root: Path,
    output_dir: Path | None = None,
) -> list[Path]:
    """Export unified and per-city Blinkit CSVs from cleaned observations only."""
    logger = get_logger("etl.blinkit_exports")
    blinkit_dir = output_dir or (project_root / "data" / "processed" / "blinkit")
    blinkit_dir.mkdir(parents=True, exist_ok=True)
    gitkeep = blinkit_dir / ".gitkeep"
    if not gitkeep.exists():
        gitkeep.touch()


    if df_clean.empty or "platform" not in df_clean.columns:
        return []

    blinkit_df = df_clean[df_clean["platform"].astype(str).str.lower().eq("blinkit")].copy()
    if blinkit_df.empty:
        logger.info("No Blinkit observations in cleaned dataset; skipped city CSV creation.")
        return []

    sort_cols = [c for c in ("city", "pincode", "scrape_ts", "rank", "product_id") if c in blinkit_df.columns]
    if sort_cols:
        blinkit_df = blinkit_df.sort_values(sort_cols, na_position="last").reset_index(drop=True)

    written: list[Path] = []
    all_cities_path = blinkit_dir / "blinkit_all_cities.csv"
    blinkit_df.to_csv(all_cities_path, index=False)
    written.append(all_cities_path)

    for city, city_df in blinkit_df.groupby("city", sort=True):
        slug = blinkit_city_slug(str(city))
        if not slug or city_df.empty:
            continue
        city_path = blinkit_dir / f"blinkit_{slug}.csv"
        city_df.to_csv(city_path, index=False)
        written.append(city_path)

    logger.info(
        "Exported %d Blinkit processed CSV file(s) covering %d rows -> %s",
        len(written),
        len(blinkit_df),
        blinkit_dir,
    )
    return written


def _load_staging_metadata(project_root: Path) -> dict[str, dict[str, str]]:
    """Load non-fabricated capture metadata from staging CSV and manifests."""
    meta_by_file: dict[str, dict[str, str]] = {}

    mapping_csv = project_root / "EQREV_Blinkit_Manual_Captures_Staging" / "capture_mapping.csv"
    if mapping_csv.is_file():
        with mapping_csv.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                fname = str(row.get("file", "")).strip()
                if fname:
                    meta_by_file[fname] = {
                        "city": str(row.get("city", "")).strip(),
                        "pincode": str(row.get("pincode", "")).strip(),
                        "capture_timestamp_utc": str(row.get("capture_timestamp_utc", "")).strip(),
                    }

    manifests_dir = project_root / "data" / "manual_imports" / "blinkit" / "manifests"
    if manifests_dir.is_dir():
        for manifest_path in sorted(manifests_dir.glob("*.json")):
            try:
                doc = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            for entry in doc.get("captures", []) if isinstance(doc, dict) else []:
                if not isinstance(entry, dict):
                    continue
                fname = Path(str(entry.get("file", "")).strip()).name
                if fname:
                    meta_by_file[fname] = {
                        "city": str(entry.get("city", "")).strip(),
                        "pincode": str(entry.get("pincode", "")).strip(),
                        "capture_timestamp_utc": str(entry.get("capture_timestamp", "")).strip(),
                    }
    return meta_by_file


def _inspect_blinkit_json(path: Path) -> tuple[bool, int, int | None, int | None, bool, str]:
    """Validate Blinkit search payload shape using the existing parser."""
    try:
        payload = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, 0, None, None, False, f"Invalid JSON: {exc}"

    meta = {
        "platform": "blinkit",
        "city": "",
        "pincode": "",
        "keyword": "liquid detergent",
        "scrape_ts": "",
        "raw_json_file": path.name,
    }
    rows = _extract_blinkit_rows(payload, meta, logging.getLogger("etl.blinkit_exports.parser"))
    if rows is None or not rows:
        return False, 0, None, None, False, "Missing is_success=true, response.snippets, or primary product cards"

    ranks = [r["rank"] for r in rows if isinstance(r.get("rank"), int)]
    rank_min = min(ranks) if ranks else None
    rank_max = max(ranks) if ranks else None
    next_url = bool(((payload.get("response") or {}).get("pagination") or {}).get("next_url"))
    return True, len(rows), rank_min, rank_max, not next_url, ""


def write_blinkit_manual_import_audit(
    project_root: Path,
    audit_path: Path | None = None,
) -> tuple[Path, pd.DataFrame]:
    """Audit manual Blinkit JSON candidates and imported SHA-256 captures without guessing metadata."""
    target_audit = audit_path or (project_root / "data" / "manual_imports" / "blinkit" / "import_audit.csv")
    manifests_dir = target_audit.parent / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    manifests_keep = manifests_dir / ".gitkeep"
    if not manifests_keep.exists():
        manifests_keep.touch()

    raw_json_dir = project_root / "data" / "raw_json"
    existing_by_hash: dict[str, Path] = {}
    if raw_json_dir.is_dir():
        for raw_file in sorted(raw_json_dir.rglob("*.json")):
            digest = hashlib.sha256(raw_file.read_bytes()).hexdigest()
            existing_by_hash[digest] = raw_file

    meta_by_file = _load_staging_metadata(project_root)
    candidates: list[Path] = []
    staging_dir = project_root / "EQREV_Blinkit_Manual_Captures_Staging"
    if staging_dir.is_dir():
        candidates.extend(
            p for p in sorted(staging_dir.glob("*.json")) if p.name not in {"manifest_template.json", "confirmed_manifest.json"}
        )
    for root_json in sorted(project_root.glob("*.json")):
        if root_json.name not in IGNORED_ROOT_JSONS and root_json.name != "manifest_template.json":
            candidates.append(root_json)

    blinkit_raw_dir = raw_json_dir / "blinkit"
    if blinkit_raw_dir.is_dir():
        for raw_file in sorted(blinkit_raw_dir.rglob("*.json")):
            if MANUAL_JSON_NAME_RE.search(raw_file.name):
                candidates.append(raw_file)

    if not candidates and target_audit.is_file():
        return target_audit, pd.read_csv(target_audit).fillna("")

    import_times = {}
    timestamps = project_root / "data/manual_imports/blinkit/import_timestamps.csv"
    if timestamps.exists():
        with timestamps.open(newline="", encoding="utf-8") as fh:
            import_times = {row["raw_json_file"]: row["import_timestamp_utc"] for row in csv.DictReader(fh)}
    rows: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    seen_paths: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen_paths or not path.is_file():
            continue
        seen_paths.add(resolved)

        sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha256 in seen_hashes:
            continue
        seen_hashes.add(sha256)
        schema_valid, cards, rank_min, rank_max, pag_complete, schema_err = _inspect_blinkit_json(path)
        imported_dest = existing_by_hash.get(sha256)
        already_imported = imported_dest is not None

        city = ""
        pincode = ""
        capture_ts = ""
        notes: list[str] = []
        if schema_err:
            notes.append(schema_err)

        if already_imported and imported_dest is not None:
            rel_parts = imported_dest.relative_to(project_root).parts
            if len(rel_parts) >= 5 and rel_parts[0] == "data" and rel_parts[1] == "raw_json" and rel_parts[2] == "blinkit":
                city = rel_parts[3]
                pincode = rel_parts[4]
                ts_prefix = imported_dest.name.split("_", 1)[0]
                if re.fullmatch(r"\d{8}T\d{6}Z", ts_prefix):
                    capture_ts = f"{ts_prefix[:4]}-{ts_prefix[4:6]}-{ts_prefix[6:8]}T{ts_prefix[9:11]}:{ts_prefix[11:13]}:{ts_prefix[13:15]}Z"
            meta = meta_by_file.get(path.name, {})
            if meta:
                capture_ts = meta.get("capture_timestamp_utc", "")
            status = "imported"
            notes.append("Reference PIN and UI ranking unverified; capture timestamp unknown")
            if not pag_complete:
                notes.append("Pagination incomplete (pagination.next_url present)")
        else:
            meta = meta_by_file.get(path.name, {})
            city = meta.get("city", "")
            pincode = meta.get("pincode", "")
            capture_ts = meta.get("capture_timestamp_utc", "")
            has_pin = bool(re.fullmatch(r"\d{6}", pincode))
            has_city = bool(city)
            has_ts = bool(capture_ts and capture_ts.endswith("Z"))
            if not schema_valid:
                status = "invalid_schema"
            elif has_city and has_pin and has_ts:
                status = "validated_ready"
            else:
                status = "pending_metadata"
                missing_fields = [
                    name
                    for name, present in (
                        ("city", has_city),
                        ("6-digit pincode", has_pin),
                        ("capture_timestamp_utc", has_ts),
                    )
                    if not present
                ]
                notes.append("Missing verified " + ", ".join(missing_fields) + " in capture_mapping.csv / manifest")
            if schema_valid and not pag_complete:
                notes.append("Partial pagination (pagination.next_url present)")

        rows.append(
            {
                "source_file": path.relative_to(project_root).as_posix() if path.is_relative_to(project_root) else str(path),
                "sha256": sha256,
                "schema_valid": schema_valid,
                "primary_cards": cards,
                "rank_min": rank_min,
                "rank_max": rank_max,
                "pagination_complete": pag_complete,
                "city": city,
                "pincode": pincode,
                "capture_timestamp_utc": capture_ts,
                "import_timestamp_utc": import_times.get(imported_dest.relative_to(project_root).as_posix(), "") if imported_dest else "",
                "verification_status": "location and UI rank unverified",
                "already_imported": already_imported,
                "import_status": status,
                "destination_raw_json": imported_dest.relative_to(project_root).as_posix() if imported_dest else "",
                "metadata_notes": "; ".join(notes),
            }
        )

    audit_df = pd.DataFrame(rows, columns=AUDIT_COLUMNS)
    target_audit.parent.mkdir(parents=True, exist_ok=True)
    audit_df.to_csv(target_audit, index=False)
    return target_audit, audit_df
