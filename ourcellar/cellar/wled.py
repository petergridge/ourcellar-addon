import ipaddress
import json
from urllib import error, request


class WLEDError(Exception):
    pass


class WLEDConfigurationError(WLEDError, ValueError):
    pass


PICK_LIGHT_COLORS = (
    {'name': 'Orange', 'hex': 'E69F00'},
    {'name': 'Sky blue', 'hex': '56B4E9'},
    {'name': 'Teal', 'hex': '009E73'},
    {'name': 'Yellow', 'hex': 'F0E442'},
    {'name': 'Blue', 'hex': '0072B2'},
    {'name': 'Pink', 'hex': 'CC79A7'},
)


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


def _cell_led_range(start, step, coordinate, leds_per_cell, segment_length):
    if coordinate < 1:
        raise WLEDConfigurationError('Rack coordinates must be positive.')
    index = start + (coordinate - 1) * step
    if not step or segment_length is None:
        raise WLEDConfigurationError('The rack mapping is outside a WLED segment.')
    range_start = index if step > 0 else index - leds_per_cell + 1
    range_stop = range_start + leds_per_cell
    if range_start < 0 or range_stop > segment_length:
        raise WLEDConfigurationError('The rack mapping is outside a WLED segment.')
    return index, range_start, range_stop


def _leds_per_cell(settings):
    value = getattr(settings, 'leds_per_cell', 1)
    if value < 1:
        raise WLEDConfigurationError('The LEDs per cell value must be positive.')
    return value


def build_cell_segments(row, column, settings, segment_lengths):
    if row < 1 or column < 1:
        raise WLEDConfigurationError('Rack coordinates must be positive.')
    if settings.x_segment == settings.y_segment:
        raise WLEDConfigurationError('X and Y must use different WLED segments.')

    leds_per_cell = _leds_per_cell(settings)
    segments = []
    for segment_id, start, step, coordinate in (
        (settings.x_segment, settings.x_start, settings.x_step, column),
        (settings.y_segment, settings.y_start, settings.y_step, row),
    ):
        length = segment_lengths.get(segment_id)
        index, range_start, range_stop = _cell_led_range(start, step, coordinate, leds_per_cell, length)
        pixels = [range_start, range_stop, '00FF00'] if leds_per_cell > 1 else [index, '00FF00']
        segments.append({
            'id': segment_id,
            'i': [0, length, '000000', *pixels],
        })
    return segments


def build_pick_segments(cells, settings, segment_lengths):
    if not cells or len(cells) > len(PICK_LIGHT_COLORS):
        raise WLEDConfigurationError('WLED can highlight between one and six cells at a time.')
    if settings.x_segment == settings.y_segment:
        raise WLEDConfigurationError('X and Y must use different WLED segments.')
    leds_per_cell = _leds_per_cell(settings)
    segments = []
    for segment_id, start, step, coordinate_index in (
        (settings.x_segment, settings.x_start, settings.x_step, 1),
        (settings.y_segment, settings.y_start, settings.y_step, 0),
    ):
        length = segment_lengths.get(segment_id)
        if length is None:
            raise WLEDConfigurationError('The rack mapping is outside a WLED segment.')
        pixels = [0, length, '000000']
        for index, cell in enumerate(cells):
            try:
                coordinate = cell[coordinate_index]
            except (IndexError, TypeError) as exc:
                raise WLEDConfigurationError('Invalid rack coordinates.') from exc
            led_index, range_start, range_stop = _cell_led_range(start, step, coordinate, leds_per_cell, length)
            color = PICK_LIGHT_COLORS[index]['hex']
            pixels.extend([range_start, range_stop, color] if leds_per_cell > 1 else [led_index, color])
        segments.append({'id': segment_id, 'i': pixels})
    return segments


def sync_pick_lights(settings, row=None, column=None, cells=None):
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

    if cells is None and row is None and column is None:
        exchange({'seg': [
            {'id': settings.x_segment, 'on': False},
            {'id': settings.y_segment, 'on': False},
        ]})
        return
    if cells is None and (row is None or column is None):
        raise WLEDConfigurationError('Both rack coordinates are required.')
    if cells is not None and (row is not None or column is not None):
        raise WLEDConfigurationError('Supply either one cell or a list of cells.')
    if cells is None:
        cells = [(row, column)]
        single_cell = True
    else:
        cells = list(cells)
        if not cells:
            exchange({'seg': [
                {'id': settings.x_segment, 'on': False},
                {'id': settings.y_segment, 'on': False},
            ]})
            return
        if len(cells) > len(PICK_LIGHT_COLORS):
            raise WLEDConfigurationError('WLED can highlight at most six cells at a time.')
        single_cell = False

    state = exchange()
    try:
        lengths = {segment['id']: segment['len'] for segment in state['seg']}
        if single_cell:
            segments = build_cell_segments(row, column, settings, lengths)
        else:
            segments = build_pick_segments(cells, settings, lengths)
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