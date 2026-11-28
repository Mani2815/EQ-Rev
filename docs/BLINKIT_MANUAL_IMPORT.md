# Manually supplied Blinkit response import

This is the manifest-based adaptation of the saved-response importer. It makes no network requests. Supply only Blinkit JSON responses you are permitted to use. The manifest tags each source with its **requested** city, PIN, keyword and capture time; these labels do not independently verify the delivery location or customer-visible rankings.

Create a UTF-8 JSON manifest alongside your files. The values below are placeholders: replace them with actual filenames and metadata from your own captures.

```json
{
  "captures": [
    {
      "file": "your-response.json",
      "city": "Chennai",
      "pincode": "600001",
      "keyword": "liquid detergent",
      "capture_timestamp": "2026-11-26T12:00:00Z"
    }
  ]
}
```

The PIN must be a six-digit string; the keyword must appear in `config/keywords.yaml`; timestamps must be UTC with whole-second precision. File paths are relative to the manifest, or absolute. Supported cities are Chennai, Delhi, Hyderabad and Mumbai. Multiple captures can be listed in one manifest. Optional manifest verification fields (`resolved_location`, `confirmed_pincode`, `location_evidence`, `capture_complete`, `pagination_evidence`) are accepted only when `resolved_location` agrees with the requested city/PIN and referenced evidence files exist inside the project; otherwise captures remain `unverified` and `partial`.

Preview the validated import before writing:

```bash
python -m etl.import_saved --manifest /path/to/manifest.json
```

After reviewing the preview, repeat the command with `--confirm`. The importer requires the existing raw CSV, rejects files whose response or primary-product-card structure does not match `docs/api_mapping.md`, checks content hashes and observation keys, stores each supplied source JSON under the ignored `data/raw_json/` directory, and appends new raw observations with a `raw_json_file` link. It never overwrites an existing source file or invents missing products. Manifests and raw responses may contain sensitive information and must not be committed or redistributed without review.

After a confirmed import, run `python run_pipeline.py --stage process`, `--stage analyse`, and `--stage report`. Captures remain partial and their locations and UI ranks unverified. Do not use `--stage collect`; live collection remains disabled.
