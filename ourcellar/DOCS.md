# HA Cellar

HA Cellar is a wine-cellar inventory and rack management add-on. Open its web
interface from the Home Assistant sidebar after starting the add-on.

## Configuration

- `allowed_hosts`: Comma-separated hostnames or IP addresses used to reach the
  application. Defaults include localhost and common Home Assistant hostnames.
- `admin_username`: Username for the initial administrator.
- `admin_password`: Strong password used when creating the initial
  administrator. Changing this option does not reset an existing password.
- `vision_api_key`: Masked API key for an OpenAI-compatible vision endpoint.
- `vision_api_url`: Chat-completions endpoint used for label analysis.
- `vision_model`: Vision-capable model name accepted by that endpoint.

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

The sidebar uses Home Assistant ingress. Port 8000 is also available on the
local network; do not expose it directly to the internet.
For local access, include the hostname or IP address used by your browser in
`allowed_hosts`. Nabu Casa ingress is also supported.