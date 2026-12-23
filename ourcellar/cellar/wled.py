import ipaddress
import json
from urllib import error, request


class WLEDError(Exception):
    pass


class WLEDConfigurationError(WLEDError, ValueError):
    pass


class _RejectRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_wled_address(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except ipaddress.AddressValueError as exc:
        raise WLEDConfigurationError('Enter a private IPv4 address for WLED.') from exc
    private_networks = (
        ipaddress.IPv4Network('10.0.0.0/8'),
        ipaddress.IPv4Network('172.16.0.0/12'),
        ipaddress.IPv4Network('192.168.0.0/16'),
    )
    if not any(ip in network for network in private_networks):
        raise WLEDConfigurationError('Enter a private IPv4 address for WLED.')
    return str(ip)


def build_cell_segments(row, column, settings, segment_lengths):
    if row < 1 or column < 1:
        raise WLEDConfigurationError('Rack coordinates must be positive.')
    if settings.x_segment == settings.y_segment:
        raise WLEDConfigurationError('X and Y must use different WLED segments.')

    segments = []
    for segment_id, start, step, coordinate in (
        (settings.x_segment, settings.x_start, settings.x_step, column),
        (settings.y_segment, settings.y_start, settings.y_step, row),
    ):
        length = segment_lengths.get(segment_id)
        index = start + (coordinate - 1) * step
        if not step or length is None or index < 0 or index >= length:
            raise WLEDConfigurationError('The rack mapping is outside a WLED segment.')
        segments.append({
            'id': segment_id,
            'i': [0, length, '000000', index, '00FF00'],
        })
    return segments


def sync_pick_lights(settings, row=None, column=None):
    address = validate_wled_address(settings.address)
    if settings.x_segment == settings.y_segment:
        raise WLEDConfigurationError('X and Y must use different WLED segments.')
    url = f'http://{address}/json/state'
    opener = request.build_opener(request.ProxyHandler({}), _RejectRedirect())

    def exchange(payload=None):
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        outgoing = request.Request(
            url, data=data, headers={'Content-Type': 'application/json'},
            method='POST' if payload is not None else 'GET',
        )
        try:
            with opener.open(outgoing, timeout=2) as response:
                result = json.loads(response.read(65537))
        except (error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise WLEDError('Could not communicate with the WLED controller.') from exc
        if not isinstance(result, dict) or result.get('success') is False:
            raise WLEDError('The WLED controller returned an invalid response.')
        return result

    if row is None and column is None:
        exchange({'seg': [
            {'id': settings.x_segment, 'on': False},
            {'id': settings.y_segment, 'on': False},
        ]})
        return
    if row is None or column is None:
        raise WLEDConfigurationError('Both rack coordinates are required.')

    state = exchange()
    try:
        lengths = {segment['id']: segment['len'] for segment in state['seg']}
        segments = build_cell_segments(row, column, settings, lengths)
    except (KeyError, TypeError) as exc:
        raise WLEDError('The WLED controller returned invalid segment information.') from exc

    exchange({
        'on': True,
        'bri': settings.brightness,
        'seg': [
            {'id': settings.x_segment, 'on': True},
            {'id': settings.y_segment, 'on': True},
        ],
    })
    exchange({'seg': segments})