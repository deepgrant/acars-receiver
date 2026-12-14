"""Derived console views of dumpvdl2 JSON; native records remain authoritative.

Field names follow dumpvdl2 2.7.0 fmtr-json.c/avlc.c/xid.c and libacars
2.2.3 acars.c. In particular msg_text has its sublabel/MFI removed, and
msg_num excludes msg_num_seq. Native non-ACARS protocol nodes stay distinct.
"""
import math
from datetime import datetime, timezone
from pathlib import Path

from vdl2_reference import airport_name, station_name

from acars_messages import (TextTable, catalog_registration, decode_frame,
                            parse_line, reception_time)

def timestamp(vdl2):
    if not isinstance(vdl2, dict):
        raise ValueError('Expected native dumpvdl2 vdl2 object')
    clock = vdl2.get('t')
    if not isinstance(clock, dict):
        raise ValueError('Expected vdl2.t object with sec/usec')
    sec, usec = clock.get('sec'), clock.get('usec', 0)
    if type(sec) is not int or type(usec) is not int or not 0 <= usec < 1000000:
        raise ValueError('Invalid vdl2.t sec/usec')
    try:
        value = sec + usec / 1000000
    except OverflowError:
        raise ValueError('Invalid vdl2.t timestamp')
    if reception_time(value) is None:
        raise ValueError('Invalid vdl2.t timestamp')
    return value

def string(node, key, default=''):
    value = node.get(key, default)
    if not isinstance(value, str):
        raise ValueError('Expected string field: ' + key)
    return value

def protocols(node):
    """Walk actual nested protocol objects, including COTP's pdu_list arrays."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, dict):
                yield key, value
                yield from protocols(value)
            elif isinstance(value, list):
                for member in value:
                    if isinstance(member, dict):
                        yield key, member
                    yield from protocols(member)

def native_text(node):
    """Expose the decoder's explicit CPDLC labels and values, without guessing."""
    lines = []
    for unused, member in [('root', node), *protocols(node)]:
        label = member.get('choice_label')
        if isinstance(label, str) and label:
            lines.append(label)
        for key, value in member.items():
            if key in ('free_text', 'freetext') and isinstance(value, str):
                lines.append(value)
            if isinstance(value, dict) and isinstance(value.get('unit'), str) and type(value.get('val')) in (int, float):
                lines.append('%s: %s %s' % (key.replace('_', ' '), value['val'], value['unit']))
    return list(dict.fromkeys(lines))

def named_identifier(identifier, lookup):
    name = lookup(identifier)
    return '%s (%s)' % (identifier, name) if name else identifier

def link_context(fields):
    parts = []
    if fields.get('frequency_hz'):
        parts.append('%.3f MHz' % (fields['frequency_hz'] / 1000000))
    parts.append(fields['direction'])
    for key in ('src', 'dst'):
        endpoint = fields[key]
        if isinstance(endpoint.get('addr'), str) and endpoint['addr']:
            address = endpoint['addr']
            if endpoint.get('type') == 'Ground station':
                address = named_identifier(address, station_name)
            parts.append('%s %s' % (key, address))
    return '; '.join(parts)

