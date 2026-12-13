"""Bounded assembly shared by exactly matched aircraft-report layouts."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
from typing import Callable


@dataclass(frozen=True)
class ReportLayout:
    number: str
    prefix: str
    profile: str
    scan: Callable
    parse: Callable
    view: Callable


def timestamp(frame):
    value = frame.get('timestamp')
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if math.isfinite(value):
            datetime.fromtimestamp(value, timezone.utc)
            return value
    except (ValueError, OSError, OverflowError):
        pass
    return None


def scan_sections(body, prefix, order, patterns):
    """Validate only slash-terminated sections, including split tags/numbers."""
    if body and prefix.startswith(body):
        return {}
    if not body.startswith(prefix):
        return None
    tokens = body[len(prefix):].split('/')
    sections = {}
    for index, token in enumerate(tokens[:-1]):
        if index >= len(order):
            return None
        tag = order[index]
        if not token.startswith(tag) or not re.fullmatch(patterns[tag], token[len(tag):]):
            return None
        sections[tag] = token[len(tag):]
    pending = tokens[-1]
    if pending:
        if len(sections) >= len(order):
            return None
        expected = order[len(sections)]
        if not (expected.startswith(pending) or pending.startswith(expected)):
            return None
        if not re.fullmatch(r'[A-Z0-9,+. -]*', pending):
            return None
    return sections


class ReportSession:
    """Bounded, conservative application-block assembly for one input stream."""
    def __init__(self, layouts, max_age=120, max_groups=64, max_bytes=8192):
        if max_age <= 0 or max_groups < 1 or max_bytes < 1:
            raise ValueError('Report assembly limits must be positive')
        self.layouts = tuple(layouts)
        self.max_age, self.max_groups, self.max_bytes = max_age, max_groups, max_bytes
        self.groups = OrderedDict()

    def reset(self):
        self.groups.clear()

    @staticmethod
    def incomplete(decoded, reason, layout, parts=()):
        """Surface a recognized broken chain without inventing any new fields."""
        decoded['notes'].append('Report%s not assembled: ' % layout.number + reason)
        if decoded['profile'] not in (None, layout.profile):
            return decoded
        fields = dict(decoded['fields'])
        fields.update(report_complete=False, assembly={'description': reason, 'parts': list(parts), 'complete': False})
        decoded['fields'] = fields
        if decoded['profile'] == layout.profile:
            decoded['summary'] = decoded['summary'].replace('/complete]', '/incomplete]')
            decoded['display_lines'].insert(0, reason)
        else:
            # Keep the original fallback and its real payload visible. This
            # status describes the previous chain, not an unknown new format.
            decoded['display_lines'] = ['Previous Report%s incomplete: ' % layout.number + reason, *decoded.get('display_lines', [])]
        return decoded

    @staticmethod
    def identity(frame):
        sequence = re.fullmatch(r'([A-Z][0-9]{2})([A-Z])', frame.get('msgno', ''))
        tail, flight, station, mode = (frame.get(name, '') for name in ('tail', 'flight', 'station_id', 'mode'))
        if not (sequence and re.fullmatch(r'[A-Z0-9-]{3,10}', tail)
                and re.fullmatch(r'[A-Z0-9]{2,12}', flight) and isinstance(station, str)
                and len(station) <= 64 and isinstance(mode, str) and len(mode) <= 1):
            return None
        return (station, tail, flight, mode, sequence[1]), sequence[2]

    def process(self, decoded, location='input'):
        frame = decoded['raw']
        decoded['source_location'] = location
        now = timestamp(frame)
        if now is not None:
            for key, state in list(self.groups.items()):
                if now - state['started'] > self.max_age:
                    del self.groups[key]
        text = frame.get('text', '')
        if frame.get('label') != 'H1' or not isinstance(text, str) or not text.startswith('#DFB'):
            return decoded
        identified = self.identity(frame)
        if identified is None or now is None or ('end' in frame and type(frame['end']) is not bool):
            return decoded
        key, part = identified
        body, more = text[4:], frame.get('end') is True
        state = self.groups.get(key)
        signature = (body, more)
        layout = state['layout'] if state else None
        if state and state.get('blocked'):
            return self.incomplete(decoded, 'Assembly unavailable: ' + state['blocked'], layout, state.get('known_parts', ()))
        if state and part in state['parts']:
            if state['parts'][part]['signature'] == signature and abs(now - state['started']) <= self.max_age:
                decoded['notes'].append('Duplicate application part %s; not appended or assembled again.' % part)
                if state.get('report'):
                    result = layout.view(state['report'], frame, status='duplicate', groups=(),
                                  assembly={'description': 'Duplicate part %s; original frame retained.' % part,
                                            'parts': list(state['parts']), 'complete': state['complete'], 'duplicate': True})
                    decoded.update(result)
                return decoded
            reason = 'Conflicting/reused part %s; report incomplete, waiting for a fresh opening after expiry.' % part
            self.groups[key] = {'started': now, 'blocked': reason, 'layout': layout, 'known_parts': list(state['parts'])}
            return self.incomplete(decoded, reason, layout, state['parts'])
        if part == 'A':
            layout = next((candidate for candidate in self.layouts
                           if body and (body.startswith(candidate.prefix) or candidate.prefix.startswith(body))), None)
            opening_scan = layout.scan(body) if layout else None
            if opening_scan is None or len(body) > self.max_bytes:
                return decoded
            if key not in self.groups and len(self.groups) >= self.max_groups:
                self.groups.popitem(last=False)
            state = {'started': now, 'last_time': now, 'body': '', 'parts': OrderedDict(),
                     'emitted': set(), 'complete': False, 'layout': layout}
            self.groups[key] = state
        elif state is None:
            return decoded
        expected = chr(ord('A') + len(state['parts']))
        reason = None
        if part != expected or state['complete']:
            reason = ('Missing %s before %s; report incomplete.' % (expected, part)
                      if part > expected else 'Out-of-order application part; report incomplete.')
        elif now < state['last_time'] or now - state['started'] > self.max_age:
            reason = 'out-of-order or expired reception time'
        elif state['parts'] and not next(reversed(state['parts'].values()))['more']:
            reason = 'a previous part was already final'
        elif len(state['body']) + len(body) > self.max_bytes:
            reason = 'report size limit exceeded'
        if reason:
            self.groups[key] = {'started': now, 'blocked': reason, 'layout': layout, 'known_parts': list(state['parts'])}
            return self.incomplete(decoded, reason, layout, state['parts'])
        joined = state['body'] + body
        layout = next((candidate for candidate in self.layouts
                       if joined.startswith(candidate.prefix) or candidate.prefix.startswith(joined)), layout)
        state['layout'] = layout
        sections = opening_scan if part == 'A' else layout.scan(joined)
        if sections is None:
            reason = 'Unsupported/conflicting section layout; report incomplete.'
            self.groups[key] = {'started': now, 'blocked': reason, 'layout': layout, 'known_parts': list(state['parts'])}
            return self.incomplete(decoded, reason, layout, state['parts'])
        state['body'], state['last_time'] = joined, now
        state['parts'][part] = {'signature': signature, 'more': more, 'timestamp': now,
                               'block_id': frame.get('block_id'), 'source': location, 'text': text}
        complete = not more
        report = layout.parse(joined, frame, complete=complete, sections=sections)
        if complete and report is None:
            reason = 'Final block did not complete the validated report schema; report incomplete.'
            self.groups[key] = {'started': now, 'blocked': reason, 'layout': layout, 'known_parts': list(state['parts'])}
            return self.incomplete(decoded, reason, layout, state['parts'])
        if report is None:
            return decoded
        state['report'], state['complete'] = report, complete
        fresh = set(report['groups']) - state['emitted']
        selected = report['groups'] if complete else fresh
        parts = list(state['parts'])
        description = ('Complete derived report from parts %s.' if complete else
                       'Partial report through %s; waiting for %s.')
        description = description % (', '.join(parts) if complete else (part, chr(ord(part) + 1)))
        provenance = [{'part': name, 'timestamp': data['timestamp'], 'block_id': data['block_id'],
                       'source': data['source'], 'text': data['text']} for name, data in state['parts'].items()]
        result = layout.view(report, frame, groups=selected,
                      assembly={'description': description, 'parts': parts, 'complete': complete,
                                'source_frames': provenance})
        decoded.update(result)
        state['emitted'].update(report['groups'])
        return decoded
