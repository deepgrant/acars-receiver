"""Matched A321 REP001/REP002 reports; undocumented engineering rows stay raw.

The section order and field widths are restricted to the observed W52053 and
W52071 layouts.  EC/EE share the documented Airbus ESN/EHRS/ECYC header;
the remaining engine measurements are deliberately not assigned units.
"""
from collections import OrderedDict
import re

from acars_report_session import ReportLayout
from acars_takeoff import PATTERNS as TAKEOFF_PATTERNS, report_time


PREFIX = 'A321,'
PROFILE = 'a321-rep-cruise-v1'
HEADER = re.compile(r'A321,([0-9]{6}),1,1,TB000000/REP(001|002),64,01,4/')
HEADER_TEMPLATE = 'A321,000000,1,1,TB000000/REP001,64,01,4/'
TEMPERATURE = r'(?:[NP][0-9]{3}|[+-][0-9]{3}|[0-9]{4})'
ENVIRONMENT = (TEMPERATURE + r',(?:[0-9]{5}|-[0-9]{4}),[0-9]{3},[0-9]{3},'
               r'[0-9]{4},[0-9]{3}')
COMMON_ORDER = ('CC', 'C0', 'C1', 'CE', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9',
                'EC', 'EE', 'F1', 'G1', 'H1', 'I1', 'J1', 'K1', 'L1', 'M1', 'N1', 'O1',
                'P1', 'Q1', 'R1', 'S1', 'T1', 'U1', 'V1', 'W1', 'X1', 'Y1', 'Z1',
                '1F', '1G', '1H', '1I', '1J', '1K', '1L', '1M', '1R', '1S', '1T',
                '1U', '1V', '1W', '1X', '1Y', '1Z')
PATTERNS = {
    'CC': TAKEOFF_PATTERNS['CC'], 'C0': r'SW[0-9]{12}', 'C1': TAKEOFF_PATTERNS['C1'],
    'CE': ENVIRONMENT + r',W520(?:53|71)', 'CN': ENVIRONMENT,
    **dict.fromkeys(('C2', 'C6'), r'1020420-[23]-121'),
    **dict.fromkeys(('C3', 'C7'), r'(?:[0-9]{7}|3PXA[TU][0-9]{5})'),
    **dict.fromkeys(('C4', 'C8'), r'5321231-23'),
    **dict.fromkeys(('C5', 'C9'), r'5321160-07'),
    **dict.fromkeys(('EC', 'EE'), r'[0-9]{6},[0-9]{5},[0-9]{5},[0-9]{3},[0-9]{3},[0-9]{5}'),
    **dict.fromkeys(('G1', 'H1'), r'[0-9]{5}(?:,[0-9]{5}){5}'),
    **dict.fromkeys(('I1', 'J1'), r'[0-9]{5}(?:,[0-9]{4}){3}(?:,[0-9]{5}){2}'),
    **dict.fromkeys(('K1', 'L1'), r'(?:[0-9]{3}|N[0-9]{2}),[0-9]{5}(?:,[0-9]{4}){3},[0-9]{5},[0-9]{4}'),
    **dict.fromkeys(('M1', 'N1'), r'[0-9]{4}(?:,[0-9]{4}){5},[0-9]{5}'),
    **dict.fromkeys(('O1', 'P1'), r'[0-9]{3},[0-9]{3},[0-9]{4},[0-9]{5},[0-9]{3},' + TEMPERATURE + r',[0-9]{4}'),
    **dict.fromkeys(('Q1', 'R1'), r'[0-9]{4}(?:,[0-9]{4}){6}'),
    **dict.fromkeys(('S1', 'T1'), r'[0-9]{5}(?:,[0-9]{5}){3},[0-9]{4},[0-9]{4}'),
    **dict.fromkeys(('U1', 'V1'), r'[0-9]{5},[0-9]{5},[0-9]{4},[0-9]{4},[0-9]{5},[0-9]{4}'),
    **dict.fromkeys(('W1', 'X1'), r'[0-9]{5},[0-9]{5},[0-9]{6},[0-9]{5},[0-9]{3},[0-9]{5}'),
    **dict.fromkeys(('Y1', 'Z1'), TEMPERATURE + r'(?:,[0-9]{4}){5},[0-9]{3}'),
    **dict.fromkeys(('1F', '1G'), r'[0-9]{4},[0-9]{4},' + TEMPERATURE + r',[0-9]{4},[0-9]{5},[0-9]{4}'),
    **dict.fromkeys(('1H', '1I'), TEMPERATURE + r'(?:,[0-9]{4}){3},[0-9]{3},(?:N[0-9]{4}|[0-9]{5}),[0-9]{4}'),
    **dict.fromkeys(('1J', '1K'), TEMPERATURE + r',[0-9]{3}(?:,[0-9]{4}){4},[0-9]{3}'),
    **dict.fromkeys(('1R', '1S', '1T', '1U', '1V', '1W', '1X', '1Y', '1Z', '1A',
                    '1B', '1C', '2A', '2B', '2C'), r'[0-9A-FX]{5}(?:,[0-9A-FX]{5}){5}'),
    **dict.fromkeys(('1D', '1E'), r'[0-9A-F]{5},-----,-----,-----,XXXXX'),
    **dict.fromkeys(('2D', '2E'), r'[0-9A-F]{5},-----,-----,-----,XXXXX,[0-9]{4}'),
    **dict.fromkeys(('2F', '2G'), r'[0-9]{4},N[0-9]{4},[0-9]{3},[0-9]{4},(?:[0-9]{5}|N[0-9]{4}),N[0-9]{3},N[0-9]{3}'),
}
SOURCES = (
    'https://ntrs.nasa.gov/api/citations/19950018204/downloads/19950018204.pdf#page=81',
    'https://www.theairlinepilots.com/forumarchive/concepts-procedures/performance-monitoring.pdf#page=155',
    'https://www.theairlinepilots.com/forumarchive/concepts-procedures/performance-monitoring.pdf#page=70',
)


