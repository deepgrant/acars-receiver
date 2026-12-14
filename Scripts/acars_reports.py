"""Conservative A321 Report 01, 38 and 40 views; opaque fields stay raw.

Report 01's engineering fields match the published Airbus/IAE report. The
Report 38 coordinate slots match the captured A321 TRP layout. Report 40's
environment fields are an explicitly qualified inference from the shared
Airbus field pattern, not a documented trigger or purpose for that report.
"""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import re

from acars_report_session import ReportLayout, ReportSession, scan_sections, timestamp
from acars_takeoff import EASTERN, LAYOUT as TAKEOFF, PATTERNS as TAKEOFF_PATTERNS, report_time
from acars_cruise import LAYOUT as CRUISE


NTSB_SOURCE = ('https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&'
               'FileName=Attachment+9+-+ACARS+Traffic+Log_Redacted-Rel.pdf&ID=8442116#page=35')
AIRBUS_SOURCE = 'https://www.theairlinepilots.com/forumarchive/concepts-procedures/performance-monitoring.pdf#page=68'
TEMPERATURE = r'(?:[NP][0-9]{3}|[0-9]{4}|[+-][0-9]{3})'
ENVIRONMENT = (TEMPERATURE + r',(?:[0-9]{5}|-[0-9]{4}),[0-9]{3},[0-9]{3},[0-9]{4}'
               r',[0-9]{3},I62024')
PREFIX01 = 'A01/A32101,1,1/'
ORDER01 = ('CC', 'C1', 'CE', 'EC', 'EE', 'N1', 'N2', 'S1', 'S2', 'T1', 'T2', 'V1', 'V2', 'V3', 'V4')
PATTERNS01 = {
    'CC': TAKEOFF_PATTERNS['CC'], 'C1': TAKEOFF_PATTERNS['C1'], 'CE': ENVIRONMENT,
    'EC': r'[0-9]{6},[0-9]{5},[0-9]{5},[A-Z0-9]{2},[0-9]{2}',
    'EE': TAKEOFF_PATTERNS['EE'],
    **dict.fromkeys(('N1', 'N2'), r'[0-9]{4}(?:,[0-9]{4}){5},[0-9]{5}'),
    **dict.fromkeys(('S1', 'S2'), r'[0-9]{5},[0-9]{4},[0-9]{4},[0-9]{4},[0-9]{5},[0-9]{3}'),
    **dict.fromkeys(('T1', 'T2'), r'[0-9]{3},[0-9]{3},[0-9]{2},[0-9]{3},[0-9]{2},[0-9]{3},[0-9]{5},' + TEMPERATURE),
    **dict.fromkeys(('V1', 'V2'), r'[A-Z0-9]{5},[0-9]{5},[0-9]{5},[0-9]{3},[0-9]{3},' + TEMPERATURE),
    **dict.fromkeys(('V3', 'V4'), r'[0-9]{3},[0-9]{3},[0-9]{3}'),
}
PREFIX38 = 'A38/A32138,1,1/'
ORDER38 = ('C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C0', 'E1', 'E2', 'E3')
PATTERNS38 = {
    'C1': r'TRP,[0-9]{6},[A-Z]{4},[A-Z]{4},[0-9]{2},[0-9],[0-9]{5}',
    **dict.fromkeys(('C2', 'C3', 'C4', 'C5', 'C6'),
                    r'[+-]?[0-9]{6},[+-]?[0-9]{7},[0-9]{3},[0-9]{5},[0-9]{3},[0-9]{4},[01]'),
    **dict.fromkeys(('C7', 'C8', 'C9', 'C0', 'E1'),
                    r'[0-9]{7},[0-9]{7},[0-9]{4},[0-9]{5},[0-9]{5},[+-]?[0-9]{2}'),
    'E2': r'[0-9]{7},[0-9]{5},[0-9]{5},[0-9]{5},[+-]?[0-9]{4},[0-9]{2},[0-9]{3}',
    'E3': r'[0-9]{3},[0-9]{2}',
}
PREFIX40 = 'A40/A32140,1,1/'
ORDER40 = ('C1', 'C2', 'C3', 'C4')
PATTERNS40 = {'C1': TAKEOFF_PATTERNS['CC'], 'C2': TAKEOFF_PATTERNS['C1'],
              'C3': ENVIRONMENT,
              'C4': r'[0-9]{4}'}


