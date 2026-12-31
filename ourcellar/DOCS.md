# HA Cellar

HA Cellar is a wine-cellar inventory and rack management add-on. Open its web
interface from the Home Assistant sidebar after starting the add-on.

## New user guide: from empty rack to empty bottle

HA Cellar tracks the bottle's practical life cycle so you can spend less time
asking, "Where did I put that Barossa Shiraz?" and more time on the important
part: deciding whether it is old enough to open.

### 1. Sign in and choose a role

- **Full Access** is for people who manage products, purchases, and racks.
- **Admin** also exposes Django administration and data tools.
- **Read Only** can browse Products and Inventory and add available bottles to
a pick list, but cannot change stock or pick a bottle.

The current role appears in the navigation bar as **Access**. Switch roles only
when you need a different level of control; your wine is unlikely to benefit
from accidental administration privileges.

### 2. Create or shape a rack

A default rack is created during setup. To add another rack, open **Racks** and
choose **Add rack**. Give it a sensible name such as `Main Rack`, rather than
`Rack 17 Final Final This Time`.

For each rack:

1. Open **Racks** and select **Configure**.
2. Add rows and columns to match the physical rack.
3. Choose whether newly created cells hold one or two bottles.
4. Select **1 bottle**, **2 bottles**, or **Disabled** under Click mode, then
   click existing cells to apply that mode immediately. No routine per-cell
   popup is used.
5. When the requested change affects an occupied cell, HA Cellar asks whether to
   unrack the affected bottle(s) and continue or cancel without changing anything.
6. Do not reduce a two-bottle cell to one bottle while its second position is
   occupied. HA Cellar will politely refuse and save you from inventing a
   bottle-shaped space that does not exist.

Rack views show one bottle marker with a `1` for a single occupied position, or
one marker with a `2` when both positions contain the same product. In Pick
view, choose either numbered position when picking a grouped pair. Two different
products in one cell continue to appear as separate bottle slots.

Rows and columns are labels for rack locations. A bottle in row 2, column 3 is
always easier to find than one described as "somewhere near the good one."

### 3. Add the product

Open **Products** and choose **Add product**. Enter the product's stable details:
name, year, vineyard, region, style, current value, and producer website where
useful.

If label scanning is configured, select **Front label** or **Back label** on an
iPad or Android device and take a clear photo. Expand **Scan bottle label** for
four optional 30-degree left and right views, giving up to six photos in one
vision request. Each photo must be JPEG, PNG, or WebP and no larger than 8 MB.
Additional images may increase provider charges. Choose **Read label** and review
every extracted field before saving. AI is helpful, but it has not tasted the
wine and may still mistake a decorative word for the actual product name.

If no vintage is read, a new product defaults to NV. This is a placeholder,
not confirmation that the wine is non-vintage; review it before saving. An
existing or manually entered year is retained instead of being replaced by the
fallback.

When a bottle size is visible, label scanning can fill the product's bottle size
in millilitres and suggest visible barcode digits. Review both before saving;
enter barcode digits as text so leading zeros are retained. The size also prefills pricing
research. On an existing product with saved labels, choose **Read label** again
to reuse them. A newly selected image replaces the saved image for that view
for the scan; saving the replacement still requires selecting **Save label images**
and saving the product. Each saved view can be removed separately.

After label review, **Find wine details** is available as an optional OpenAI web
search. Expand **OpenAI wine research** to select cellaring, sensory, serving,
ratings, or pricing. It sends the
reviewed wine name, vintage, vineyard/producer, region, optional barcode and selected categories;
pricing also requires a bottle size in millilitres. Searches may incur provider
charges and can return uncertain or incorrect information. The result includes
the matched identity, requested notes and search citations. Citations show which
sources were returned, but do not independently verify every claim. Review the
vintage, bottle size, prices and sources before applying any result. A barcode is
an identification hint and may be shared across vintages. Nothing is
saved until you explicitly apply a detail and save the product. Existing values
are replaced only after a confirmation prompt. Research does not update the
product's current value automatically.

When a scan identifies a style or a complete country, state, and region that
are not in the catalog, the form offers an unchecked **Create** option for the
current cellar. Review the identified values and select only the entries you
want added when saving. A region is offered for creation only when all three
parts were identified. Unselected suggestions do not create catalog entries.

To remove a saved label image, edit the product, select **Remove front label**
or **Remove back label**, and save. When archiving a product, select **Also
permanently delete saved label images?** to remove all of its saved labels;
leave it unchecked to keep them for a later restore. Removing a label deletes
its file from media storage unless another saved label still references it.

### 4. Record the purchase

After saving a new product, HA Cellar opens **Add purchase**. Record the date,
price, purchaser, and volume. Saving the purchase creates that many **unracked**
bottles. They exist in inventory, but they have not yet been assigned rack
positions.

For later purchases, use the product's actions menu and choose **Purchase**.

### 5. Put the bottles in the rack

