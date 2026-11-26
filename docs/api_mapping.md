# API Mapping (Phase 1)

**Evidence qualification:** The city and PIN in saved file paths are requested locations, not independently confirmed delivery locations. Source positions are candidate positions; UI verification is pending. A successful collector log does not establish complete pagination. Sponsored markers support positive detection; absent metadata is unknown. See `REVERSE_ENGINEERING_VALIDATION.md`.

All endpoints, parameters, pagination mechanics, and JSON paths below were derived exclusively from real HTTP JSON responses captured via Playwright (`page.on("response")`) in normal Chromium sessions.

---

## 1. Blinkit

### Search Endpoint & Pagination
- **Base URL:** `https://blinkit.com`
- **Search URL Pattern:** `POST https://blinkit.com/v1/layout/search`
- **Initial Request Query Params:**
  - `q`: search query string (e.g. `liquid detergent`)
  - `search_type`: `type_to_search`
- **Pagination:** Scroll-triggered `POST` to `response.pagination.next_url`, e.g.:
  `/v1/layout/search?offset=12&limit=12&actual_query=liquid+detergent&page_index=1&q=liquid+detergent&search_count=104&...`
  - Page 0 returns 12 product cards; scrolling triggers `offset=12&limit=12` (ranks 13–24) and `offset=24&limit=12` (ranks 25–36).
- **Location Flow Observed:**
  - `GET https://blinkit.com/location/autoSuggest?query=...`
  - `GET https://blinkit.com/location/info?place_id=...`
  - `GET https://blinkit.com/visibility?latitude=...&longitude=...`
- **Response Validation Shape:**
  - Top-level dict with `is_success == True`, `response` dict containing `snippets` (list).
  - Product items are `snippets[i]` where `widget_type == "product_card_snippet_type_2"` (`snippets[0]` on page 0 is `image_text_vr_type_header`).

### Field Mapping (`snippets[i]`)

| Target Field | Primary JSON Path | Fallback / Notes |
|---|---|---|
| `product_id` | `data.identity.id` | Also `data.product_id` or `data.atc_action.add_to_cart.cart_item.product_id` |
| `product_name` | `data.name.text` | Also `data.display_name.text` or `data.atc_action.add_to_cart.cart_item.product_name` |
| `brand_raw` | `data.brand_name.text` | Also `data.atc_action.add_to_cart.cart_item.brand` or `tracking.common_attributes.brand` |
| `price` | `data.atc_action.add_to_cart.cart_item.price` (numeric INR) | Fallback: `data.normal_price.text` (e.g. `"₹879"`), `tracking.common_attributes.price` |
| `mrp` | `data.atc_action.add_to_cart.cart_item.mrp` (numeric INR) | Fallback: `data.mrp.text` or `tracking.common_attributes.mrp`. **Flagged:** `data.mrp` is `null` when price equals MRP (31/36 populated in sample); `cart_item.mrp` was 36/36 populated. |
| `pack_size_raw` | `data.variant.text` (e.g. `"5 kg"`, `"800 g"`, `"1 ltr"`) | Fallback: `data.atc_action.add_to_cart.cart_item.unit` |
| `in_stock` | `(not bool(data.is_sold_out)) and (data.inventory > 0)` | Also `data.product_state == "available"`. **Flagged:** No sold-out item appeared in the initial 36-item sample (`is_sold_out` was `false` on all 36). |
| `is_sponsored` | `tracking.common_attributes.badge == "AD"` or `tracking.common_attributes.ads_type == "monet_product_listing"` | Also confirmed by `data.overlay_badges[*].image.url` containing `ad_without_bg.png` and `tracking.impression_map.overlay_badges` containing `"ad"`. |
| `rank` | `int(tracking.common_attributes.product_position)` | Source-reported position; no independent UI verification. |

---

## 2. Zepto

