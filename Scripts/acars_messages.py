"""Conservative interpretation and ASCII display of acarsdec JSON frames.

Profiles are documented in docs/acars-report-formats-osint.md and README.md.
Received frames remain independent; matched logical reports are derived views.
"""
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from acars_reports import interpret_frame as interpret_aircraft_report
from acars_r721 import interpret_frame as interpret_r721


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / 'config/message-aircraft.json'
EASTERN = ZoneInfo('America/New_York')
LABELS = {
    'H1': 'Avionics', '_d': 'Demand / response', 'Q0': 'Link test',
    'SA': 'Media advisory', 'B6': 'ADS-C', 'BA': 'CPDLC',
    'B9': 'ATIS request', '5D': 'ATIS request', 'B0': 'ATS logon',
    '5U': 'Weather request', 'Q7': 'Delay message',
}
AIRLINE_LABELS = {'10', '12', '15', '16', '1L', '20', '22', '24', '30', '32', '5Z'}
EVENTS = dict(zip(('QA', 'QB', 'QC', 'QD', 'QP', 'QQ', 'QR', 'QS'),
                  ('OUT', 'OFF', 'ON', 'IN', 'OUT', 'OFF', 'ON', 'IN')))
SOURCES = {'M1': 'FMC', 'M2': 'FMC', 'DF': 'Flight data acquisition', 'CF': 'Central fault reporting'}
LINKS = {'V': 'VHF ACARS', 'S': 'SATCOM', '2': 'VDL2'}
TRP_SOURCE = ('https://github.com/airframesio/acars-decoder-typescript/blob/'
              'aacbd17eb09cbc4456c13bb545e54f1f0eafd823/lib/plugins/Label_H1_TRP.ts')
TRP_UNITS_SOURCE = ('https://github.com/airframesio/acars-decoder-typescript/blob/'
                    'aacbd17eb09cbc4456c13bb545e54f1f0eafd823/lib/types/weather_observation.ts')
CF_SOURCE = ('https://bea.aero/fileadmin/documents/docspa/2009/f-cp090601e1.en/'
             'pdf/f-cp090601e1.en.pdf#page=52')
RED = '\x1b[31m'
RESET = '\x1b[0m'


def color_enabled(mode, stream, channel='stdout', environment=None):
    """Use the wrapper's original terminal status when Gradle pipes its Exec."""
    if mode not in ('auto', 'always', 'never'):
        raise ValueError('Color must be auto, always or never')
    if mode != 'auto':
        return mode == 'always'
    env = os.environ if environment is None else environment
    if env.get('NO_COLOR') or env.get('TERM') == 'dumb':
        return False
    inherited = env.get('ACARS_%s_TTY' % channel.upper())
    if inherited in ('0', '1'):
        return inherited == '1'
    return bool(getattr(stream, 'isatty', lambda: False)())


def no_active_alert(text):
    """Explicit clear/negative reports are not positive aircraft alerts."""
    normalized = ' '.join(text.upper().split())
    return bool(re.fullmatch(
        r'(?:NO|ZERO) (?:ACTIVE |CURRENT )?(?:FAULTS?|WARNINGS?|ERRORS?)'
        r'(?: (?:DETECTED|FOUND|PRESENT|REPORTED))?\.?'
        r'|(?:FAULTS?|WARNINGS?|ERRORS?) (?:CLEAR|CLEARED)\.?|NIL|NONE', normalized))