From the product actions menu, choose **Rack Product**. In allocation mode:

1. Select the rack.
2. Select an empty position in the grid.
3. Repeat until the remaining unracked count is zero.

The bottle is now **In Stock** at a known location. HA Cellar's grid is the digital
map; the physical bottle still needs to go into the corresponding rack position.
Reality remains responsible for that last metre.

Use **Unrack** when moving an in-stock bottle out of the rack without consuming
it. The bottle returns to unracked inventory.

When a cell holds one bottle, the rack view shows a single bottle marker with
`1`. When both positions hold the same product, they appear as one marker with
`2`. In Pick view, choosing a grouped pair opens a position chooser so you can
pick either physical bottle. Cells holding different products continue to show
both positions separately.

### 6. Find and reserve bottles

Open **Products** or **Inventory** to locate wine:

- Search by name, year, or style.
- In **Products**, expand **Advanced search** to search researched notes or
  drinking-window text. A drinking year matches explicit four-digit years and
  inclusive ranges such as `2025-2035`; free-form or abbreviated windows are
  excluded from year matching but can still be searched as text. Drinking windows
  are stored with separate start and end years; existing explicit ranges are migrated
  automatically. **Drinkable now** includes explicit windows containing the current year and wines with no recorded
  drinking window; free-form windows are not inferred.
- In **Inventory**, select an occupied rack cell to inspect its bottle positions.
- Use **Add to pick list** to reserve one specific bottle from Inventory or a
  quantity from a Product action menu.

If an active pick list exists, HA Cellar adds to it. Otherwise, it creates a new
one. Reserved bottles are still in the rack, but are now committed to that list.
No secret handshake is required.

A Read Only user can make reservations. This is useful for guests, household
members, or anyone who should be allowed to choose the wine without moving,
editing, or mysteriously reclassifying the rest of the cellar.

### 7. Pick the wine

Open **Pick lists** and choose the active list. Its details show each bottle's
rack, row, column, and bottle position. The rack pick view opens the single
active list automatically and highlights its required locations, without a
pick-list selector.

There are two choices for Full Access and Admin users:

- **Add to pick list** reserves the bottle for later.
- **Pick** immediately supplies the bottle and removes it from the rack.

Read Only users can only reserve; they cannot directly pick stock.

When all reserved bottles have been picked or removed from the list, the list
closes automatically. It remains available in **All** pick lists for history.

### Optional: WLED pick lights

For each rack, a dedicated WLED controller can light one column (X) LED and one
row (Y) LED for the next bottle on the pick list. A suitable starting point is
an ESP32 running WLED, with one addressable LED strip on each axis connected to
separate controller outputs. Configure two non-overlapping WLED segments, one
for each strip. Follow the LED and controller manufacturer's instructions for
the power supply, fusing, shared ground and data voltage; do not power a long
LED strip directly from an ESP32 pin.

1. Connect the controller to the local network and assign it a stable private
  IPv4 address. Configure two WLED segments covering the X and Y strips. Leave
  segment grouping at 1 and spacing at 0 so each index addresses one LED.
2. In HA Cellar, open **Racks**, choose **Configure**, then **WLED settings**.
3. Enter the controller address and the X and Y segment IDs. For each axis,
  enter the segment-relative LED index aligned with column 1 or row 1, plus
  the index step between adjacent columns or rows. Use a negative step if the
  strip runs in the opposite direction. Set **LEDs to light per cell on each
  axis** to the desired section length; the default is 20 LEDs (10 cm on a
  200-LED/m strip). Set the index step to the spacing between cell starts; for
  adjacent 10 cm cells, use 20. New configurations default both steps to 20;
  existing mappings retain their saved step values. Set brightness and enable
  the device.
4. Choose **Test row 1, column 1** and check both LEDs. Adjust offsets and steps
  as needed, then save. Recheck the mapping after changing rack dimensions.

Opening a rack's pick view highlights up to six reserved cells on that rack,
ordered from the top row down and then left to right. Each cell gets a distinct
color shown in the on-screen legend. After a bottle is picked, the lights are
refreshed so that cell is cleared and the next pending cell can be shown. Once
no reserved bottles remain, the configured segments are turned off. Use the
lightbulb-off button to turn them off manually before leaving the view or
switching racks. Use refresh to resume or retry. If the controller is offline,
a status message is shown and picking still works.

The X and Y strips are shared by all cells. If multiple highlighted cells share
the same row or column, that shared strip position can display only one of the
cell colors; the distinct column and row positions remain highlighted.

When WLED is enabled, the rack inventory cell popup also shows its row and
column and provides **Highlight cell** for Full Access users. This lights that
cell's configured LED section without changing bottle status. The popup omits
the redundant **In Stock** label; reserved and other statuses remain visible.
The highlight action turns off other LEDs in the configured X and Y segments
before lighting the selected cell sections.