def order_for(number):
    order = COMMON_ORDER
    if number == '002':
        order = (*order[:4], 'CN', *order[4:])
    return (*order, *(('1A', '1B', '1C', '1D', '1E') if number == '001' else
                     ('2A', '2B', '2C', '2D', '2E', '2F', '2G')))


def opening_prefix(body):
    """Accept a split header without interpreting a still-ambiguous report."""
    if len(body) >= len(HEADER_TEMPLATE):
        return False
    for index, char in enumerate(body):
        if 5 <= index < 11:
            valid = char.isascii() and char.isdigit()
        elif index == HEADER_TEMPLATE.index('REP001') + 5:
            valid = char in '12'
        else:
            valid = char == HEADER_TEMPLATE[index]
        if not valid:
            return False
    return bool(body)


def scan(body):
    match = HEADER.match(body)
    if match is None:
        return {} if opening_prefix(body) else None
    number = match[2]
    order = order_for(number)
    tokens = body[match.end():].split('/')
    sections = {}
    patterns = dict(PATTERNS)
    patterns['F1'] = (r'[0-9]{2},' + (r'[0-9]{2},' if number == '002' else '') + TEMPERATURE
                      + r',[0-9]{5},[0-9]{3},[0-9]{3}')
    for tag in ('1L', '1M'):
        patterns[tag] = r'[0-9]{5},[0-9]{5},[0-9]{5},[0-9]{4},[0-9]{4},[0-9]{%d}' % (5 if number == '002' else 4)
    for index, token in enumerate(tokens[:-1]):
        if index >= len(order):
            return None
        tag = order[index]
        if not token.startswith(tag) or not re.fullmatch(patterns[tag], token[len(tag):]):
            return None
        sections[tag] = token[len(tag):]
    pending = tokens[-1]
    if len(sections) == len(order):
        return sections if pending in ('', ':') else None
    if pending:
        expected = order[len(sections)]
        if not (expected.startswith(pending) or pending.startswith(expected)):
            return None
        if not re.fullmatch(r'[A-Z0-9,+. -]*', pending):
            return None
    return sections


def environment(token):
    tat, altitude, cas, mach, weight, cg, *software = token.split(',')
    temperature = (-int(tat[1:]) if tat.startswith('N') else int(tat[1:])
                   if tat.startswith('P') else int(tat)) / 10
    fields = {'total_air_temperature_c': temperature, 'pressure_altitude_ft': int(altitude),
              'calibrated_airspeed_kt': int(cas), 'mach': int(mach) / 1000,
              'gross_weight_raw': weight, 'cg_percent': int(cg) / 10}
    if software:
        fields['software'] = software[0]
    if not (-100 <= temperature <= 100 and -2000 <= int(altitude) <= 60000
            and int(cas) <= 600 and int(mach) <= 1200 and int(cg) <= 1000):
        return None
    return fields


