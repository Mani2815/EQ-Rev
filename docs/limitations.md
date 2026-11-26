# Evidence limitations

- The local collection has saved Zepto responses associated with five requested cities, and Blinkit responses associated with Bengaluru only. Requested PINs and cities are not independently confirmed delivery locations.
- A Blinkit capture for requested PIN 560038 was interrupted by HTTP 429 after two response files were saved. The partial observations remain available. No bypass or retry is used.
- The saved Blinkit 560038 responses contain 12 primary product observations each (24 total). The collection log retains the `blocked` status and the HTTP 429 reason. No automated collection is authorised by this workflow: keep the block for at least 24 hours after the event, and require explicit user approval and a single-PIN pilot before any later retry. Live collection remains disabled.
- Blinkit has no captured responses for Chennai 600017/600040, Delhi 110001/110016, Hyderabad 500081/500034, or Mumbai 400050/400076 in the configured locations. Nor are there captures for the separately requested PINs Chennai 600001, Hyderabad 500001 or Mumbai 400001. These are uncollected, not zero marketplace inventory; any new PINs must be supplied and confirmed by the user.
- Collection-log success does not prove complete pagination. Some saved Zepto pages indicate more results. Captured results are not the entire search result or marketplace catalogue.
- Source-reported positions are provisional. There is no independent UI-rank verification in the current dataset. No confirmed top-three, top-ten or ranking-based competitive conclusions can be drawn from it.
- Missing sponsorship metadata is unknown, not organic. Advertising spend, conversions and sales are unavailable, so advertising ROI cannot be measured.
- Weight (g/kg) and volume (ml/L) are separate dimensions. No mass-to-volume conversion is assumed.
- Confirmed cross-platform price comparison requires verified delivery location, exact normalised product identity and pack, matching capture date and valid prices. The current evidence does not establish eligible matches.
- Listing prices and discounts are point-in-time observations, not measures of sales, demand, promotional effectiveness, margin or market share.