The integration changes the configured segments and the controller's global
brightness. Use a dedicated controller or ensure other WLED effects will not be
disrupted. WLED's HTTP API is not password-protected by this integration; keep
the controller on a trusted local network and do not expose it to the Internet.

### 8. Open, pour, and enjoy

After pressing **Pick**, physically take the indicated bottle from the rack. HA
Cellar now considers it supplied. At this point, opening it is strongly
encouraged, but not technically enforced by the software.

If the bottle was selected by mistake, use **Remove** on a reserved bottle or
**Return** on a supplied bottle before treating it as consumed. Remove returns a
reserved bottle to in-stock inventory. Return keeps the original history and
creates a replacement unracked inventory record.

Once the wine is genuinely consumed, leave the supplied transaction as part of
the pick-list history. That is how HA Cellar remembers the bottle lived a full
and useful life.

## Typical role guide

- Read Only: browse, search, and reserve.
- Full Access: create and maintain products, purchases, racks, and stock; reserve
  and pick bottles.
- Admin: Full Access plus administration and extract/import tools.

## Configuration

- `allowed_hosts`: Comma-separated hostnames or IP addresses used to reach the
  application. Defaults include localhost and common Home Assistant hostnames.
- `admin_username`: Username for the initial administrator.
- `admin_password`: Strong password used when creating the initial
  administrator. Changing this option does not reset an existing password.
- `vision_api_key`: Masked API key for an OpenAI-compatible vision endpoint.
- `vision_api_url`: Chat-completions endpoint used for label analysis.
- `vision_model`: Vision-capable model name accepted by the label endpoint.
- `research_model`: Model name used for optional OpenAI wine detail research.
  The add-on default is `gpt-5.4-mini`; Home Assistant may apply this default on
  upgrade. When no research model is supplied, research falls back to
  `vision_model`.

When label scanning is configured, Add product can use an iPad camera or photo
library to capture a front-label image. HA Cellar sends the image for a single
analysis request, returns likely product fields for review, and does not save the
image. Values may be incomplete or incorrect, so review them before saving the
product. Camera access requires a secure HTTPS ingress connection. Without a
configured key, manual product entry remains available.

## Vision providers

HA Cellar expects an OpenAI-compatible Chat Completions endpoint with these
capabilities:

- `POST /v1/chat/completions`-style requests
- Bearer-token authentication
- Image input using `image_url` message content
- A vision-capable model
- JSON object output

The default configuration targets OpenAI. Other providers or gateways may work
when they expose the same protocol, including:

- OpenRouter, using a vision-capable model
- Together AI or Fireworks AI, using a compatible vision model and endpoint
- Ollama, LM Studio, or another local gateway with an OpenAI-compatible endpoint
- A custom hosted gateway that preserves the required request and response shape

Compatibility depends on the selected model and provider endpoint, not only the
provider name. Check that the model accepts images and can reliably return JSON.
For OpenRouter or another gateway, use the gateway's complete compatible endpoint
for `vision_api_url` and its model identifier for `vision_model`.

Native Azure OpenAI, Anthropic, Google Gemini, and AWS Bedrock APIs use different
authentication or request formats and are not supported directly. Use an API
gateway that translates to the OpenAI-compatible format, or add a provider
adapter to HA Cellar before selecting those APIs.

Example OpenAI configuration:

```yaml
vision_api_key: "replace-with-your-key"
vision_api_url: "https://api.openai.com/v1/chat/completions"
vision_model: "gpt-4.1-mini"
research_model: "gpt-5.4-mini"
```

Label images are sent to the configured provider and should be treated according
to that provider's privacy, retention, and regional-processing policies. HA Cellar
itself does not save the label image after analysis.

The add-on runs database migrations at startup and keeps its database,
generated secret key, and uploaded files in persistent `/data` storage. Back up
the add-on before upgrading. Existing local add-on data is not automatically
transferred when installing from a repository.

Starter wine styles are added at setup and on upgrade. Existing styles with the
same names are kept unchanged.

In Configure Rack, choose a one- or two-bottle capacity before adding a row or
column. Select an existing cell to change its capacity or enabled state. Pick or
unrack a bottle in position 2 before reducing a cell to one-bottle capacity.

Cellar selection is hidden in the main interface. New racks use the current
default cellar; existing cellars and racks are retained.

Adding bottles from Products reserves them immediately on the current active
pick list. A new list is created when no active list exists, and a list closes
when all of its bottles have been picked or declined. Read Only users can browse
Products and Inventory and add available bottles to a pick list; management,
editing, un-racking, and archive actions remain unavailable. Full Access and
Admin users can either pick a bottle immediately or add it to a pick list.

Stocktake exports include each unracked bottle with `Unracked` in the Rack
column and blank row/column values. Insurance exports count unracked, in-stock,
and reserved bottles, grouped by product.

The sidebar uses Home Assistant ingress. Port 8000 is also available on the
local network; do not expose it directly to the internet.
For local access, include the hostname or IP address used by your browser in
`allowed_hosts`. Nabu Casa ingress is also supported.