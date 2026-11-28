"""Attach explicitly reviewed local ranking, session and location evidence.

Sidecars are optional. The pipeline checks the supplied assertion and file
existence; a human reviewer remains responsible for the evidence's contents.
"""
from __future__ import annotations

import csv
from pathlib import Path
import pandas as pd

SESSION = ["platform", "city", "pincode", "keyword", "scrape_ts"]
LOCATION_SIDECAR_COLS = SESSION + ["location_verified", "confirmed_city", "confirmed_pincode", "location_evidence", "resolved_location"]
COMPLETENESS_SIDECAR_COLS = SESSION + ["completeness_verified", "pagination_evidence"]


def append_sidecar(path: Path, fieldnames: list[str], key_cols: list[str], new_records: list[dict[str, str]]) -> None:
    """Append unique sidecar verification records by session key without overwriting prior entries."""
    if not new_records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[tuple[str, ...]] = set()
    if path.exists() and path.stat().st_size > 0:
        with path.open("r", newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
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


def record_session_sidecars(
    project_root: Path,
    loc_rows: list[dict[str, str]],
    comp_rows: list[dict[str, str]],
) -> None:
    """Persist location and session-completeness sidecars under data/verification/."""
    append_sidecar(project_root / "data/verification/location_verifications.csv", LOCATION_SIDECAR_COLS, SESSION, loc_rows)
    append_sidecar(project_root / "data/verification/session_completeness.csv", COMPLETENESS_SIDECAR_COLS, SESSION, comp_rows)


def _evidence_file(root: Path, value: str) -> bool:
    if not value: return False
    base = root.resolve()
    candidate = (base / value).resolve()
    return candidate.is_relative_to(base) and candidate.is_file() and candidate.stat().st_size > 0


def _read(path: Path, required: list[str]) -> pd.DataFrame:
    data = pd.read_csv(path, dtype=str, keep_default_na=False)
    if not set(required).issubset(data.columns):
        raise ValueError(f"Verification sidecar {path.name} is missing required columns: {', '.join(sorted(set(required) - set(data.columns)))}")
    return data


def _apply(df: pd.DataFrame, sidecar: pd.DataFrame, keys: list[str], label: str):
    if sidecar.duplicated(keys).any():
        raise ValueError(f"{label} contains duplicate evidence keys")
    lookup: dict[tuple[str, ...], list[int]] = {}
    for idx, row in df.iterrows():
        key = tuple(str(row[key]).strip() for key in keys)
        lookup.setdefault(key, []).append(idx)
    for _, row in sidecar.iterrows():
        key = tuple(str(row[field]).strip() for field in keys)
        if any(not value for value in key) or key not in lookup:
            raise ValueError(f"{label} contains an evidence key not present in the processed observations")
        yield row, lookup[key]


def attach_reviewed_evidence(df: pd.DataFrame, project_root: Path, collection_log: pd.DataFrame | None = None) -> pd.DataFrame:
    """Apply optional user-reviewed sidecars without changing source positions."""
    out = df.copy().reset_index(drop=True)
    folder = project_root / "data/verification"
    rank_path = folder / "ui_rank_verifications.csv"
    if rank_path.exists():
        keys = SESSION + ["product_id", "rank"]
        entries = _read(rank_path, keys + ["ui_verified_rank", "ranking_verified", "ui_rank_evidence"])
        # Rank fields can have numeric formatting differences such as 1 and 1.0.
        for frame in (out, entries):
            frame["rank"] = pd.to_numeric(frame["rank"], errors="coerce")
        entries["rank"] = entries["rank"].map(lambda x: f"{x:g}" if pd.notna(x) else "")
        temp = out.copy()
        temp["rank"] = temp["rank"].map(lambda x: f"{x:g}" if pd.notna(x) else "")
        for row, indexes in _apply(temp, entries, keys, rank_path.name):
            verified = str(row.ranking_verified).strip().lower() == "true"
            rank = pd.to_numeric(row.ui_verified_rank, errors="coerce")
            if not verified or pd.isna(rank) or rank <= 0 or float(rank) % 1 or not _evidence_file(project_root, row.ui_rank_evidence):
                raise ValueError("UI rank verification requires a positive integer, true flag and non-empty project-local evidence file")
            out.loc[indexes, "ui_verified_rank"] = int(rank)
            out.loc[indexes, "ranking_verified"] = True
            out.loc[indexes, "rank_verification_status"] = "verified"
            out.loc[indexes, "ui_rank_evidence"] = row.ui_rank_evidence
    sessions = folder / "session_completeness.csv"
    if sessions.exists():
        entries = _read(sessions, SESSION + ["completeness_verified", "pagination_evidence"])
        blocked_keys = set()
        if collection_log is not None and not collection_log.empty and set(SESSION + ["status"]).issubset(collection_log.columns):
            blocked = collection_log[collection_log.status.astype(str).str.lower().isin(["blocked", "failed"])]
            blocked_keys = {tuple(str(row[key]).strip() for key in SESSION) for _, row in blocked.iterrows()}
        for row, indexes in _apply(out, entries, SESSION, sessions.name):
            key = tuple(str(row[field]).strip() for field in SESSION)
            if key in blocked_keys:
                raise ValueError("A blocked or failed capture cannot be marked complete")
            if str(row.completeness_verified).strip().lower() != "true" or not _evidence_file(project_root, row.pagination_evidence):
                raise ValueError("Session completeness requires a true flag and non-empty project-local pagination evidence")
            out.loc[indexes, "capture_status"] = "complete"
            out.loc[indexes, "pagination_evidence"] = row.pagination_evidence
    locations = folder / "location_verifications.csv"
    if locations.exists():
        entries = _read(locations, SESSION + ["location_verified", "confirmed_city", "confirmed_pincode", "location_evidence"])
        for row, indexes in _apply(out, entries, SESSION, locations.name):
            resolved = str(row.get("resolved_location", "")).strip()
            if resolved:
                norm_res = " ".join(resolved.casefold().split())
                if row.city.strip().casefold() not in norm_res and not (row.city.strip().casefold() == "bengaluru" and "bangalore" in norm_res):
                    raise ValueError("Resolved location conflicts with requested city")
            if (str(row.location_verified).strip().lower() != "true" or row.confirmed_city.strip().casefold() != row.city.strip().casefold()
                    or row.confirmed_pincode.strip() != row.pincode.strip() or not _evidence_file(project_root, row.location_evidence)):
                raise ValueError("Location verification needs matching confirmed city/PIN, true flag and non-empty project-local evidence")
            out.loc[indexes, "confirmed_pincode"] = row.confirmed_pincode
            out.loc[indexes, "location_verification_status"] = "verified"
            out.loc[indexes, "location_evidence"] = row.location_evidence
            if resolved:
                out.loc[indexes, "resolved_location"] = resolved
    return out
