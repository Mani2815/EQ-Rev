# Business insights validation

The dashboard and reports use the same processed dataset and analytics functions.

Product, price, MRP, pack text and position are extracted from saved responses; city/PIN identify requested locations and are not independently verified. Source positions are provisional, not UI-verified ranks. Pack-normalised prices are reported only within their own dimension: INR/L for volume and INR/kg for weight. A kilogram is never converted to a litre.

Confirmed cross-platform price comparisons require an exact normalised product identity, pack quantity and unit, independently confirmed delivery PIN and city, and capture date on both platforms. Other observed brand or assortment overlap is labelled as observation evidence, not an exact SKU match.

Ranking visibility requires complete sessions with every rank within the relevant top-K independently verified against the UI. Logged success alone is insufficient. Partial or blocked captures are retained for exploration but are not evidence for confirmed top-three or top-ten metrics. Missing sponsored metadata is labelled `unknown`, never organic.

Coverage is observational: Blinkit is represented only in Bengaluru in this evidence set, and one Bengaluru Blinkit session is partial following HTTP 429. Zepto has observations across the five represented cities. Absence in collected results does not prove catalogue absence, market share, sales, or platform-wide availability.