def xid_lines(vdl2, node, fields, observation=None):
    """Describe transmitted XID values as observations, never completed moves."""
    lines = ['Observed: ' + link_context(fields)]
    previous = (observation or {}).get('previous_link')
    ground = next((fields[key].get('addr') for key in ('src', 'dst')
                   if fields[key].get('type') == 'Ground station'), '')
    if previous and (previous['frequency_hz'] != fields.get('frequency_hz') or previous['ground'] != ground):
        elapsed = fields['timestamp'] - previous['timestamp']
        lines.append('Previously observed: %.3f MHz; ground %s; %.0fs earlier' % (
            previous['frequency_hz'] / 1000000, named_identifier(previous['ground'], station_name), elapsed))
    params = {}
    duplicates = set()
    if node.get('err') is not True:
        for member in node.get('vdl_params', []) if isinstance(node.get('vdl_params'), list) else []:
            if isinstance(member, dict) and isinstance(member.get('name'), str):
                key, value = member['name'], member.get('value')
                if key in params and value != params[key]:
                    duplicates.add(key)
                params[key] = value
    for key in duplicates:
        params.pop(key, None)
    sequencing = params.get('xid_sequencing')
    if isinstance(sequencing, dict):
        seq, retry = sequencing.get('seq'), sequencing.get('retry')
        if type(seq) is int and 0 <= seq <= 7 and type(retry) is int and 0 <= retry <= 15:
            lines.append('XID sequence %d; retry %d%s' % (seq, retry, ' (repeat request)' if retry else ''))
    for key, label in (('dst_airport', 'Destination'), ('nearest_airport_id', 'Nearest airport'), ('airport_coverage', 'Advertised airport coverage')):
        value = params.get(key)
        if isinstance(value, str) and value:
            lines.append('%s: %s' % (label, named_identifier(value, airport_name)))
    location = params.get('ac_location')
    if isinstance(location, dict) and isinstance(location.get('loc'), dict):
        latitude, longitude = location['loc'].get('lat'), location['loc'].get('lon')
        if all(type(value) in (int, float) and math.isfinite(value) for value in (latitude, longitude)) and abs(latitude) <= 90 and abs(longitude) <= 180:
            latitude, longitude = round(latitude, 1), round(longitude, 1)
            latitude = 0.0 if latitude == 0 else latitude
            longitude = 0.0 if longitude == 0 else longitude
            lines.append('Approx position: %.1f %s, %.1f %s' % (
                abs(latitude), 'N' if latitude >= 0 else 'S', abs(longitude), 'E' if longitude >= 0 else 'W'))
            altitude = location.get('alt')
            if type(altitude) is int and 0 <= altitude <= 255000 and altitude % 1000 == 0:
                if altitude == 0:
                    lines.append('Reported altitude: below 1,000 ft')
                elif altitude == 255000:
                    lines.append('Reported altitude: >=255,000 ft')
                else:
                    lines.append('Reported altitude: ~%s ft' % format(altitude, ','))
    for key, label in (('autotune_freq', 'Advertised autotune frequency'),):
        value = params.get(key)
        frequency = value.get('freq_mhz') if isinstance(value, dict) else None
        if type(frequency) in (int, float) and math.isfinite(frequency) and frequency > 0:
            lines.append('%s: %.3f MHz' % (label, frequency))
    supported = params.get('freq_support_list')
    if isinstance(supported, list):
        for value in supported:
            if not isinstance(value, dict):
                continue
            frequency = value.get('gs_freq', {}).get('freq_mhz') if isinstance(value.get('gs_freq'), dict) else None
            address = value.get('gs_addr')
            if type(frequency) in (int, float) and math.isfinite(frequency) and frequency > 0 and isinstance(address, str):
                lines.append('Advertised ground option: %s; %.3f MHz' % (named_identifier(address, station_name), frequency))
    signal, noise = vdl2.get('sig_level'), vdl2.get('noise_level')
    if all(type(value) in (int, float) and math.isfinite(value) for value in (signal, noise)):
        lines.append('Signal-to-noise: %.1f dB' % (signal - noise))
    return lines