def scan01(body):
    return scan_sections(body, PREFIX01, ORDER01, PATTERNS01)


def scan38(body):
    return scan_sections(body, PREFIX38, ORDER38, PATTERNS38)


def scan40(body):
    return scan_sections(body, PREFIX40, ORDER40, PATTERNS40)


def validated_sections(body, sections, scan, order, complete):
    sections = scan(body) if sections is None else sections
    if sections is None or (complete and (tuple(sections) != order or not body.endswith('/'))):
        return None
    return sections


def temperature(token):
    return (-int(token[1:]) if token.startswith('N') else int(token[1:])
            if token.startswith('P') else int(token)) / 10


def header_fields(token, frame):
    tail, day, clock, departure, destination, flight = token.split(',')
    if frame.get('tail') and tail != frame['tail']:
        return None
    event = report_time(day, clock, frame)
    if event is None:
        return None
    return {'registration': tail, 'departure': departure, 'destination': destination,
            'header_flight': flight, 'report_time': event}


def environment_fields(token):
    values = token.split(',')
    tat, altitude, cas, mach, weight = values[:5]
    fields = {'total_air_temperature_c': temperature(tat), 'pressure_altitude_ft': int(altitude),
              'calibrated_airspeed_kt': int(cas), 'mach': int(mach) / 1000,
              'gross_weight_raw': weight, 'software': values[-1]}
    if len(values) == 7:
        fields['cg_percent'] = int(values[5]) / 10
    if not (-100 <= fields['total_air_temperature_c'] <= 100
            and -2000 <= fields['pressure_altitude_ft'] <= 60000
            and fields['calibrated_airspeed_kt'] <= 600
            and fields['mach'] <= 1.2
            and 0 <= fields.get('cg_percent', 0) <= 100):
        return None
    return fields


def header_lines(fields):
    return ['A321 / IAE layout; %s -> %s; header flight %s' % (
        fields['departure'], fields['destination'], fields['header_flight']),
        'Reported ' + fields['report_time']['display']]


def environment_lines(fields, inferred=False):
    qualifier = 'Inferred ' if inferred else ''
    lines = [qualifier + 'Air temp (total) %+.1f C; pressure altitude %d ft' % (
                fields['total_air_temperature_c'], fields['pressure_altitude_ft']),
             qualifier + 'Calibrated airspeed %d kt; Mach %.3f' % (
                fields['calibrated_airspeed_kt'], fields['mach'])]
    if 'cg_percent' in fields:
        lines[-1] += '; center of gravity %.1f%%' % fields['cg_percent']
    return lines


def engine_lines(engines):
    """A compact comparison fits within 60 columns including indentation."""
    rows = [('EPR actual', 'epr_actual', '%.3f'), ('EPR commanded', 'epr_command', '%.3f'),
            ('Exhaust temp (C)', 'egt_c', '%.1f'), ('Fan N1 (%)', 'n1_percent', '%.1f'),
            ('Core N2 (%)', 'n2_percent', '%.1f')]
    lines = ['%-20s %9s | %9s' % ('Engine field', 'Engine 1', 'Engine 2')]
    for label, key, formatting in rows:
        values = [formatting % engines[number][key] for number in ('1', '2')]
        lines.append('%-20s %9s | %9s' % (label, *values))
    return lines


