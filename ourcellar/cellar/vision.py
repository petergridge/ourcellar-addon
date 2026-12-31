import base64
import json
import re
import time
from urllib import error, parse, request

from django.conf import settings


MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_VISION_IMAGES = 6
SUPPORTED_IMAGE_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
}


class VisionConfigurationError(Exception):
    pass


class VisionAPIError(Exception):
    pass


def _extract_message_content(response_data):
    content = None
    try:
        content = response_data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        try:
            content = response_data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            try:
                content = response_data["content"]
            except (KeyError, TypeError):
                raise VisionAPIError("The vision provider returned an invalid response.")

    if isinstance(content, list):
        content = "".join(
            part.get("text", part.get("text", ""))
            if isinstance(part, dict)
            else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise VisionAPIError("The vision provider returned no label data.")
    return content.strip()


def _parse_json_content(content):
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise VisionAPIError("The vision provider returned unreadable label data.") from exc
    if not isinstance(parsed, dict):
        raise VisionAPIError("The vision provider returned an invalid label object.")
    return parsed


def _normalize_api_url(api_url):
    api_url = api_url.strip().rstrip('/')
    parsed = parse.urlsplit(api_url)
    if parsed.hostname != 'api.openai.com':
        return api_url

    path = parsed.path.rstrip('/')
    if path.endswith('/chat/completions'):
        return api_url
    if path.endswith('/v1'):
        path += '/chat/completions'
    elif not path:
        path = '/v1/chat/completions'
    else:
        path = path + '/chat/completions'
    return parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def _prompt():
    return (
        "Read only information visible on this wine bottle label. Do not infer, guess, or search. "
        "Return one JSON object with these keys: name, year, vinyard, country, state, region, "
        "style, producer_url, barcode, bottle_volume_ml, raw_text, confidence. Use null for unreadable or absent values. "
        "barcode must be a string of the visible barcode digits, preserving leading zeros; never guess unreadable digits. "
        "bottle_volume_ml must be the visible bottle size converted to an integer number of millilitres, or null if not visible. "
        "The year must be an integer, the string NV if the label explicitly says non-vintage, or null. "
        "confidence must be an object containing the same "
        "field names with numeric values from 0 to 1. raw_text should contain the label text "
        "you could read. Keep style to a visible wine-style description."
    )


def extract_product_from_image(image_bytes, content_type, back_image_bytes=None, back_content_type=None, additional_images=None):
    extra_images = list(additional_images or ())
    if 1 + (back_image_bytes is not None) + len(extra_images) > MAX_VISION_IMAGES:
        raise VisionAPIError("A maximum of six label images can be analyzed at once.")
    api_key = getattr(settings, "VISION_API_KEY", "").strip()
    api_url = _normalize_api_url(getattr(settings, "VISION_API_URL", ""))
    model = getattr(settings, "VISION_MODEL", "").strip()
    if not api_key or not api_url or not model:
        raise VisionConfigurationError(
            "Label scanning is not configured. Set the vision API key, URL, and model."
        )

    encoded_image = base64.b64encode(image_bytes).decode("ascii")
    content_blocks = [
        {"type": "text", "text": (
            "Analyze the provided wine label images, including rotated views of the front and back. "
            "Combine only visible information from the images. "
            + _prompt()
        )},
        {
            "type": "image_url",
            "image_url": {
                "url": f"data:{content_type};base64,{encoded_image}",
                "detail": "high",
            },
        },
    ]
    if back_image_bytes is not None:
        encoded_back = base64.b64encode(back_image_bytes).decode("ascii")
        content_blocks.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{back_content_type or content_type};base64,{encoded_back}",
                "detail": "high",
            },
        })

    for extra_bytes, extra_content_type in extra_images:
        encoded_extra = base64.b64encode(extra_bytes).decode("ascii")
        content_blocks.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:{extra_content_type};base64,{encoded_extra}",
                "detail": "high",
            },
        })

    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": content_blocks,
            }
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    def send_payload(provider_payload):
        provider_request = request.Request(
            api_url,
            data=json.dumps(provider_payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with request.urlopen(
                provider_request,
                timeout=getattr(settings, "VISION_TIMEOUT_SECONDS", 45),
            ) as response:
                return response.read(2_000_001)
        except error.HTTPError as exc:
            body = exc.read(2_000_001)
            detail = ""
            try:
                detail_data = json.loads(body)
                detail = detail_data.get("error", {}).get("message", "")
            except (json.JSONDecodeError, TypeError, AttributeError):
                detail = body.decode("utf-8", errors="replace")[:500]
            if exc.code in (400, 401, 403):
                prefix = {
                    400: "The vision provider rejected the request payload",
                    401: "The vision provider rejected the API key",
                    403: "The vision provider denied label access",
                }[exc.code]
                raise VisionAPIError(f"{prefix}.{(' ' + detail) if detail else ''}") from exc
            if exc.code == 429:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = min(max(float(retry_after), 1.0), 10.0) if retry_after else 1.0
                except (TypeError, ValueError):
                    delay = 1.0
                for attempt in range(2):
                    time.sleep(delay * (attempt + 1))
                    try:
                        with request.urlopen(
                            provider_request,
                            timeout=getattr(settings, "VISION_TIMEOUT_SECONDS", 45),
                        ) as response:
                            return response.read(2_000_001)
                    except error.HTTPError as retry_exc:
                        exc = retry_exc
                        continue
                    except (error.URLError, TimeoutError, OSError) as retry_exc:
                        raise VisionAPIError("The vision provider could not be reached.") from retry_exc
                detail_suffix = f" {detail}" if detail else ""
                raise VisionAPIError(
                    "The vision provider is rate limiting requests or has insufficient quota."
                    + detail_suffix
                ) from exc
            raise VisionAPIError(f"The vision provider returned HTTP {exc.code}.{(' ' + detail) if detail else ''}") from exc
        except (error.URLError, TimeoutError, OSError) as exc:
            raise VisionAPIError("The vision provider could not be reached.") from exc

    try:
        try:
            response_body = send_payload(payload)
        except VisionAPIError as exc:
            if "rejected the request payload" not in str(exc):
                raise
            compatible_payload = dict(payload)
            compatible_payload.pop("response_format", None)
            compatible_payload.pop("temperature", None)
            try:
                response_body = send_payload(compatible_payload)
            except VisionAPIError:
                raise exc
    except (error.URLError, TimeoutError, OSError) as exc:
        raise VisionAPIError("The vision provider could not be reached.") from exc

    try:
        response_data = json.loads(response_body)
    except (json.JSONDecodeError, TypeError) as exc:
        raise VisionAPIError("The vision provider returned invalid JSON.") from exc
    return _parse_json_content(_extract_message_content(response_data))