def decode_vdl2(record, catalog=None, all_frames=False, instant=None, defer_xid=False):
    if not isinstance(record, dict) or not isinstance(record.get('vdl2'), dict):
        raise ValueError('Expected native dumpvdl2 vdl2 object')
    vdl2 = record['vdl2']
    avlc = vdl2.get('avlc')
    if not isinstance(avlc, dict):
        raise ValueError('Expected vdl2.avlc object')
    instant = timestamp(vdl2) if instant is None else instant
    endpoints = []
    for key in ('src', 'dst'):
        endpoint = avlc.get(key, {})
        if not isinstance(endpoint, dict):
            raise ValueError('Expected vdl2.avlc.%s object' % key)
        endpoints.append(endpoint)
    aircraft = next((endpoint for endpoint in endpoints if endpoint.get('type') == 'Aircraft'), {})
    registration = string(aircraft, 'regnr').strip()
    address = string(aircraft, 'addr')
    direction = ('downlink' if endpoints[0].get('type') == 'Aircraft' else
                 'uplink' if endpoints[1].get('type') == 'Aircraft' else 'ground/broadcast')
    fields = {'direction': direction, 'src': endpoints[0], 'dst': endpoints[1], 'timestamp': instant}
    if 'freq' in vdl2:
        frequency = vdl2['freq']
        if type(frequency) is not int or frequency <= 0:
            raise ValueError('Expected positive integer vdl2.freq in Hz')
        fields['frequency_hz'] = frequency
    acars = avlc.get('acars')
    if acars is not None and not isinstance(acars, dict):
        raise ValueError('Expected vdl2.avlc.acars object')
    if acars is not None and acars.get('err') is not True:
        for key in ('err', 'crc_ok', 'more'):
            if key in acars and type(acars[key]) is not bool:
                raise ValueError('Expected boolean ACARS field: ' + key)
        body = string(acars, 'msg_text')
        label = string(acars, 'label')
        sublabel, mfi = string(acars, 'sublabel'), string(acars, 'mfi')
        number = string(acars, 'msg_num').strip(' \x00')
        sequence = string(acars, 'msg_num_seq').strip(' \x00')
        numbered = bool(number)
        if not body and not all_frames and not numbered and not sublabel and not mfi and not acars.get('more') and not list(protocols(acars)):
            return None
        # libacars removes these bytes before populating msg_text. Restore only
        # the derived view consumed by the existing conservative interpreters.
        prefix = ('#%sB' % sublabel if direction == 'downlink' else '- #%s' % sublabel) if sublabel else ''
        if prefix and mfi:
            prefix += '/%s ' % mfi
        view = {'timestamp': instant, 'station_id': string(vdl2, 'station'),
                'mode': string(acars, 'mode'), 'label': label,
                'tail': string(acars, 'reg').lstrip('. ').rstrip(),
                'flight': string(acars, 'flight').strip(),
                'msgno': number + sequence if numbered else '',
                'block_id': string(acars, 'blk_id'), 'text': prefix + body,
                'end': acars.get('more', False)}
        allow_payload = acars.get('crc_ok') is not False
        decoded = decode_frame(view, catalog, allow_payload=allow_payload)
        decoded['payload_interpretation_allowed'] = allow_payload
        decoded['kind'] = 'acars'
        decoded['native_reassembly'] = string(acars, 'reassembly')
        # A completed native payload may contain several radio blocks. Its
        # original sequence is retained, but local assembly must not repeat it.
        if decoded['native_reassembly'] == 'complete':
            decoded.setdefault('display_lines', []).append('Native ACARS reassembly: complete')
        if acars.get('crc_ok') is False:
            decoded.setdefault('display_lines', []).append('Native ACARS CRC check failed; payload interpretation withheld.')
            decoded['notes'].append('Native ACARS CRC check failed; payload may be damaged.')
        decoded['fields']['vdl2'] = dict(fields, reassembly=decoded['native_reassembly'])
        cpdlc = dict(protocols(acars)).get('cpdlc')
        if cpdlc is not None and allow_payload:
            explicit = native_text(cpdlc)
            if explicit:
                decoded['summary'] = 'CPDLC: ' + explicit[0]
                decoded['display_lines'] = explicit[1:] + decoded.get('display_lines', [])
                decoded['meaning'] = 'CPDLC'
    else:
        nodes = dict(protocols(avlc))
        kind, node = next(((name, nodes[name]) for name in
                          ('cpdlc', 'context_mgmt', 'adsc_v2', 'adsc', 'xid', 'idrp', 'esis', 'x25')
                          if name in nodes), ('avlc', avlc))
        if acars is not None:
            kind, node = 'acars_error', acars
        if not all_frames and (kind == 'avlc' or
                (kind == 'x25' and node.get('pkt_type_name') == 'Receive Ready') or
                (kind == 'idrp' and node.get('pdu_type') == 4)):
            return None
        names = {'cpdlc': 'CPDLC', 'context_mgmt': 'Context management', 'adsc_v2': 'ADS-C v2',
                 'adsc': 'ADS-C', 'xid': 'XID', 'idrp': 'IDRP', 'esis': 'ES-IS', 'x25': 'X.25', 'avlc': 'AVLC', 'acars_error': 'ACARS decode error'}
        name = names[kind]
        summary = name
        if kind == 'xid':
            summary += ': ' + string(node, 'type_descr', string(node, 'type', 'link management'))
        elif kind == 'x25':
            summary += ': ' + string(node, 'pkt_type_name', 'undecoded payload' if node.get('err') is True else 'packet')
        elif kind == 'avlc':
            summary += ': ' + string(avlc, 'cmd', string(avlc, 'frame_type'))
        else:
            description = node.get('pdu_type_name')
            if isinstance(description, str):
                summary += ': ' + description
        lines = native_text(node)
        unknown = nodes.get('unknown_proto', {}).get('data')
        if isinstance(unknown, list) and unknown and all(type(value) is int and
                (32 <= value < 127 or value in (9, 10, 13)) for value in unknown):
            lines.append('Unparsed payload: ' + bytes(unknown).decode('ascii').rstrip('\r\n'))
        for unused, member in [('root', node), *protocols(node)]:
            key, value = member.get('name'), member.get('value')
            if key in ('dst_airport', 'nearest_airport_id', 'airport_coverage') and isinstance(value, str):
                lines.append('%s: %s' % (key.replace('_', ' '), value))
            location = member.get('loc')
            if isinstance(location, dict) and all(type(location.get(key)) in (int, float)
                    and math.isfinite(location[key]) for key in ('lat', 'lon')):
                lines.append('Position: %.4f %.4f' % (location['lat'], location['lon']))
        lines = (([] if defer_xid else xid_lines(vdl2, node, fields)) if kind == 'xid' else
                 [link_context(fields), *dict.fromkeys(lines)])
        metadata = (catalog or {}).get(catalog_registration(catalog or {}, registration), {})
        decoded = {'raw': {'mode': 'VDL2', 'tail': registration or address, 'label': name,
                           'timestamp': instant}, 'metadata': metadata,
                   'reception': reception_time(instant), 'meaning': 'VDL2 ' + name,
                   'profile': None, 'fields': dict(fields, protocol=kind),
                   'summary': summary, 'display_lines': lines, 'notes': [], 'kind': kind}
        if kind == 'xid':
            decoded['xid_node'] = node
            decoded['notes'].append('XID is an observed management frame; it does not establish that a handoff completed. Position/altitude resolution is 0.1 degree/1,000 ft; SNR is native signal minus noise.')
    decoded['original_raw'] = record
    decoded['notes'].append('VDL2 %s; native JSON retained without conversion.' % direction)
    return decoded


