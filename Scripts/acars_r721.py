"""Qualified, inferred view of the observed A220 T8 R721V0201 variant.

There is no verified manufacturer field dictionary for this report. Recognition
requires its exact observed version/header and complete /O layout. Position and
air-data meanings are hypotheses with independent plausibility checks; every
received field remains available as raw text.
"""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo


EASTERN = ZoneInfo('America/New_York')
PROFILE = 'a220-r721v0201-inferred-v1'
HEADER_PATTERNS = (
    r'R721V0201', r'180302', r'', r' [A-Z0-9-]{3,10}', r'5318410-07',
    r'[0-9]{6}', r'[0-9]{6}', r'[0-9]{5}', r'[A-Z]{4}', r'[A-Z]{4}',
    r'[0-9]{2}:[0-9]{2}:[0-9]{2}', r'20[0-9]{2}:[0-9]{2}:[0-9]{2}',
    r'[A-Z]{3}[0-9]{1,4} *', r'000010', r'[0-9]{6}', r'',
)
# Zero-based indices start at the first value following "/O,". Widths and
# decimal precision are part of this observed variant, not generic CSV guesses.
PAYLOAD_PATTERNS = (
    *(r'[0-9]{1,3}\.[0-9]',) * 2,
    *(r'[0-9]{6}',) * 2,
    *(r'-?[0-9]{1,2}\.[0-9]{4}',) * 2,
    *(r'-?[0-9]{1,3}\.[0-9]{4}',) * 2,
    *(r'[0-9]{1,3}\.[0-9]',) * 2,
    *(r'-?[0-9]{1,3}\.[0-9]{2}',) * 2,
    *(r'[0-9]{2}',) * 2,
    *(r'-?[0-9]{1,3}\.[0-9]',) * 2,
    *(r'[0-9]{1,4}\.[0-9]',) * 2,
    r'[0-9]{4,5}', r'', r'',
    *(r'[0-9]{4,5}',) * 2,
    *(r'-?[0-9]{1,3}\.[0-9]{3}',) * 8,
    *(r'(?:[0-9]{4,5})?',) * 2,
    *(r'-?[0-9]{1,3}\.[0-9]{4}',) * 3,
    *(r'[0-9]{1,5}\.[0-9]',) * 2,
    *(r'[0-9]{4,5}',) * 2,
    *(r'[01]\.[0-9]{5}',) * 4,
)


def matches(tokens, patterns):
    return len(tokens) == len(patterns) and all(
        re.fullmatch(pattern, token) for token, pattern in zip(tokens, patterns))


def recorded_time(day, clock):
    """The full date is transmitted; UTC is an explicit, qualified assumption."""
    try:
        year, month, date = map(int, day.split(':'))
        hour, minute, second = map(int, clock.split(':'))
        event = datetime(year, month, date, hour, minute, second, tzinfo=timezone.utc)
    except ValueError:
        return None
    return {'date_token': day, 'time_token': clock, 'date_inferred': False,
            'timezone_confidence': 'inferred', 'assumed_timezone': 'UTC',
            'utc': event.isoformat(),
            'display': '%s (%s)' % (
                event.astimezone(EASTERN).strftime('%Y-%m-%d %H:%M:%S %Z'),
                event.strftime('%Y-%m-%d %H:%M:%SZ'))}


def positions(values):
    pairs = [{'pair': number + 1, 'latitude': float(values[4 + number]),
              'longitude': float(values[6 + number]), 'field_confidence': 'inferred',
              'payload_indices': [4 + number, 6 + number]}
             for number in range(2)]
    if (any(abs(pair['latitude']) > 90 or abs(pair['longitude']) > 180 for pair in pairs)
            or abs(pairs[0]['latitude'] - pairs[1]['latitude']) > .02
            or abs(pairs[0]['longitude'] - pairs[1]['longitude']) > .02):
        return None
    return pairs


def air_data(values):
    channels = []
    residuals = []
    for number in range(4):
        total, static, mach = (float(values[index + number]) for index in (23, 27, 40))
        if not (-100 <= total <= 100 and -100 <= static <= 60 and 0 <= mach <= 1.2):
            return None
        calculated = (static + 273.15) * (1 + .2 * mach ** 2) - 273.15
        residual = total - calculated
        if abs(residual) > .1:
            return None
        residuals.append(residual)
        channels.append({'channel': number + 1, 'field_confidence': 'inferred',
                         'candidate_total_air_temperature_c': total,
                         'candidate_static_air_temperature_c': static,
                         'candidate_mach': mach,
                         'payload_indices': {'candidate_total_air_temperature_c': 23 + number,
                                             'candidate_static_air_temperature_c': 27 + number,
                                             'candidate_mach': 40 + number}})
    check = {'formula': '(static + 273.15) * (1 + 0.2 * Mach^2) - 273.15 = total',
             'residuals_c': residuals, 'maximum_absolute_residual_c': max(map(abs, residuals)),
             'tolerance_c': .1, 'passed': True, 'qualification': 'plausibility only; meanings and scales remain inferred'}
    return channels, check


