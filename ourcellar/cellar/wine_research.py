import json
import logging
from urllib import error, parse, request

from django.conf import settings


logger = logging.getLogger(__name__)


RESEARCH_FIELDS = {
    'cellaring': ('drinking_window_start', 'drinking_window_end', 'cellaring_notes'),
    'sensory': ('sensory_notes',),
    'serving': ('serving_notes',),
    'ratings': ('ratings_notes',),
    'pricing': ('pricing_notes',),
}


class WineResearchError(Exception):
    pass


class _RejectRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_bottle_volume(value):
    return bool(value and len(value) <= 5 and value.isascii() and value.isdigit() and 1 <= int(value) <= 30000)


def find_wine_details(identity):
    categories = identity.get('categories', ['cellaring'])
    if not isinstance(categories, (list, tuple)) or not categories or any(category not in RESEARCH_FIELDS for category in categories):
        raise WineResearchError('Select at least one valid research category.')
    volume = str(identity.get('bottle_volume_ml', '')).strip()
    if 'pricing' in categories and not valid_bottle_volume(volume):
        raise WineResearchError('Enter the bottle size in millilitres to research prices.')
    fields = [field for category in categories for field in RESEARCH_FIELDS[category]]
    properties = {
        'match_status': {'type': 'string', 'enum': ['confirmed', 'likely', 'uncertain', 'not_found']},
        'matched_name': {'type': 'string'},
        'matched_vintage': {'type': 'string'},
        **{field: {'type': 'string'} for field in fields if field not in ('drinking_window_start', 'drinking_window_end')},
    }
    if 'cellaring' in categories:
        properties['drinking_window_start'] = {'type': ['integer', 'null'], 'minimum': 1000, 'maximum': 9999, 'description': 'Earliest supported four-digit drinking year, or null when unknown.'}
        properties['drinking_window_end'] = {'type': ['integer', 'null'], 'minimum': 1000, 'maximum': 9999, 'description': 'Latest supported four-digit drinking year, or null when unknown.'}
    if 'pricing' in categories:
        properties['matched_bottle_volume_ml'] = {'type': 'string'}
    api_key = getattr(settings, 'VISION_API_KEY', '').strip()
    api_url = getattr(settings, 'VISION_API_URL', '').strip()
    model = getattr(settings, 'RESEARCH_MODEL', '').strip()
    if not model:
        model = getattr(settings, 'VISION_MODEL', '').strip()
    if not api_key or not api_url or not model:
        raise WineResearchError('Wine detail search is not configured.')

    parsed_url = parse.urlsplit(api_url)
    if parsed_url.scheme != 'https' or parsed_url.hostname != 'api.openai.com':
        raise WineResearchError('Wine detail search requires the OpenAI API endpoint.')

    payload = {
        'model': model,
        'store': False,
        'tools': [{'type': 'web_search', 'search_context_size': 'low'}],
        'tool_choice': 'required',
        'max_tool_calls': 3,
        'text': {
            'format': {
                'type': 'json_schema',
                'name': 'wine_details',
                'strict': True,
                'schema': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': properties,
                    'required': list(properties),
                },
            }
        },
        'instructions': (
            'Search for the exact named wine and vintage. Do not infer a match or substitute '
            'a different vintage. Use the barcode, when supplied, as a search hint; it may be '
            'shared by multiple vintages and does not prove a vintage match. '
            'If the match is uncertain or not found, say so and leave '
            'all detail fields empty. Return only sourced, concise values for the requested categories. '
            'Sensory notes describe aromas and flavours; serving notes cover temperature, decanting and food. '
            'Ratings must identify the critic, score and vintage. Prices must identify currency, '
            'retailer, date, exact vintage and bottle size. Never estimate ratings or prices. '
            'For prices, matched_bottle_volume_ml must be the evidenced bottle size in millilitres; '
            'leave pricing_notes and matched_bottle_volume_ml empty if the size is unknown. '
            'Do not rely on Vivino or other user-rating aggregators as the sole source. '
            'For cellaring research, return drinking_window_start and drinking_window_end as explicit numeric years supported by sourced evidence. '
            'Use inclusive boundaries: start is the earliest year in the drinking period and end is the latest year. '
            'Convert relative ageing statements from the exact matched vintage year. For example, a sourced 5 to 15 year period for vintage 2021 is 2026 to 2036. '
            'For a single-year period, set both values to that same year. For an open-ended statement that gives no dependable lower and upper age, leave both values null; do not infer the current year or substitute it for a missing boundary. '
            'If an article says “at least 10 years” or gives only a lower age, calculate only when both boundaries can be established; otherwise leave the values null. '
            'Never set a start greater than end. If the source gives no dependable numeric boundaries, leave both values null.'
        ),
        'input': (
            f"Producer/vineyard: {identity.get('vinyard', '')}\n"
            f"Wine name: {identity.get('name', '')}\n"
            f"Vintage: {identity.get('year', '')}\n"
            f"Region: {identity.get('region', '')}\n"
            f"Barcode: {identity.get('barcode', '')}\n"
            f"Research categories: {', '.join(categories)}\n"
            f"Bottle size (ml): {volume}"
        ),
    }
    provider_request = request.Request(
        'https://api.openai.com/v1/responses',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        method='POST',
    )

    try:
        with request.build_opener(_RejectRedirect()).open(provider_request, timeout=60) as response:
            response_data = json.loads(response.read(2_000_001))
    except error.HTTPError as exc:
        raise WineResearchError(f'Wine detail search was rejected by OpenAI (HTTP {exc.code}).') from exc
    except (error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise WineResearchError('Wine detail search could not be completed. Please try again later.') from exc

    try:
        if response_data.get('status') != 'completed':
            raise WineResearchError('Wine detail search returned an incomplete response.')
        output = response_data.get('output', [])
        if not any(item.get('type') == 'web_search_call' and item.get('status') == 'completed' for item in output):
            raise WineResearchError('Wine detail search did not complete a web search.')

        parsed_json = None
        citations = []
        for item in output:
            if item.get('type') != 'message':
                continue
            for part in item.get('content', []):
                if part.get('type') != 'output_text':
                    continue
                text = part.get('text', '')
                try:
                    parsed_json = json.loads(text)
                except json.JSONDecodeError:
                    continue
                for annotation in part.get('annotations', []):
                    if annotation.get('type') != 'url_citation':
                        continue
                    url = annotation.get('url', '')
                    parsed_url = parse.urlsplit(url)
                    if parsed_url.scheme in ('http', 'https') and parsed_url.hostname:
                        citations.append({
                            'title': str(annotation.get('title') or parsed_url.hostname)[:500],
                            'url': url,
                        })

        if not isinstance(parsed_json, dict):
            raise WineResearchError('Wine detail search returned unreadable details.')
        logger.info('Wine research parsed JSON: %s', json.dumps(parsed_json, ensure_ascii=False, sort_keys=True))
        if not citations:
            raise WineResearchError('No sourced results were returned. No details were saved.')

        unique_citations = []
        seen_urls = set()
        for citation in citations:
            if citation['url'] not in seen_urls:
                seen_urls.add(citation['url'])
                unique_citations.append(citation)

        match_status = parsed_json.get('match_status', 'uncertain')
        matched_vintage = str(parsed_json.get('matched_vintage') or '')[:10]
        valid_match = match_status in ('confirmed', 'likely') and matched_vintage.casefold() == str(identity.get('year', '')).strip().casefold()
        result = {
            'match_status': match_status,
            'matched_name': str(parsed_json.get('matched_name') or '')[:200],
            'matched_vintage': matched_vintage,
            'citations': unique_citations[:10],
        }
        if 'drinking_window_start' in fields and 'drinking_window_end' in fields:
            start_text = str(parsed_json.get('drinking_window_start') or '').strip()
            end_text = str(parsed_json.get('drinking_window_end') or '').strip()
            try:
                start = int(start_text) if start_text else None
                end = int(end_text) if end_text else None
                valid_year_pair = start is not None and end is not None and 1000 <= start <= 9999 and 1000 <= end <= 9999 and start <= end
            except (TypeError, ValueError):
                start = end = None
                valid_year_pair = False
            if valid_match and valid_year_pair:
                result['drinking_window_start'] = str(start)
                result['drinking_window_end'] = str(end)
            else:
                result['drinking_window_start'] = ''
                result['drinking_window_end'] = ''
        logger.info(
            'Wine research drinking window: start=%r end=%r match_status=%r matched_vintage=%r requested_vintage=%r',
            result.get('drinking_window_start'),
            result.get('drinking_window_end'),
            result.get('match_status'),
            result.get('matched_vintage'),
            identity.get('year'),
        )
        for field in fields:
            if field in ('drinking_window_start', 'drinking_window_end'):
                continue
            returned_volume = str(parsed_json.get('matched_bottle_volume_ml') or '').strip()
            valid_field = valid_match and (field != 'pricing_notes' or (valid_bottle_volume(returned_volume) and int(returned_volume) == int(volume)))
            result[field] = str(parsed_json.get(field) or '')[:2000] if valid_field else ''
        return result
    except WineResearchError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise WineResearchError('Wine detail search returned unreadable details.') from exc
