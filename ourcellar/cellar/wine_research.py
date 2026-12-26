import json
from urllib import error, parse, request

from django.conf import settings


class WineResearchError(Exception):
    pass


class _RejectRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def find_wine_details(identity):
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
                    'properties': {
                        'match_status': {'type': 'string', 'enum': ['confirmed', 'likely', 'uncertain', 'not_found']},
                        'matched_name': {'type': 'string'},
                        'matched_vintage': {'type': 'string'},
                        'drinking_window': {'type': 'string'},
                        'cellaring_notes': {'type': 'string'},
                    },
                    'required': ['match_status', 'matched_name', 'matched_vintage', 'drinking_window', 'cellaring_notes'],
                },
            }
        },
        'instructions': (
            'Search for the exact named wine and vintage. Do not infer a match or substitute '
            'a different vintage. If the match is uncertain or not found, say so and leave '
            'drinking_window and cellaring_notes empty. Return sourced, concise values. '
            'Do not rely on Vivino or other user-rating aggregators as the sole source.'
        ),
        'input': (
            f"Producer/vineyard: {identity.get('vinyard', '')}\n"
            f"Wine name: {identity.get('name', '')}\n"
            f"Vintage: {identity.get('year', '')}\n"
            f"Region: {identity.get('region', '')}"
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
        if not citations:
            raise WineResearchError('No sourced results were returned. No details were saved.')

        unique_citations = []
        seen_urls = set()
        for citation in citations:
            if citation['url'] not in seen_urls:
                seen_urls.add(citation['url'])
                unique_citations.append(citation)

        return {
            'match_status': parsed_json.get('match_status', 'uncertain'),
            'matched_name': str(parsed_json.get('matched_name') or '')[:200],
            'matched_vintage': str(parsed_json.get('matched_vintage') or '')[:10],
            'drinking_window': str(parsed_json.get('drinking_window') or '')[:200],
            'cellaring_notes': str(parsed_json.get('cellaring_notes') or '')[:2000],
            'citations': unique_citations[:10],
        }
    except WineResearchError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise WineResearchError('Wine detail search returned unreadable details.') from exc