### Search Endpoint & Pagination
- **Base URL:** `https://www.zepto.com`
- **Search Gateway:** `https://bff-gateway.zepto.com`
- **Search URL Pattern:** `GET https://bff-gateway.zepto.com/search-federator-service/api/v1/search`
- **Query Params:**
  - `query`: search term (e.g. `liquid detergent`)
  - `mode`: `SHOW_ALL_RESULTS` (on `/search?query=...`) or `AUTOSUGGEST`
  - `pageNumber`: integer `0`, `1`, `2`, ...
- **Pagination:** Scroll-triggered `GET` incrementing `pageNumber` using `nextPageParams.pageNumber` until `hasReachedEnd == true` or target count reached.
  - Page 0 returns `pageProductCount: 30` items (`totalProductCount: 200`).
- **Location Flow Observed:**
  - `GET https://bff-gateway.zepto.com/api/v1/maps/place/autocomplete/?place_name=...`
  - `GET https://bff-gateway.zepto.com/api/v1/maps/place/details/?place_id=...`
  - `GET https://bff-gateway.zepto.com/api/v1/user/customer/address/location?latitude=...&longitude=...`
  - `GET https://bff-gateway.zepto.com/lms/api/v2/get_page?latitude=...&longitude=...&page_type=HOME...`
- **Response Validation Shape:**
  - Top-level dict containing `layout` (list of widget dicts), `currentPage` (int), `pageProductCount` (int), `hasReachedEnd` (bool).
  - Product items live inside `layout[w].data.resolver.data.items` for widgets where `widgetId == "PRODUCT_GRID"`.

### Field Mapping (`items[i]`)

| Target Field | Primary JSON Path | Fallback / Notes |
|---|---|---|
| `product_id` | `productResponse.productVariant.id` (or `productResponse.id` / `productResponse.product.id`) | Use `productResponse.productVariant.id` (variant SKU ID) or `productResponse.id` (store-variant ID). Wait: `productResponse.productVariant.id` is consistent per pack variant across stores, whereas `productResponse.id` is store-specific (`objectId`). Documented: use `productResponse.productVariant.id` with fallback `productResponse.id`. |
| `product_name` | `productResponse.product.name` | String |
| `brand_raw` | `productResponse.product.brand` | May contain trailing whitespace (e.g. `"SafeWash "`); cleaned in Phase 4. |
| `price` | `productResponse.discountedSellingPrice / 100.0` | Fallback: `productResponse.sellingPrice / 100.0`. **Flagged:** Zepto stores prices as integer **paise** (e.g. `9900` = ₹99.00). |
| `mrp` | `productResponse.mrp / 100.0` | Fallback: `productResponse.productVariant.mrp / 100.0` (integer **paise**). |
| `pack_size_raw` | `productResponse.productVariant.formattedPacksize` (e.g. `"1 pack (800 g)"`, `"1 pack (2 L or 1.8 L)"`) | Fallback: `f"{packsize} {unitOfMeasure}"` from `productVariant.packsize` & `productVariant.unitOfMeasure`. |
| `in_stock` | `(not bool(productResponse.outOfStock)) and (productResponse.availableQuantity > 0)` | **Flagged:** All items in initial Bengaluru & Mumbai samples had `outOfStock: false` and `availableQuantity > 0`. |
| `is_sponsored` | `bool(pv_meta.is_fly_wheel_ad or pr_meta.is_fly_wheel_ad or pv_meta.ads_flywheel_new_position > 0 or pr_meta.ads_flywheel_new_position > 0)` | **Flagged:** `productVariant.meta.is_fly_wheel_ad` and `ads_flywheel_new_position` exist in the JSON schema, and evaluated `false`/`0` across all 90 Bengaluru and 30 Mumbai sampled items (with `dom_badges: []` in rendered DOM). Also check `productResponse.meta.source_tag` / `tagsV2` if non-empty. |
| `rank` | `int(item.position) + 1` (or `int(item.index) + 1`) | API `position`/`index` is 0-based (`0, 1, 2...`); convert to 1-based rank (`1, 2, 3...`). |