def cf_report_time(token, frame):
    """The header has YYMMDDHHMM; keep century resolution explicit."""
    reception = reception_time(frame.get('timestamp'))
    year = 2000 + int(token[:2])
    if reception:
        century = (reception.year // 100) * 100
        candidates = [century + int(token[:2]) + offset for offset in (-100, 0, 100)]
        year = min(candidates, key=lambda value: abs(value - reception.year))
    try:
        return datetime(year, int(token[2:4]), int(token[4:6]), int(token[6:8]),
                        int(token[8:10]), tzinfo=timezone.utc)
    except ValueError:
        return None


def interpret_cf(body, frame):
    """Recognize documented CF warning/fault reports, not every CF payload.

    BEA's p.51 diagrams distinguish the seven-character WRN reference from
    the six-character FLR ATA reference, followed by a two-digit flight phase.
    """
    warning = re.fullmatch(r'\.1/WRN/WN([0-9]{10}) +([0-9]{7})([0-9]{2})([A-Z][^\r\n]*)', body)
    fault = re.fullmatch(r'\.1/FLR/FR([0-9]{10}) +([0-9]{6})([0-9]{2})'
                         r'([A-Z0-9]+) +([A-Z0-9]+)(,[^\r\n]*)', body)
    if warning or fault:
        match = warning or fault
        event = cf_report_time(match[1], frame)
        if event is None:
            return None
        reference, phase = match[2], match[3]
        fields = {'sublabel': 'CF', 'report_time_token': match[1],
                  'report_time_utc': event.isoformat(), 'reference': reference,
                  'ata_chapter': reference[:2], 'flight_phase': phase}
        if warning:
            text = warning[4].strip()
            kind = 'warning'
        else:
            fields.update(source=fault[4], fault_class_code=fault[5], raw_fault_fields=fault[6])
            parts = fault[6].split(',')
            if len(parts) < 3 or parts[-1] not in ('HARD', 'INTERMITTENT') or not parts[-2].strip():
                return None
            text = parts[-2].strip()
            fields['fault_classification'] = parts[-1]
            kind = 'fault'
        if not text:
            return None
        fields['reported_text'] = text
        fields['report_kind'] = kind
        chapter = '34 Navigation' if reference[:2] == '34' else reference[:2]
        phase_text = '06 (cruise)' if phase == '06' else phase
        lines = []
        if text == 'NAV LS TUNING DISAGREE':
            lines.append('Landing system tuning disagreement')
        local = event.astimezone(EASTERN)
        lines.append('Reported %s (%s)' % (local.strftime('%Y-%m-%d %H:%M %Z'),
                                           event.strftime('%Y-%m-%d %H:%MZ')))
        lines.append('ATA %s; reference %s; phase %s' % (chapter, reference, phase_text))
        if fault:
            lines.append('Source %s; class code as sent %s; reported %s' % (
                fields['source'], fields['fault_class_code'], fields['fault_classification']))
        inactive = no_active_alert(text)
        return {'meaning': 'Aircraft ' + kind, 'profile': 'cf-' + kind + '-v1',
                'alert_kind': None if inactive else kind,
                'fields': fields, 'summary': ('Report: ' if inactive else 'Warning: ' if warning else 'Fault: ') + text,
                'display_lines': lines,
                'notes': ['CF report category does not establish cockpit severity or a failed component.',
                          'Reported time is separate from reception; century resolved near reception, otherwise 20YY.',
                          'Reference retained as sent; no subgroup meaning assigned.', 'Layout: ' + CF_SOURCE,
                          *(['Landing-system terminology: https://safetyfirst.airbus.com/lets-use-xls/']
                            if text == 'NAV LS TUNING DISAGREE' else [])]}

    # A literal diagnostic error line with its report context is affirmative;
    # the word ERROR somewhere in a generic payload is insufficient.
    lines = payload_lines(body)
    affirmative = {'INPUT BUS ERROR': 'error', 'INTERNAL FAULT': 'fault', 'CH A&B FAULT': 'fault'}
    matched = [line.strip() for line in lines if line.strip() in affirmative]
    if (matched
            and any(re.fullmatch(r'Equation ID: [A-Z0-9-]+ *', line.strip())
                    or line.strip() == 'LRU DIAGNOSTIC DATA' for line in lines)):
        kind = 'error' if any(affirmative[text] == 'error' for text in matched) else 'fault'
        return {'meaning': 'Aircraft ' + kind, 'profile': 'cf-diagnostic-alert-v1',
                'alert_kind': kind, 'fields': {'sublabel': 'CF', 'reported_diagnostics': matched},
                'summary': kind.capitalize() + ': ' + '; '.join(matched), 'display_lines': lines,
                'notes': ['Literal affirmative diagnostic with equation/LRU context; other fields unparsed.']}
    return None


def payload_lines(text):
    """Honor encoded text lines, leaving lone CR and other controls inert."""
    return re.split(r'\r\n|\n', text)


def trp70_tail(text):
    """Validate the 47-character suffix of the observed widebody TRP layout.

    It begins 23 characters into a 70-character row, inside an opaque field.
    No physical meaning is assigned to the intervening numeric/state fields.
    """
    if len(text) != 47:
        return None
    widths = (4, 4, 5, 5, 6, 7, 6, 3, 7)
    patterns = (r'[0-9]{4}', r'[0-9]{4}', r'[0-9]\.[0-9]{3}', r'[0-9]\.[0-9]{3}',
                r' *-?[0-9]+\.[0-9]{2}', r' *-?[0-9]+\.[0-9]{2}', r' *[0-9]+',
                r' *-?[0-9]{1,3}', r' +[0-9]+[A-Z]*')
    tokens, offset = [], 0
    for width, pattern in zip(widths, patterns):
        token = text[offset:offset + width]
        if not re.fullmatch(pattern, token):
            return None
        tokens.append(token)
        offset += width
    temperature = int(tokens[7])
    if not -90 <= temperature <= 60:
        return None
    return {'true_airspeed_kt': int(tokens[1]), 'static_air_temperature_c': temperature}


def trp70_observation(text):
    """Decode only the exact 70-character variant verified in local captures."""
    if len(text) != 70:
        return None
    latitude, longitude, altitude = text[:8], text[8:17], text[17:22]
    if not (re.fullmatch(r' *-?[0-9]{1,2}\.[0-9]{4}', latitude)
            and re.fullmatch(r' *-?[0-9]{1,3}\.[0-9]{4}', longitude)
            and re.fullmatch(r'[0-9]{5}', altitude)
            and re.fullmatch(r'[0-9]', text[22])):
        return None
    tail = trp70_tail(text[23:])
    if tail is None or abs(float(latitude)) > 90 or abs(float(longitude)) > 180:
        return None
    return dict(tail, latitude=float(latitude), longitude=float(longitude),
                pressure_altitude_ft=int(altitude), raw=text,
                unparsed_fields=[text[22:27], text[31:41], text[41:54],
                                 text[54:60], text[63:70]])


def interpret_trp70(body, frame):
    """A source-backed partial decode, including headerless continuation blocks.

    The public decoder qualifies on a TRP header. Headerless recognition here
    additionally requires two complete strict rows; the frozen reference has
    the corresponding A/header and B/continuation frames on lines 277-278.
    """
    lines = payload_lines(body)
    header = re.fullmatch(r'TRP ([A-Z]{4}) ([A-Z]{4}) ([ 0-9]+) ([0-9]{6})', lines[0])
    if header and not valid_time(header[4]):
        return None
    continuation = re.fullmatch(r'([A-Z][0-9]{2})([B-Z])', frame.get('msgno', ''))
    if header is None and (continuation is None or
                           (trp70_tail(lines[0]) is None and trp70_observation(lines[0]) is None)):
        return None
    observations = []
    for number, line in enumerate(lines, 1):
        observation = trp70_observation(line)
        if observation is not None:
            observations.append(dict(observation, payload_line=number))
    if len(observations) < (1 if header else 2):
        return None
    fields = {'sublabel': 'DF', 'observations': observations,
              'header_present': bool(header), 'unparsed_lines': []}
    rendered = []
    if header:
        fields.update(departure=header[1], destination=header[2],
                      header_time_utc=header[4], raw_header=lines[0])
        rendered.append('Route %s -> %s; report time %s' % (
            header[1], header[2], utc_time(header[4])))
    sample = 0
    for number, line in enumerate(lines, 1):
        if header and number == 1:
            continue
        observation = next((item for item in observations if item['payload_line'] == number), None)
        if observation is not None:
            sample += 1
            rendered.append('Sample %d: %s; pressure alt %s ft; TAS %d kt; SAT %d C' % (
                sample, position_text((observation['latitude'], observation['longitude'])),
                format(observation['pressure_altitude_ft'], ','), observation['true_airspeed_kt'],
                observation['static_air_temperature_c']))
            continue
        # The A-to-B split in fixed reference lines 277-278 independently
        # establishes this suffix alignment. Never fill its absent prefix.
        suffix = trp70_tail(line) if number == 1 and not header else None
        if suffix is not None:
            fields['leading_partial'] = dict(suffix, raw=line, payload_line=number,
                                              missing_fields=['latitude', 'longitude', 'pressure_altitude_ft'])
            rendered.append('Partial: position/alt missing; TAS %d kt; SAT %d C' % (
                suffix['true_airspeed_kt'], suffix['static_air_temperature_c']))
        else:
            fields['unparsed_lines'].append({'payload_line': number, 'raw': line})
            rendered.append('Unparsed/partial line %d: %s' % (number, line))
    sequence = re.fullmatch(r'[A-Z][0-9]{2}([A-Z])', frame.get('msgno', ''))
    part = sequence[1] if sequence else '?'
    state = 'more' if frame.get('end') is True else 'final'
    return {'meaning': 'Weather track', 'profile': 'trp-widebody70-v1', 'fields': fields,
            'summary': 'Weather track [%s/%s]' % (part, state), 'display_lines': rendered,
            'notes': ['Partial layout decode; no sample timestamps or complete-report claim.',
                      'Header present in this block.' if header else 'Opening/header absent from this block.',
                      'Leading partial, if present, is aligned to the 47-character row suffix.',
                      'Other numeric/state fields remain uninterpreted, including OFF.',
                      'Layout: ' + TRP_SOURCE, 'Units: ' + TRP_UNITS_SOURCE]}


def fragment_status(frame):
    """Describe frame identity without reassembling or assuming prior receipt."""
    sequence = re.fullmatch(r'([A-Z][0-9]{2})([A-Z])', frame.get('msgno', ''))
    status = []
    if sequence:
        status.append('Report %s, part %s%s' % (
            sequence[1], sequence[2], ' (continuation)' if sequence[2] != 'A' else ''))
    if 'end' in frame and type(frame['end']) is not bool:
        status.append('invalid continuation flag; completeness unknown')
    else:
        status.append('more blocks follow (ETB)' if frame.get('end') is True else 'final block (no ETB flag)')
    if sequence and sequence[2] != 'A':
        status.append('earlier parts not verified')
    return '; '.join(status)


def ascii_text(value):
    """Keep terminal escapes, line breaks, Unicode, and bidi controls inert."""
    text = str(value)
    result = []
    for character in text:
        code = ord(character)
        if 32 <= code < 127:
            result.append(character)
        elif character == '\n':
            result.append(r'\n')
        elif character == '\r':
            result.append(r'\r')
        elif character == '\t':
            result.append(r'\t')
        elif code <= 255:
            result.append('\\x%02x' % code)
        elif code <= 65535:
            result.append('\\u%04x' % code)
        else:
            result.append('\\U%08x' % code)
    return ''.join(result)


def compact_registration(tail):
    """Only hyphens and letter case vary; do not guess other registration edits."""
    return tail.upper().replace('-', '')


def compatible_registration(left, right):
    """An omitted hyphen is an alias; moving a hyphen is a different spelling."""
    return (left.upper() == right.upper() or
            (compact_registration(left) == compact_registration(right)
             and ('-' not in left or '-' not in right)))


def catalog_registration(catalog, tail):
    """Prefer an exact key, allowing a hyphen variant only when unambiguous."""
    exact = tail.upper()
    if exact in catalog:
        return exact
    if isinstance(catalog, AircraftCatalog):
        candidate = catalog.aliases.get(compact_registration(exact))
        return candidate if candidate and compatible_registration(candidate, exact) else None
    aliases = [key for key in catalog if compatible_registration(key, exact)]
    return aliases[0] if len(aliases) == 1 else None


class AircraftCatalog(dict):
    """Index unique hyphen aliases once, keeping per-frame lookups constant time."""
    def __init__(self, entries):
        super().__init__(entries)
        self.aliases = {}
        for tail in self:
            compact = compact_registration(tail)
            self.aliases[compact] = tail if compact not in self.aliases else None


def load_catalog(path=DEFAULT_CATALOG):
    """Dated, attributed partial registration associations; never flight prefixes."""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    aircraft = data.get('aircraft') if isinstance(data, dict) else None
    if not isinstance(aircraft, dict):
        raise ValueError('Aircraft catalog must contain an aircraft object')
    result = {}
    for tail, entry in aircraft.items():
        if not isinstance(tail, str) or not isinstance(entry, dict):
            raise ValueError('Aircraft catalog entries must be named objects')
        for field in ('source', 'as_of'):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                raise ValueError('Catalog entry %s needs a nonempty %s' % (tail, field))
        if not any(entry.get(field) for field in ('type', 'model', 'airline')):
            raise ValueError('Catalog entry %s needs a type, model or airline' % tail)
        for field in ('type', 'model', 'airline'):
            if field in entry and (not isinstance(entry[field], str) or not entry[field].strip()):
                raise ValueError('Catalog entry %s needs a nonempty %s when present' % (tail, field))
        datetime.strptime(entry['as_of'], '%Y-%m-%d')
        normalized = tail.upper()
        if normalized in result:
            raise ValueError('Duplicate aircraft catalog registration: ' + tail)
        result[normalized] = dict(entry)
    return AircraftCatalog(result)


def reception_time(timestamp):
    if isinstance(timestamp, bool) or not isinstance(timestamp, (float, int)):
        return None
    try:
        if not math.isfinite(timestamp):
            return None
        return datetime.fromtimestamp(timestamp, timezone.utc).astimezone(EASTERN)
    except (OverflowError, OSError, ValueError):
        return None


def valid_time(token):
    return (bool(re.fullmatch(r'\d{4}(?:\d{2})?', token))
            and int(token[:2]) < 24 and int(token[2:4]) < 60
            and (len(token) == 4 or int(token[4:]) < 60))


def utc_time(token):
    return ':'.join(token[i:i + 2] for i in range(0, len(token), 2)) + 'Z'


def coordinates(latitude, longitude, ns, ew):
    if not (0 <= latitude <= 90 and 0 <= longitude <= 180):
        return None
    return (latitude if ns == 'N' else -latitude,
            longitude if ew == 'E' else -longitude)


def position_text(position):
    lat, lon = position
    return '%.4f%s %.4f%s' % (abs(lat), 'N' if lat >= 0 else 'S',
                              abs(lon), 'E' if lon >= 0 else 'W')


def interpret(frame, allow_payload=True):
    """Only dispatch when both label and a supported layout match."""
    label = frame.get('label', '')
    text = frame.get('text', '')
    result = {'meaning': LABELS.get(label, 'Airline-specific' if label in AIRLINE_LABELS else 'Unknown label'),
              'profile': None, 'fields': {}, 'summary': text, 'notes': []}
    fields = result['fields']
    if not isinstance(text, str):
        result['summary'] = str(text)
        result['notes'].append('Non-string text field; no payload interpretation')
        return result
    if not allow_payload:
        result['notes'].append('Payload interpretation withheld; original text shown.')
        return result

    # This FST01 variant uses decimal degrees, unlike the FMC POS profile.
    fst = re.fullmatch(r'FST01([A-Z]{4})([A-Z]{4})([NS])(\d{6})([EW])(\d{7})(\d{3})([ \t][^\r\n]*)?', text)
    if label == '15' and fst:
        dep, dst, ns, lat, ew, lon, level, remaining = fst.groups()
        position = coordinates(int(lat) / 10000, int(lon) / 10000, ns, ew)
        if position:
            fields.update(departure=dep, destination=dst, position=position,
                          flight_level=int(level), unparsed_tail=remaining or '')
            result.update(profile='fst01-decimal-v1', meaning='Flight status',
                          summary='%s -> %s %s FL%s' % (dep, dst, position_text(position), level))
            # This exact FST field position includes an explicit M/P sign and
            # literal Celsius suffix. The adjacent numbers remain opaque.
            temperature = re.fullmatch(r'\s+(\d{1,3})\s+(\d{1,3})\s+([MP])(\d{1,2})C(?:\s+(.*))?', remaining or '')
            if temperature:
                first, second, sign, value, rest = temperature.groups()
                fields['temperature_c'] = int(value) * (-1 if sign == 'M' else 1)
                result['summary'] += ' Temp %d C' % fields['temperature_c']
                opaque = ' '.join(part for part in (first, second, rest) if part)
            else:
                opaque = (remaining or '').strip()
            if opaque:
                result['summary'] += ' | ' + opaque
            result['notes'].append('FST01 profile; other numeric fields retain unknown meanings/units')
            return result

    body = text
    sublabel = re.match(r'#([A-Z0-9]{2})B', text) if label == 'H1' else None
    if sublabel:
        source = sublabel[1]
        body = text[4:]
        fields['sublabel'] = source
        result['summary'] = '%s (#%sB)\n%s' % (SOURCES.get(source, source), source, body)
    else:
        source = None

    if label == 'H1' and source == 'DF':
        report = interpret_aircraft_report(body, frame)
        if report is not None:
            return report
        track = interpret_trp70(body, frame)
        if track is not None:
            return track
    if label == 'H1' and source == 'CF':
        alert = interpret_cf(body, frame)
        if alert is not None:
            return alert
    if label == 'H1' and source == 'T8':
        report = interpret_r721(body, frame)
        if report is not None:
            return report

    # Degrees plus minutes in tenths, not decimal degrees. Unparsed fields
    # and any application checksum remain visible in the original payload.
    pos = re.fullmatch(r'POS([NS])(\d{2})(\d{3})([EW])(\d{3})(\d{3}),([^,]*),(\d{6}),(\d{3}),([^,]*),(\d{6}),([^,]*)(?:,(.*))?', body)
    if label == 'H1' and source in ('M1', 'M2') and pos:
        ns, latd, latm, ew, lond, lonm, waypoint, report, level, next_wp, eta, following, extra = pos.groups()
        position = coordinates(int(latd) + int(latm) / 600,
                               int(lond) + int(lonm) / 600, ns, ew)
        if position and int(latm) < 600 and int(lonm) < 600 and valid_time(report) and valid_time(eta):
            fields.update(position=position, waypoint=waypoint, report_time_utc=report,
                          flight_level=int(level), next_waypoint=next_wp,
                          next_eta_utc=eta, following_waypoint=following,
                          unparsed_tail=extra or '')
            result.update(profile='fmc-pos-ddm-v1', meaning='FMC position',
                          summary='FMC POS %s FL%s %s %s next %s %s' % (
                              position_text(position), level, waypoint,
                              utc_time(report), next_wp, utc_time(eta)))
            result['notes'].append('FMC POS profile; application checksum not verified; remaining values unparsed')
            return result

    # PRG tagged fields are safe to extract independently of its opaque /PR
    # numbers. Never infer altitude, speed, fuel or ETA from that section.
    if label == 'H1' and source in ('M1', 'M2') and body.startswith('PRG/'):
        destination = re.search(r'/DT([A-Z]{4}),((?:0[1-9]|[12]\d|3[0-6])[LRC]?),', body)
        timestamp = re.search(r'/TS(\d{6}),(\d{6})(?:/|[0-9A-F]{4}$)', body)
        if destination:
            fields.update(destination=destination[1], runway=destination[2])
            summary = 'FMC PRG %s runway %s' % (destination[1], destination[2])
            if timestamp and valid_time(timestamp[1]):
                fields.update(report_time_utc=timestamp[1], report_date_token=timestamp[2])
                summary += ' ' + utc_time(timestamp[1])
            result.update(profile='fmc-prg-tags-v1', meaning='FMC progress', summary=summary)
            result['notes'].append('Tagged destination/time only; /PR values and application checksum not decoded')
            return result

    advisory = re.fullmatch(r'0([EL])(.)(\d{6})([^/]*)(?:/(.*))?', text)
    if label == 'SA' and advisory and valid_time(advisory[3]):
        state, link, clock, available, additional = advisory.groups()
        fields.update(state=state, link=link, report_time_utc=clock,
                      available_links=available, additional_text=additional)
        status = 'established' if state == 'E' else 'lost'
        result.update(profile='media-advisory-v0', meaning='Link ' + status,
                      summary='%s %s %s; available: %s' % (
                          LINKS.get(link, link), status, utc_time(clock),
                          ', '.join(LINKS.get(c, c) for c in available) or '(none listed)'))
        return result

    if label in EVENTS:
        airports = 8 if label in ('QP', 'QQ', 'QR', 'QS') else 4
        if re.fullmatch(r'[A-Z]{%d}\d{4}[^\r\n]*' % airports, text) and valid_time(text[airports:airports + 4]):
            event = EVENTS[label]
            fields.update(departure=text[:4], event=event,
                          event_time_utc=text[airports:airports + 4],
                          unparsed_tail=text[airports + 4:])
            route = text[:4]
            if airports == 8:
                fields['destination'] = text[4:8]
                route += ' -> ' + text[4:8]
            result.update(profile='oooi-short-v1', meaning=event + ' event',
                          summary='%s %s %s' % (route, event, utc_time(fields['event_time_utc'])))
            result['notes'].append('Event date unresolved; HHMM is UTC, separate from reception time')
            return result
    if text and result['profile'] is None:
        result['notes'].append('No matching payload layout; original text shown')
    return result


def decode_frame(frame, catalog=None, *, allow_payload=True):
    if not isinstance(frame, dict):
        raise ValueError('Expected a JSON object for an ACARS frame')
    for field in ('label', 'mode', 'tail', 'flight', 'msgno', 'block_id'):
        if field in frame and not isinstance(frame[field], str):
            raise ValueError('Expected string field: ' + field)
    decoded = interpret(frame, allow_payload=allow_payload)
    instant = reception_time(frame.get('timestamp'))
    catalog = catalog or {}
    metadata = catalog.get(catalog_registration(catalog, frame.get('tail', '')), {})
    decoded.update(raw=frame, reception=instant, metadata=metadata)
    return decoded


class TextTable:
    """Wrap message text; retain every frame including retransmissions."""
    def __init__(self, stream, width=200, details=False, color='auto', error_stream=None):
        if width < 60:
            raise ValueError('Table width must be at least 60 characters')
        self.stream, self.width, self.details = stream, width, details
        self.error_stream = sys.stderr if error_stream is None else error_stream
        self.use_color = color_enabled(color, stream)
        self.error_color = color_enabled(color, self.error_stream, 'stderr')
        self.wide = width >= 180
        self.columns = ([('Time', 8), ('Mode', 4), ('Aircraft', 9), ('Type', 4),
                         ('Model', 22), ('Flight', 8), ('Airline', 18),
                         ('Label', 5), ('Meaning', 18), ('Blk', 3)] if self.wide else
                        [('Time', 8), ('Aircraft', 9), ('Flight', 8), ('Label', 5), ('Blk', 3)])
        self.prefix_width = sum(n for _, n in self.columns) + 3 * len(self.columns)
        self.count = 0

    def line(self, text='', alert=False):
        safe = ascii_text(text)
        self.stream.write((RED + safe + RESET if alert and self.use_color else safe) + '\n')
        self.stream.flush()

    def error(self, text):
        safe = ascii_text(text)
        self.error_stream.write((RED + safe + RESET if self.error_color else safe) + '\n')
        self.error_stream.flush()

    def header(self, source, title='ACARS', frame_note='One row per received block; duplicates retained.'):
        for text in (title + ' | ' + source,
                     'Reception: America/New_York (EST/EDT). ' + frame_note,
                     'Airline/type/model: dated catalog associations; "-" means unknown. Details include sources/raw.'):
            for line in textwrap.wrap(text, self.width):
                self.line(line)
        self.line(' | '.join(name.ljust(size) for name, size in self.columns) + ' | Message')
        self.line('-' * self.width)

    @staticmethod
    def cell(value, size):
        text = ascii_text(value or '-')
        return (text if len(text) <= size else text[:size - 1] + '~').ljust(size)

    def wrapped(self, prefix, message, alert=False):
        continuation = ' ' * (self.prefix_width if self.wide else 4)
        for number, payload_line in enumerate(payload_lines(message)):
            start = prefix if number == 0 else continuation
            lines = textwrap.wrap(ascii_text(payload_line), width=self.width,
                                  initial_indent=start, subsequent_indent=continuation,
                                  replace_whitespace=False, drop_whitespace=False) or [start]
            for line in lines:
                self.line(line, alert=alert)

    def write(self, decoded):
        frame, metadata = decoded['raw'], decoded['metadata']
        instant = decoded['reception']
        time = instant.strftime('%H:%M:%S') if instant else '--:--:--'
        values = [time, frame.get('mode'), frame.get('tail'), metadata.get('type'),
                  metadata.get('model'), frame.get('flight'), metadata.get('airline'),
                  frame.get('label'), decoded['meaning'], frame.get('block_id')]
        if not self.wide:
            values = [values[i] for i in (0, 2, 5, 7, 9)]
        prefix = ' | '.join(self.cell(value, size) for value, (_, size) in zip(values, self.columns)) + ' | '
        source = decoded['fields'].get('sublabel')
        block_lines = list(decoded.get('display_lines', []))
        message = ' '.join(part for part in (ascii_text(frame.get('msgno', '')), decoded['summary']) if part)
        if frame.get('end') is True and not block_lines:
            message += ' [more blocks follow]'
        # Structured samples and original payload lines retain their boundaries.
        if block_lines:
            message = '\n'.join([message, *block_lines])
        self.wrapped(prefix, message or '(empty body)', alert=decoded.get('alert_kind') in ('warning', 'fault', 'error'))
        if not self.wide:
            info = '; '.join(part for part in (None if block_lines else decoded['meaning'],
                metadata.get('type'), metadata.get('model'), metadata.get('airline')) if part)
            if info:
                self.wrapped('    ', ascii_text(info))
        if self.details:
            if decoded.get('source_location'):
                self.line('  Input: ' + decoded['source_location'])
            self.line('  Reception: ' + (instant.isoformat() if instant else 'invalid/missing timestamp'))
            self.line('  Profile: ' + (decoded['profile'] or 'unmatched'))
            if isinstance(frame.get('error'), (int, float)) and frame['error'] > 0:
                self.line('  Reception quality: %s detected parity errors; decoder accepted this frame.' % frame['error'])
            if frame.get('label') == 'H1' and source:
                self.line('  Source: #%sB / %s' % (source, SOURCES.get(source, source)))
                assembly = decoded['fields'].get('assembly')
                self.line('  Frame: ' + (assembly['description'] if assembly else fragment_status(frame)))
            self.line('  Fields: ' + json.dumps(decoded['fields'], ensure_ascii=True, sort_keys=True))
            for note in decoded['notes']:
                self.line('  Note: ' + note)
            if metadata:
                self.line('  Catalog as of %s: %s' % (metadata['as_of'], metadata['source']))
                attributions = metadata.get('attribution', {})
                for field, attribution in (attributions.items() if isinstance(attributions, dict) else []):
                    self.line('  Catalog %s attribution: %s' % (
                        field, json.dumps(attribution, ensure_ascii=True, sort_keys=True)))
            self.line('  Raw: ' + json.dumps(decoded.get('original_raw', frame), ensure_ascii=True, separators=(',', ':')))
        self.count += 1


def parse_line(line):
    # Python accepts NaN/Infinity by default, though they are not JSON.
    def invalid_constant(token):
        raise ValueError('Invalid JSON constant: ' + token)
    return json.loads(line, parse_constant=invalid_constant)
