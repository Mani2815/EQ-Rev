# Saved-response validation

The local evidence contains 25 JSON files: five Blinkit responses under the requested Bengaluru locations and twenty Zepto responses under five requested cities. File paths identify requested locations, not confirmed delivery locations. The Blinkit 560038 collection log records HTTP 429 even though two responses were saved; those observations are partial.

Blinkit payloads contain `response.snippets`; 60 observed snippets use `product_card_snippet_type_2`. Only those cards are extracted. Product identity, title, pack and price are taken from card fields and cart-item fallbacks; `tracking.common_attributes.product_position` is a source-reported position. `badge=AD`, `ads_type=monet_product_listing` and observed ad overlays provide positive sponsored evidence. Lack of a marker is unknown. Pagination objects appear in the five saved Blinkit files; they do not establish end-of-results coverage.

Zepto product rows come from `layout` widgets with `widgetId=PRODUCT_GRID`, under `data.resolver.data.items`. Prices are converted from paise to INR, and the source zero-based item position is converted to a one-based candidate position. Positive ad markers are retained; absence does not prove organic placement. Sampled pages report `hasReachedEnd=false`, so those sessions cannot be called complete searches.

No independent customer-visible ranking or delivery-location verification has been established from these saved responses. Both remain pending. These mappings describe observed data structures, not the platforms' proprietary ranking algorithms. Timestamps originate from capture filenames and do not independently establish marketplace event time.
