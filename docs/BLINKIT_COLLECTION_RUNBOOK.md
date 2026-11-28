# Blinkit Playwright Collection & Access-Resumption Runbook

This runbook documents the browser verification, preflight diagnostics, written authorisation configuration, and cautious access-resumption workflow for `collectors/blinkit.py` and `collectors/run_collect.py`.

## 1. Preflight Diagnostic & Chromium `about:blank` Verification

Before attempting live collection, run the non-destructive preflight diagnostic (never sends requests to Blinkit or Zepto):

```bash
python run_pipeline.py --stage collect --preflight --platform blinkit --city Chennai Delhi Hyderabad Mumbai
```

The diagnostic reports:

1. **Playwright & Chromium status** — verifies `playwright` importability and launches headless Chromium against `about:blank` before closing page, context, and browser cleanly.
2. **Written platform authorisation** — evaluates `evaluate_platform_authorisation()` in `utils/config.py`.
3. **Pending target PINs** — checks enabled locations (`config/locations.yaml`) and keywords (`config/keywords.yaml`) against `data/processed/collection_log.csv` (skipping completed sessions like Bengaluru `560034` and all 10 Zepto PINs).
4. **Historical block records** — surfaces any logged `status == "blocked"` entries in `data/processed/collection_log.csv` (including Blinkit Bengaluru `560038` on `2026-11-26T15:16:55Z`, HTTP `429 received from https://blinkit.com/v5/carts`).

## 2. Authorised Live Collection Requirements

Live collection does not run during `python run_pipeline.py --stage all`. It executes only when explicit written permission is configured locally in the gitignored `config/authorisation.local.yaml` (never store secrets or fake references in committed files):

```yaml
collection:
  written_authorisation_confirmed: true
  written_authorisation_ref: "<written-approval-reference-id>"
  written_authorisation_file: "docs/<optional-local-approval-file>"
```

## 3. Failure & Block Classification Logic

`collectors/base.py`, `collectors/blinkit.py`, and `collectors/run_collect.py` classify errors by endpoint and scope:

- **`search_api_rate_limit` / `captcha_challenge` (scope=`platform`):** HTTP `403`/`429` on `/v1/layout/search`, top-level document navigation `403`/`429`, or CAPTCHA/bot-challenge walls abort immediately with `status="blocked"`, zero retries, enforce `max(24h, Retry-After)` cooldown, and block platform-wide retries in `load_blocked_platforms()` until genuine renewal (`--resume-after-access-renewal`).
- **`unrelated_endpoint_rate_limit` (scope=`endpoint_session`):** Non-search endpoint HTTP `403`/`429` (such as Bengaluru `560038` `https://blinkit.com/v5/carts` logged on `2026-11-26T15:16:55Z`) still respects HTTP `429` and `Retry-After` headers cleanly at runtime (`status="blocked"`, zero bypass), while `load_blocked_platforms()` scopes that block strictly to the logged `(platform, pincode, keyword)` session rather than blocking unrelated cities (`Chennai`, `Delhi`, `Hyderabad`, `Mumbai`) platform-wide.
- **`location_selection_failure`, `parsing_error`, and `browser_error` (per-PIN only):** Delivery verification mismatches, missing location suggestions, empty/malformed product cards, and Playwright timeouts log `status="failed"` with explicit `error_category` and **never** permanently block unrelated locations.

## 4. Resuming Safely After a Platform-Wide Block or Expired Endpoint Cooldown

Historical `blocked` records in `data/processed/collection_log.csv` are **preserved permanently** and `--force` intentionally never clears a Blinkit block.

Only after **all four** conditions below are satisfied can authorised collection resume for uncollected cities (`Chennai`, `Delhi`, `Hyderabad`, `Mumbai`):

1. Written platform authorisation is configured (`written_authorisation_confirmed: true` + verifiable `written_authorisation_ref`).
2. Renewed access has been explicitly confirmed and referenced in gitignored `config/authorisation.local.yaml`:
   ```yaml
   collection:
     renewed_access_confirmed: true
     renewed_access_ref: "<renewed-access-confirmation-ref>"
   ```
3. At least **24 hours** have elapsed since the latest recorded `blocked` timestamp in `collection_log.csv`.
4. The operator passes the explicit `--resume-after-access-renewal` flag alongside `--city`:
   ```bash
   python run_pipeline.py --stage all --collect-if-authorized --resume-after-access-renewal \
     --platform blinkit --city Chennai Delhi Hyderabad Mumbai
   ```

Even when resumed, previously blocked PIN sessions (such as Bengaluru `560038`) stay skipped unless explicitly targeted as a single-PIN pilot (`--pincode 560038 --force`), and any new HTTP `403`/`429` or challenge immediately aborts the run without retrying.
