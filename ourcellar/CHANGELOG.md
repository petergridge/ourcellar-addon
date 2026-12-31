# Changelog

## 1.1.57

- Show safe clickable URL previews beside researched note fields while preserving editable plain text.

## 1.1.56

- Present HTTP and HTTPS URLs in researched notes as safe clickable links.

## 1.1.55

- Convert sourced relative ageing ranges into numeric start and end years from the matched vintage.

## 1.1.54

- Log returned wine-research JSON and resolved drinking-window boundaries for debugging.

## 1.1.53

- Display and apply researched drinking periods as complete start-to-end year ranges.

## 1.1.52

- Fix applying researched drinking-window start and end years to product records.

## 1.1.51

- Refactor drinking windows to numeric start and end years only, removing free-text storage and search.
- Improve Drinkable now for complete, partial, and unknown numeric windows.

## 1.1.50

- Return drinking-window start and end years from wine research and apply them to the structured product fields.

## 1.1.49

- Save drinking windows as separate start and end years, with automatic migration of existing explicit ranges.

## 1.1.48

- Add a Drinkable now Product filter using explicit drinking windows and include wines with no recorded drinking window.

## 1.1.47

- Add advanced Product search for researched notes and drinking windows, including conservative explicit-year and range matching.
- Default unreadable or missing label vintages to NV on untouched new products, while retaining existing or manually entered vintages.

## 1.1.46

- Capture and store optional product barcodes for use as an identification hint during wine research.

## 1.1.45

- Scan up to six front, back, and 30-degree label views in one vision request; optionally save and reuse each view.
- Center Search button text on mobile devices.

## 1.1.44

- Make navigation, tables, and rack and product toolbars more compact while retaining touch-friendly controls.
- Make product label scanning and wine research options expandable.

## 1.1.43

- Fit fullscreen inventory and picking racks to the available screen, with a 48px maximum cell size for smaller racks.
- Align rack coordinate rows consistently between the two views.

## 1.1.42

- Highlight pick cells and their row and column labels using the matching WLED colors.
- Show multiple colors on shared coordinates and refresh highlights after a pick.

## 1.1.41

- Increase the maximum fullscreen rack cell size to 26px in inventory and picking views.

## 1.1.40

- Use matching fullscreen rack sizing in inventory and picking, and center row and column labels.

## 1.1.39

- Remove leftover inventory page spacing in fullscreen mode so rack columns fit like the picking view.

## 1.1.38

- Match the inventory rack's fullscreen layout to the picking rack presentation.

## 1.1.37

- Add fullscreen presentation for inventory and picking racks, with inventory-to-picking navigation opening rack-only mode.

## 1.1.36

- Replace the inventory popup's product and region table with an info icon and read-only product details.

## 1.1.35

- Hide research source fields on product forms while preserving their saved values.

## 1.1.34

- Read and save bottle size from labels, and prefill it for pricing research.
- Rescan saved label images when editing a product, with newly selected images taking precedence.

## 1.1.33

- Research selected cellaring, sensory, serving, ratings, and pricing details with sources for review before saving.
- Require a bottle size for pricing research and check returned vintages and bottle sizes.

## 1.1.32

- Configure separate models for label scanning and optional wine research.

## 1.1.31

- Added optional OpenAI research for wine drinking windows and cellaring notes with sourced citations.

## 1.1.30

- Allow NV as a valid no-vintage label and preserve NV when copying or importing products.

## 1.1.29

- Create cellar styles and complete regions from reviewed label scan suggestions.
- Show six distinct WLED pick-cell highlights, refresh colors after each pick, and style empty picking cells consistently.
- Remove the pick-list number from the inventory navigation toggle.

## 1.1.28

- Highlight up to six pending pick cells in distinct WLED colors and clear each cell as it is picked.
- Add configurable WLED LED-run length and show color/coordinate legend on the pick view.

## 1.1.27

- Allow saved label images to be deleted individually or when archiving a product.

## 1.1.26

- Show identical bottles' details and labels once while retaining position-specific pick controls.

## 1.1.25

- Added search to the Styles and Regions lists.
- If you ran 1.1.24, restore a pre-1.1.24 backup before using this version;
	restoring a backup discards subsequent changes.

## 1.1.23

- Added optional WLED row and column lights for the next bottle on a pick list.

## 1.1.22

- Add rack columns on the left or right while preserving existing bottles.

## 1.1.21

- Show each rack's bottle capacity on the Racks page.
- Allow new rack rows and columns to start with disabled cells.

## 1.1.20

- Fixed saved front and back labels by submitting image files with the product form.

## 1.1.19

- Fixed saved label thumbnail URLs in inventory popups and product edit pages.
- Added delegated iPad and phone-friendly label viewer handling.

## 1.1.18

- Added compact saved-label thumbnails to inventory popups and product pages.
- Added an iPad and phone-friendly fullscreen label viewer.

## 1.1.17

- Added front and back bottle label scanning in one AI request.
- Added an option to save label images and view them on product edit pages.

## 1.1.16

- Added bounded retries for temporary OpenAI vision rate limits.
- Improved 429 responses to show whether provider quota or rate limiting remains.

## 1.1.15

- Improved OpenAI label scanning compatibility and provider error reporting.

## 1.1.14

- Added trusted Home Assistant ingress login for non-admin users.
- Added automatic Full Access cellar role assignment for ingress users.

## 1.1.13

- Made the add-on sidebar panel visible to non-admin Home Assistant users.

## 1.1.12

- Improved rack and product-list query performance.
- Batched bottle reservation, mark-used, and purchase inventory writes.

## 1.1.10

- Limited purchase quantity reductions to bottles that are still unracked.

## 1.1.9

- Fixed the Used export to include picked bottles until they are returned.
- Added a product action to mark unracked bottles as used.

## 1.1.8

- Reduced the spacing between rack cells for a more compact view.

## 1.1.7

- Product searches include style descriptions, including dessert wine terms.
- Picked bottles can be returned to unallocated stock or an available original cell.
- Rack rows and columns use consistent spacing.

## 1.1.6

- Stocktake now includes unracked bottles with an `Unracked` location label.
- Insurance totals now count all unracked, in-stock, and reserved bottles.

## 1.1.5

- Rack views collapse a lone bottle to one counted marker and identical bottle pairs to a single marker showing `2`.
- Picking a grouped pair lets you choose either physical position; cells with different products remain split.

## 1.1.4

- Read Only users no longer see pick-list actions in the Inventory view.
- The Inventory pick-list selector is replaced by a single switch that opens the active pick list.

## 1.1.3

- Purchase price is now optional when adding or updating inventory purchases.

## 1.1.2

- Occupied rack cells now require confirmation before being disabled or reduced to one bottle.
- The confirmation can unrack the affected in-stock bottle(s) and apply the selected mode, or cancel without changing the cell.

## 1.1.1

- The rack pick view now opens the single active pick list automatically; the pick-list selection box is no longer required.
- If another device has already completed a pick list or supplied a bottle, HA Cellar refreshes the view with a friendly message instead of showing an authorization error.
- Pick requests are tied to the list shown on the originating device, preventing a stale page from acting on a replacement bottle.
- Rack configuration now uses direct click modes for one bottle, two bottles, or disabled cells, removing the per-cell popup.

## 1.1.0

- Added a new-user guide covering rack creation, product and purchase entry, bottle allocation, pick lists, and drinking or returning wine.

## 1.0.64

- Full Access and Admin users can either pick a bottle immediately or add it to the current pick list from Inventory.