class Vdl2Table(TextTable):
    def __init__(self, *args, all_frames=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.all_frames = all_frames

    def header(self, source):
        note = ('All native frames displayed (--all-frames); duplicates retained.' if self.all_frames else
                'Bare unnumbered ACARS ACKs and link-only frames hidden. Show all: -Pvdl2AllFrames=true (Gradle) or --all-frames (replay). Duplicates retained.')
        super().header(source, title='VDL2', frame_note=note)


class RawLog:
    """Append exact native output lines; UTC timestamps choose the daily file."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path, self.stream = None, None
        self.paths = {}

    def write(self, line):
        try:
            record = parse_line(line)
            instant = datetime.fromtimestamp(timestamp(record['vdl2']), timezone.utc)
        except (ValueError, UnicodeError, TypeError, KeyError, AttributeError):
            instant = datetime.now(timezone.utc)
        day = instant.strftime('%Y%m%d')
        path = self.paths.get(day)
        if path is None:
            # A previous abrupt EOF may leave a final JSON line without LF.
            # Preserve those bytes and use another daily file rather than join
            # the next session onto that record or add invented delimiters.
            number = 1
            while True:
                suffix = '' if number == 1 else '-%d' % number
                path = self.directory / ('vdl2-%s%s.jsonl' % (day, suffix))
                if not path.exists() or path.stat().st_size == 0:
                    break
                with path.open('rb') as previous:
                    previous.seek(-1, 2)
                    if previous.read(1) == b'\n':
                        break
                number += 1
            self.paths[day] = path
        if path != self.path or self.stream is None:
            self.close()
            self.path = path
            self.stream = path.open('ab')
        self.stream.write(line)
        self.stream.flush()

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None
