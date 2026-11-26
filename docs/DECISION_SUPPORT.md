# Decision-support definitions

The same `analytics.decision_support` tables feed the dashboard, analytics CSV exports, Excel and Word reports. All figures refer to the active filtered dataset; capture sessions are identified by platform, requested city, requested PIN, keyword and capture time.

- **Observed placements:** count of retained product observations per brand and platform. Placement share uses the count of selected observations on that platform; session coverage is distinct selected sessions containing the brand divided by all selected sessions on that platform. These are descriptive, not market share.
- **Verified top-K visibility:** percentage of complete sessions with a brand in positions 1–K. Eligibility requires independent UI-verified integer ranks covering each position 1–K exactly once. Numerator and denominator are exported. Filtering may remove positions and disqualify a session. Current evidence has no eligible sessions.
- **Source rank bands:** source-reported positions 1–3, 4–10, 11–20 and 21+; provisional even when a position is available.
- **Discount:** `(MRP − selling price) / MRP`, restricted to positive MRP and positive prices no greater than MRP. Missing MRP is not imputed.
- **Unit price:** observed selling price divided by parsed total quantity; ₹/L and ₹/kg remain separate. A pack bundle uses its total quantity. Product differences and capture locations limit comparability.
- **Sponsored evidence:** positive markers, confirmed organic and unknown are separate categories. There is no inferred advertising ROI.
- **Assortment breadth:** distinct source product identifiers per platform and brand. IDs are platform-specific and do not establish exact cross-platform matches or catalogue completeness.
- **City coverage:** requested-location counts are descriptive only. A city-brand comparison heatmap requires at least two independently confirmed delivery cities for a platform; cells for uncaptured city/platform combinations are missing, not zero.
- **Cross-platform price gap:** exact normalised product name, brand, machine variant, unit and quantity, same confirmed delivery PIN and city, same UTC date, positive prices. Gap = Blinkit minus Zepto; product matching is conservative and still subject to source naming ambiguity. A verified PIN must be recorded independently.
- **City-level product pricing:** same platform, source product ID, product name, pack and capture date, across at least two independently verified cities. Price is the median of observed prices in each city.
- **Position matrix:** shown only within one complete search session with verified UI positions 1–10, a verified delivery location, at least two brands, and one measurement unit at a time. It is exploratory and does not prove product equivalence or market share.
- **Commercial findings and opportunities:** a single deterministic engine prioritises eligible matched-price and comparable-pack findings, independently verified visibility, observed sponsored placements, provisional source positions, displayed discounts and observed assortment. The recommendations table is projected directly from those same findings. The relative order reflects evidence quality and actionability; no monetary opportunity score, revenue, conversion or advertising ROI is inferred.

All 25 saved responses and collection logs were inspected locally. Location and UI rank verification remain pending; many capture sessions are partial. See `REVERSE_ENGINEERING_VALIDATION.md` and `limitations.md` for provenance and coverage.