def parse01(body, frame, complete=False, sections=None):
    sections = validated_sections(body, sections, scan01, ORDER01, complete)
    if sections is None or 'CE' not in sections:
        return None
    header = header_fields(sections['CC'], frame)
    environment = environment_fields(sections['CE'])
    if header is None or environment is None:
        return None
    fields = dict(header, **environment, sublabel='DF', layout='A321 IAE Report 01 / I62024',
                  report_complete=complete, sections=sections, engines={})
    for number in ('1', '2'):
        if 'N' + number not in sections:
            continue
        actual, command, egt, n1, n2, fuel, other = sections['N' + number].split(',')
        engine = {'epr_actual': int(actual) / 1000, 'epr_command': int(command) / 1000,
                  'egt_c': int(egt) / 10, 'n1_percent': int(n1) / 10,
                  'n2_percent': int(n2) / 10, 'fuel_flow_raw': fuel, 'other_raw': other}
        if not (all(.5 <= engine[key] <= 3 for key in ('epr_actual', 'epr_command'))
                and 0 <= engine['n1_percent'] <= 125 and 0 <= engine['n2_percent'] <= 125):
            return None
        fields['engines'][number] = engine
    groups = OrderedDict([('header', header_lines(fields)), ('environment', environment_lines(fields))])
    if len(fields['engines']) == 2:
        groups['engines'] = engine_lines(fields['engines'])
    return {'number': '01', 'meaning': 'Engine cruise report', 'profile': 'a321-iae-report01-v1',
            'fields': fields, 'groups': groups, 'notes': [
                'Only the matched A321/IAE I62024 Report01 layout is interpreted.',
                'Report time is separate from reception; its omitted year is inferred near reception when available.',
                'Weight, fuel flow and other numeric fields retain their raw values; unit configuration is unverified.',
                'Other sections and original frames remain raw; no engine health diagnosis is made.',
                'Layout: ' + NTSB_SOURCE, 'Layout: ' + AIRBUS_SOURCE]}


def clock_report_time(clock, frame):
    """Resolve a date-less header clock near reception and label the inference."""
    utc_clock = ':'.join(clock[index:index + 2] for index in (0, 2, 4)) + 'Z'
    value = timestamp(frame)
    unavailable = {'token': clock, 'date_inferred': False,
                   'display': utc_clock + ' (UTC; date unavailable)'}
    if value is None:
        return unavailable
    try:
        received = datetime.fromtimestamp(value, timezone.utc)
        same_day = received.replace(hour=int(clock[:2]), minute=int(clock[2:4]), second=int(clock[4:]), microsecond=0)
        event = min((same_day + timedelta(days=offset) for offset in (-1, 0, 1)),
                    key=lambda instant: abs(instant.timestamp() - value))
        display = '%s (%s; date inferred near reception)' % (
            event.astimezone(EASTERN).strftime('%Y-%m-%d %H:%M:%S %Z'), utc_clock)
    except (ValueError, OSError, OverflowError):
        return unavailable
    return {'token': clock, 'date_inferred': True, 'utc': event.isoformat(), 'display': display}



def parse38(body, frame, complete=False, sections=None):
    sections = validated_sections(body, sections, scan38, ORDER38, complete)
    if sections is None or 'C1' not in sections:
        return None
    _, clock, departure, destination, *other = sections['C1'].split(',')
    if not (int(clock[:2]) < 24 and int(clock[2:4]) < 60 and int(clock[4:]) < 60):
        return None
    fields = {'sublabel': 'DF', 'layout': 'A321 Report 38 / TRP', 'header_time_utc': clock,
              'departure': departure, 'destination': destination, 'header_other_raw': other,
              'sections': sections, 'positions': [], 'report_complete': complete, 'report_time': clock_report_time(clock, frame)}
    groups = OrderedDict([('header', ['A321 TRP; %s -> %s' % (departure, destination),
                                      'Header time ' + fields['report_time']['display']])])
    for tag in ('C2', 'C3', 'C4', 'C5', 'C6'):
        if tag not in sections:
            continue
        lat, lon, *remaining = sections[tag].split(',')
        latitude, longitude = int(lat) / 10000, int(lon) / 10000
        if abs(latitude) > 90 or abs(longitude) > 180:
            return None
        fields['positions'].append({'section': tag, 'latitude': latitude, 'longitude': longitude,
                                    'other_raw': remaining})
        groups[tag] = ['Position %s: %.4f%s %.4f%s' % (
            tag, abs(latitude), 'N' if latitude >= 0 else 'S',
            abs(longitude), 'E' if longitude >= 0 else 'W')]
    return {'number': '38', 'meaning': 'Track report', 'profile': 'a321-report38-trp-v1',
            'fields': fields, 'groups': groups, 'notes': [
                'Coordinate slots C2-C6 match the observed A321 TRP layout, scaled by 1/10000 degree.',
                'Header omits its date, inferred nearest reception when available; header time is not assigned to individual positions.',
                'No per-position altitude, time or meaning/units for other fields are assumed.',
                'All remaining fields and original frames remain raw.']}


