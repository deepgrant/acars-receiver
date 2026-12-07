"""Matched A321/IAE Report 04 fields and conservative per-input assembly.

The received frames remain independent evidence. Only a contiguous A-to-final
application sequence can supply a complete derived report. Other aircraft,
engine software/layouts and unknown numeric sections receive no new units.
"""
from collections import OrderedDict

from acars_report_session import ReportLayout, ReportSession, scan_sections, timestamp
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo


PREFIX = 'A04/A32104,1,1/'
ORDER = ('CC', 'C1', 'CE', 'EC', 'EE', 'N1', 'N2', 'S1', 'S2', 'T1', 'T2', 'V1', 'V2', 'V3', 'V4')
EASTERN = ZoneInfo('America/New_York')
SOURCES = (
    'https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=pdf&FileName=Attachment+9+-+ACARS+Traffic+Log_Redacted-Rel.pdf&ID=8442116#page=26',
    'https://www.theairlinepilots.com/forumarchive/concepts-procedures/performance-monitoring.pdf#page=171',
)
PATTERNS = {
    'CC': r'[A-Z0-9-]{3,10},[A-Z]{3}[0-9]{2},[0-9]{6},[A-Z]{4},[A-Z]{4},[A-Z0-9]{1,8}',
    'C1': r'[0-9X]{2},[0-9X]{5},[0-9X]{4},[0-9X]{2},[0-9X]{4},[0-9X],[0-9X]{4},[0-9X]{2},[A-Z0-9]',
    'CE': r'(?:[0-9]{4}|[+-][0-9]{3}),(?:[0-9]{5}|-[0-9]{4}),[0-9]{3},[0-9]{3},[0-9]{4},[0-9]{3},I62024',
    'EC': r'[0-9]{6},[0-9]{5},[0-9]{5},[A-Z0-9]{2}',
    'EE': r'[0-9]{6},[0-9]{5},[0-9]{5},[A-Z0-9]{2}',
    'N1': r'[0-9]{2}(?:,[0-9]{2}){7},[0-9]{4},[0-9]{4}',
    'N2': r'[0-9]{2}(?:,[0-9]{2}){7},[0-9]{4},[0-9]{4}',
    'S1': r'[0-9]{4}(?:,[0-9]{4}){6}',
    'S2': r'[0-9]{4}(?:,[0-9]{4}){6}',
    'T1': r'[0-9]{4},[0-9]{4},[0-9]{3},[0-9]{5},[0-9]{4},[0-9]{5}',
    'T2': r'[0-9]{4},[0-9]{4},[0-9]{3},[0-9]{5},[0-9]{4},[0-9]{5}',
    'V1': r'[A-Z0-9]{5},[0-9]{5},[0-9]{5},[0-9]{3},[0-9]{3},[0-9]{4},[01],[01]',
    'V2': r'[A-Z0-9]{5},[0-9]{5},[0-9]{5},[0-9]{3},[0-9]{3},[0-9]{4},[01],[01]',
    'V3': r'[0-9X]{3},[0-9X]{3},[0-9X]{3},[0-9X]{3},[0-9]{4},[0-9]',
    'V4': r'[0-9X]{3},[0-9X]{3},[0-9X]{3},[0-9X]{3},[0-9]{4},[0-9]',
}
MONTHS = {name: number for number, name in enumerate(
    ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'), 1)}


def scan(body):
    return scan_sections(body, PREFIX, ORDER, PATTERNS)


def report_time(day, clock, frame):
    month = MONTHS.get(day[:3])
    if month is None:
        return None
    value = timestamp(frame)
    # The report omits its year. Do not invent a dated event without reception.
    years = (datetime.fromtimestamp(value, timezone.utc).year,) if value is not None else (2000,)
    candidates = []
    for year in (years[0] - 1, years[0], years[0] + 1):
        try:
            candidates.append(datetime(year, month, int(day[3:]), int(clock[:2]),
                                       int(clock[2:4]), int(clock[4:]), tzinfo=timezone.utc))
        except ValueError:
            pass
    if not candidates:
        return None
    if value is None:
        return {'token': day + ' ' + clock, 'year_inferred': False,
                'display': '%s %s:%s:%sZ (year unavailable)' % (day, clock[:2], clock[2:4], clock[4:])}
    event = min(candidates, key=lambda candidate: abs(candidate.timestamp() - value))
    return {'token': day + ' ' + clock, 'year_inferred': True, 'utc': event.isoformat(),
            'display': '%s (%s)' % (event.astimezone(EASTERN).strftime('%Y-%m-%d %H:%M:%S %Z'),
                                    event.strftime('%H:%M:%SZ'))}


def parse_report(body, frame, complete=False, sections=None):
    sections = scan(body) if sections is None else sections
    if sections is None or 'CE' not in sections:
        return None
    if complete and (tuple(sections) != ORDER or not body.endswith('/')):
        return None
    tail, day, clock, departure, destination, flight = sections['CC'].split(',')
    if frame.get('tail') and tail != frame['tail']:
        return None
    event = report_time(day, clock, frame)
    if event is None:
        return None
    tat, palt, cas, mach, weight, cg, software = sections['CE'].split(',')
    fields = {'sublabel': 'DF', 'layout': 'A321 IAE Report 04 / I62024',
              'registration': tail, 'departure': departure, 'destination': destination,
              'header_flight': flight, 'report_time': event, 'sections': sections,
              'total_air_temperature_c': int(tat) / 10, 'pressure_altitude_ft': int(palt),
              'calibrated_airspeed_kt': int(cas), 'mach': int(mach) / 1000,
              'cg_percent': int(cg) / 10, 'gross_weight_raw': weight, 'software': software,
              'report_complete': complete, 'engines': {}}
    if not (-100 <= fields['total_air_temperature_c'] <= 100 and 0 <= fields['cg_percent'] <= 100):
        return None
    groups = OrderedDict([
        ('header', ['A321 / IAE layout; %s -> %s; header flight %s' % (departure, destination, flight),
                    'Reported ' + event['display']]),
        ('environment', ['Air temp (total) %+.1f C; pressure altitude %d ft' % (
            fields['total_air_temperature_c'], fields['pressure_altitude_ft']),
            'Calibrated airspeed %d kt; Mach %.3f; center of gravity %.1f%%' % (
                fields['calibrated_airspeed_kt'], fields['mach'], fields['cg_percent'])]),
    ])
    for number in (1, 2):
        tag = 'S%d' % number
        if tag not in sections:
            continue
        actual, egt, n1, n2, fuel, limit, command = sections[tag].split(',')
        engine = {'epr_actual': int(actual) / 1000, 'epr_command': int(command) / 1000,
                  'epr_limit': int(limit) / 1000, 'egt_c': int(egt) / 10,
                  'n1_percent': int(n1) / 10, 'n2_percent': int(n2) / 10, 'fuel_flow_raw': fuel}
        if not (all(0.5 <= engine[key] <= 3 for key in ('epr_actual', 'epr_command', 'epr_limit'))
                and 0 <= engine['n1_percent'] <= 125 and 0 <= engine['n2_percent'] <= 125):
            return None
        fields['engines'][str(number)] = engine
        groups[tag] = [
            'Engine %d pressure ratio: actual %.3f; commanded %.3f; limit %.3f' % (
                number, engine['epr_actual'], engine['epr_command'], engine['epr_limit']),
            '  Exhaust temp %.1f C; fan (N1) %.1f%%; core (N2) %.1f%%' % (
                engine['egt_c'], engine['n1_percent'], engine['n2_percent']),
        ]
    return {'fields': fields, 'groups': groups}


def view(report, frame, *, status=None, groups=None, assembly=None):
    sequence = re.fullmatch(r'[A-Z][0-9]{2}([A-Z])', frame.get('msgno', ''))
    part = sequence[1] if sequence else '?'
    complete = report['fields']['report_complete']
    state = status or ('complete' if complete else 'partial')
    fields = dict(report['fields'])
    if assembly is not None:
        fields['assembly'] = assembly
    rendered = []
    if assembly is not None:
        rendered.append(assembly['description'])
    selected = report['groups'] if groups is None else groups
    for name, lines in report['groups'].items():
        if name in selected:
            rendered.extend(lines)
    notes = ['Only the matched A321/IAE I62024 layout is interpreted.',
             'Report time is separate from reception; its omitted year is inferred near reception when available.',
             'Other sections and original frames remain raw; no engine health diagnosis is made.',
             'Weight/fuel unit configuration is unverified. Weight raw %s would be %d lb only with U.S. scaling.' % (
                 fields['gross_weight_raw'], int(fields['gross_weight_raw']) * 100)]
    for number, engine in fields['engines'].items():
        notes.append('Engine %s fuel flow raw %s would be %d lb/h only with U.S. scaling.' % (
            number, engine['fuel_flow_raw'], int(engine['fuel_flow_raw']) * 10))
    notes.extend('Layout: ' + source for source in SOURCES)
    return {'meaning': 'Takeoff report', 'profile': 'a321-iae-report04-v1', 'fields': fields,
            'summary': 'Takeoff report [%s/%s]' % (part, state), 'display_lines': rendered, 'notes': notes}


def interpret_frame(body, frame):
    complete = (('end' not in frame or type(frame['end']) is bool)
                and frame.get('end') is not True and body.endswith('/')
                and bool(re.fullmatch(r'[A-Z][0-9]{2}A', frame.get('msgno', ''))))
    report = parse_report(body, frame, complete=complete)
    return view(report, frame) if report is not None else None


LAYOUT = ReportLayout('04', PREFIX, 'a321-iae-report04-v1', scan, parse_report, view)


class Report04Session(ReportSession):
    """Compatibility wrapper for a stream containing only the Report04 layout."""
    def __init__(self, max_age=120, max_groups=64, max_bytes=8192):
        super().__init__((LAYOUT,), max_age, max_groups, max_bytes)