def environment_lines(tag, fields):
    return ['%s total air temp %+.1f C; pressure alt %d ft' % (
                tag, fields['total_air_temperature_c'], fields['pressure_altitude_ft']),
            '%s CAS %d kt; Mach %.3f; CG %.1f%%' % (
                tag, fields['calibrated_airspeed_kt'], fields['mach'], fields['cg_percent'])]


def engine_lines(engines):
    rows = [('Serial (ESN)', 'serial'), ('Hours (EHRS)', 'hours'), ('Cycles (ECYC)', 'cycles')]
    lines = ['%-20s %9s | %9s' % ('Engine field', 'Engine 1', 'Engine 2')]
    for label, key in rows:
        lines.append('%-20s %9s | %9s' % (label, engines['1'][key], engines['2'][key]))
    return lines


def parse(body, frame, complete=False, sections=None):
    match = HEADER.match(body)
    sections = scan(body) if sections is None else sections
    if match is None or sections is None or 'CE' not in sections:
        return None
    if not complete and frame.get('end') is not True:
        # A final standalone frame with a missing/malformed terminator is raw,
        # rather than a seemingly valid partial engineering report.
        return None
    number = match[2]
    if complete and (tuple(sections) != order_for(number) or not body.endswith('/:')):
        return None
    tail, day, clock, departure, destination, flight = sections['CC'].split(',')
    if frame.get('tail') and tail != frame['tail']:
        return None
    event, env = report_time(day, clock, frame), environment(sections['CE'])
    cn = environment(sections['CN']) if 'CN' in sections else None
    if event is None or env is None or ('CN' in sections and cn is None):
        return None
    fields = dict(env, sublabel='DF', layout='A321 REP%s / %s' % (number, env['software']),
                  aircraft_type='A321', report_number=number, report_sequence=match[1],
                  registration=tail, departure=departure, destination=destination,
                  header_flight=flight, report_time=event, report_complete=complete,
                  sections=sections, engines={})
    for engine, tag in (('1', 'EC'), ('2', 'EE')):
        if tag in sections:
            serial, hours, cycles, *other = sections[tag].split(',')
            fields['engines'][engine] = {'serial': serial, 'hours': int(hours),
                                         'cycles': int(cycles), 'other_raw': other}
    groups = OrderedDict([
        ('header', ['A321; software %s; %s -> %s; header flight %s' % (env['software'], departure, destination, flight),
                    'Recorded ' + event['display']]),
        ('environment', environment_lines('CE', env)),
    ])
    if cn is not None:
        fields['cn_environment'] = cn
        groups['cn_environment'] = environment_lines('CN', cn)
    if len(fields['engines']) == 2:
        groups['engines'] = engine_lines(fields['engines'])
    return {'number': number, 'fields': fields, 'groups': groups}


def view(report, frame, *, status=None, groups=None, assembly=None):
    fields = dict(report['fields'])
    if assembly is not None:
        fields['assembly'] = assembly
    sequence = re.fullmatch(r'[A-Z][0-9]{2}([A-Z])', frame.get('msgno', ''))
    part = sequence[1] if sequence else '?'
    state = status or ('complete' if fields['report_complete'] else 'partial')
    title = 'REP001 engine cruise' if report['number'] == '001' else 'REP002 cruise performance'
    selected = report['groups'] if groups is None else groups
    lines = [assembly['description']] if assembly else []
    for name, group in report['groups'].items():
        if name in selected:
            lines.extend(group)
    meaning = 'REP001 cruise' if report['number'] == '001' else 'REP002 performance'
    return {'meaning': meaning, 'profile': PROFILE, 'fields': fields,
            'summary': title + ' [%s/%s]' % (part, state), 'display_lines': lines,
            'notes': ['Only the matched A321 W52053/W52071 REP001/REP002 layouts are interpreted.',
                      'Recorded report time is separate from reception; its omitted year is inferred near reception when available.',
                      'ESN is engine serial, EHRS engine hours and ECYC engine cycles; remaining engine fields stay raw.',
                      'CE and CN are separate atmospheric sets, not engine parameters; CAS is calibrated airspeed and CG center of gravity.',
                      'Gross weight scale/units and other numeric section meanings are unverified and remain raw.',
                      'Original frames are retained; no engine health diagnosis is made.',
                      *('Common header: ' + source for source in SOURCES)]}


# The number is intentionally neutral until the variable opening header has
# identified REP001/REP002; a split unknown report retains a generic fallback.
LAYOUT = ReportLayout('A321', PREFIX, PROFILE, scan, parse, view)