def parse40(body, frame, complete=False, sections=None):
    sections = validated_sections(body, sections, scan40, ORDER40, complete)
    if sections is None or 'C3' not in sections:
        return None
    header = header_fields(sections['C1'], frame)
    environment = environment_fields(sections['C3'])
    if header is None or environment is None:
        return None
    fields = dict(header, **environment, sublabel='DF', layout='A321 IAE Report 40 / I62024',
                  report_complete=complete, sections=sections, field_confidence='inferred',
                  inferred_fields=[name for name in environment if name != 'software'])
    groups = OrderedDict([('header', header_lines(fields)),
                          ('qualification', ['Report 40 environment fields inferred from the shared Airbus pattern.',
                                             'Report purpose/trigger and C4 meaning are unverified.']),
                          ('environment', environment_lines(fields, inferred=True))])
    return {'number': '40', 'meaning': 'Report 40 (inferred)', 'profile': 'a321-iae-report40-inferred-v1',
            'fields': fields, 'groups': groups, 'notes': [
                'INFERRED fields: C3 resembles the matched Airbus environment layout; no Report40-specific dictionary verified.',
                'Report purpose/trigger, C2 and C4 meaning are unknown; their fields remain raw.',
                'Gross weight scale/units are unknown. The observed seven-field C3 layout is required.',
                'Report time is separate from reception; its omitted year is inferred near reception when available.',
                'Comparison layout: ' + NTSB_SOURCE, 'Comparison layout: ' + AIRBUS_SOURCE]}


def view(report, frame, *, status=None, groups=None, assembly=None):
    fields = dict(report['fields'])
    if assembly is not None:
        fields['assembly'] = assembly
    sequence = re.fullmatch(r'[A-Z][0-9]{2}([A-Z])', frame.get('msgno', ''))
    part = sequence[1] if sequence else '?'
    state = status or ('complete' if fields['report_complete'] else 'partial')
    lines = [assembly['description']] if assembly else []
    selected = report['groups'] if groups is None else groups
    for name, group in report['groups'].items():
        if name in selected:
            lines.extend(group)
    title = {'01': 'Engine cruise Report 01', '38': 'Track positions Report 38', '40': 'Report 40'}[report['number']]
    summary = title + ' [%s/%s]' % (part, state)
    if report['number'] == '40':
        summary += ' (environment fields inferred)'
    return {'meaning': report['meaning'], 'profile': report['profile'], 'fields': fields,
            'summary': summary, 'display_lines': lines, 'notes': list(report['notes'])}


REPORT01 = ReportLayout('01', PREFIX01, 'a321-iae-report01-v1', scan01, parse01, view)
REPORT38 = ReportLayout('38', PREFIX38, 'a321-report38-trp-v1', scan38, parse38, view)
REPORT40 = ReportLayout('40', PREFIX40, 'a321-iae-report40-inferred-v1', scan40, parse40, view)
LAYOUTS = (TAKEOFF, REPORT01, REPORT38, REPORT40, CRUISE)


def interpret_frame(body, frame):
    for layout in LAYOUTS:
        if not body.startswith(layout.prefix):
            continue
        complete = (('end' not in frame or type(frame['end']) is bool)
                    and frame.get('end') is not True
                    and (body.endswith('/') or (layout is CRUISE and body.endswith('/:')))
                    and bool(re.fullmatch(r'[A-Z][0-9]{2}A', frame.get('msgno', ''))))
        report = layout.parse(body, frame, complete=complete)
        return layout.view(report, frame) if report is not None else None
    return None


class AircraftReportSession(ReportSession):
    def __init__(self, max_age=120, max_groups=64, max_bytes=8192):
        super().__init__(LAYOUTS, max_age, max_groups, max_bytes)