def air_data_lines(channels):
    lines = ['Inferred air data; channels are not engine assignments.',
             '%-14s %8s %8s %8s %8s' % ('Candidate*', 'Ch1', 'Ch2', 'Ch3', 'Ch4')]
    for label, key, formatting in (
            ('Total temp C*', 'candidate_total_air_temperature_c', '%+.3f'),
            ('Static temp C*', 'candidate_static_air_temperature_c', '%+.3f'),
            ('Mach*', 'candidate_mach', '%.5f')):
        lines.append('%-14s %8s %8s %8s %8s' % (
            label, *(formatting % channel[key] for channel in channels)))
    lines.append('* Meanings/scales inferred; no verified dictionary.')
    return lines


def interpret_frame(body, frame):
    if (frame.get('label') != 'H1' or not frame.get('text', '').startswith('#T8B')
            or frame.get('end', False) is not False
            or body.count('/O,') != 1):
        return None
    header_text, payload_text = body.split('/O,')
    header, payload = header_text.split(','), payload_text.split(',')
    if (not matches(header, HEADER_PATTERNS) or len(header[12]) != 8
            or len(payload) != len(PAYLOAD_PATTERNS) + 1 or payload[-1] != ':'):
        return None
    values = payload[:-1]
    if not matches(values, PAYLOAD_PATTERNS) or bool(values[31]) == bool(values[32]):
        return None
    tail = header[3][1:]
    if not frame.get('tail') or tail != frame['tail']:
        return None
    event = recorded_time(header[11], header[10])
    pairs, candidate_air_data = positions(values), air_data(values)
    if event is None or pairs is None or candidate_air_data is None:
        return None
    channels, cross_check = candidate_air_data
    fields = {'sublabel': 'T8', 'layout': 'Observed A220 R721V0201 / 180302 / 5318410-07',
              'report_complete': True, 'registration': tail, 'header_flight': header[12].strip(),
              'departure': header[8], 'destination': header[9], 'report_time': event,
              'field_confidence': 'inferred',
              'inferred_fields': ['positions', 'air_data_channels', 'inferred_engine_ids',
                                  'report_time.assumed_timezone'],
              'positions': pairs, 'air_data_channels': channels, 'air_data_cross_check': cross_check,
              'inferred_engine_ids': [{'header_field': index, 'raw': header[index],
                                       'field_confidence': 'inferred', 'engine_assignment': None}
                                      for index in (5, 6)],
              'header_fields_raw': header, 'payload_fields_raw': values}
    lines = ['Aircraft %s; callsign %s' % (tail, fields['header_flight']),
             'Route %s -> %s' % (header[8], header[9]),
             'Recorded ' + event['display'],
             'Recorded timezone inferred UTC; reception is separate.',
             'Inferred approximate position (paired coordinates):']
    for pair in pairs:
        lat, lon = pair['latitude'], pair['longitude']
        lines.append('  Pair %d: %.4f%s %.4f%s' % (
            pair['pair'], abs(lat), 'N' if lat >= 0 else 'S', abs(lon), 'E' if lon >= 0 else 'W'))
    lines.extend(['Inferred engine IDs (raw; ordering unverified):',
                  '  ID field 1: %s | ID field 2: %s' % (header[5], header[6]),
                  *air_data_lines(channels)])
    return {'meaning': 'A220 (inferred)', 'profile': PROFILE, 'fields': fields,
            'summary': 'A220 R721V0201 (inferred)', 'display_lines': lines,
            'notes': ['No manufacturer R721V0201 field dictionary verified; only this exact observed variant is recognized.',
                      'Position, candidate air-data meanings/scales and engine-ID interpretation are INFERRED.',
                      'The paired decimal coordinate slots must be in range and agree within 0.02 degree on each axis.',
                      'All four candidate air-data triples must satisfy the displayed ideal temperature/Mach relation within 0.1 candidate C; this is a plausibility check, not proof.',
                      'Plausibility check: maximum temperature relation residual %.3f candidate C.' % cross_check['maximum_absolute_residual_c'],
                      'Engine-ID ordering/left-right assignment is unknown; four air-data channels are not mapped to engines.',
                      'Recorded date/time is separate from reception; the explicit date is preserved and its timezone is inferred as UTC.',
                      'Unknown numeric fields retain their raw text and have no assigned meanings or engineering units.']}
