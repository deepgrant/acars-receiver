"""Native VDL2 views and simulated receiver lifecycle; never open the SDR."""
import copy
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import RED, TextTable
from vdl2_messages import RawLog, decode_vdl2, timestamp, xid_lines
from vdl2_session import AircraftSession, catalog_addresses

DISPLAY = ROOT / 'Scripts/show-vdl2.py'


def native_frame(acars=True, timestamp=1791828300):
    """Authored values in dumpvdl2 2.7.0/libacars 2.2.3 formatter shapes."""
    frame = {'vdl2': {'app': {'name': 'dumpvdl2', 'ver': '2.7.0'}, 'station': 'TEST',
        't': {'sec': timestamp, 'usec': 123456}, 'freq': 136975000,
        'sig_level': -12.5, 'noise_level': -40.2, 'avlc': {
            'src': {'addr': 'A12345', 'type': 'Aircraft', 'status': 'Airborne'},
            'dst': {'addr': '123456', 'type': 'Ground station'},
            'frame_type': 'I', 'cr': 'Command', 'sseq': 1, 'rseq': 0, 'poll': False}}}
    if acars:
        frame['vdl2']['avlc']['acars'] = {'err': False, 'crc_ok': True,
            'more': False, 'reassembly': 'unknown', 'reg': '.N584QS', 'mode': '2',
            'label': 'H1', 'blk_id': '7', 'ack': '!', 'flight': 'XX0001',
            'msg_num': 'D01', 'msg_num_seq': 'A', 'sublabel': 'DF', 'msg_text': 'opaque payload'}
    return frame


class NativeViewTests(unittest.TestCase):
    def render(self, decoded, details=False, color='never'):
        stream = io.StringIO()
        TextTable(stream, width=200, details=details, color=color).write(decoded)
        return stream.getvalue()

    def test_native_acars_fields_prefix_time_catalog_and_raw_are_distinct(self):
        native = native_frame()
        before = copy.deepcopy(native)
        decoded = decode_vdl2(native, {'N584QS': {'type': 'C56X', 'source': 'authored test fixture', 'as_of': '2026-12-14'}})
        self.assertEqual(decoded['raw']['tail'], 'N584QS')
        self.assertEqual(decoded['raw']['msgno'], 'D01A')
        self.assertEqual(decoded['raw']['block_id'], '7')
        self.assertEqual(decoded['raw']['mode'], '2')
        self.assertEqual(decoded['raw']['text'], '#DFBopaque payload')
        self.assertEqual(decoded['raw']['end'], False)
        self.assertEqual(decoded['reception'].strftime('%H:%M:%S %Z'), '14:05:00 EDT')
        self.assertEqual(decoded['fields']['vdl2']['frequency_hz'], 136975000)
        self.assertTrue(decoded['metadata'])
        self.assertIs(decoded['original_raw'], native)
        self.assertEqual(native, before)
        details = self.render(decoded, details=True)
        self.assertIn('"vdl2":{', details)
        self.assertNotIn('"timestamp":', details.split('  Raw: ', 1)[1])
        self.assertIn('D01A', details)

    def test_sublabel_mfi_uplink_and_native_reassembly(self):
        native = native_frame()
        native['vdl2']['avlc']['acars'].update(mfi='AA', reassembly='complete', more=False)
        down = decode_vdl2(native)
        self.assertEqual(down['raw']['text'], '#DFB/AA opaque payload')
        self.assertIn('Native ACARS reassembly: complete', self.render(down))
        avlc = native['vdl2']['avlc']
        avlc['src'], avlc['dst'] = avlc['dst'], avlc['src']
        for key in ('msg_num', 'msg_num_seq', 'flight'):
            avlc['acars'].pop(key)
        up = decode_vdl2(native)
        self.assertEqual(up['raw']['text'], '- #DF/AA opaque payload')
        self.assertEqual(up['fields']['vdl2']['direction'], 'uplink')
        self.assertEqual(up['raw']['msgno'], '')

    def test_native_warning_uses_same_alert_color_without_rewriting_input(self):
        native = native_frame()
        acars = native['vdl2']['avlc']['acars']
        acars.update(sublabel='CF', msg_text='.1/WRN/WN2611021330  343620006NAV LS TUNING DISAGREE')
        decoded = decode_vdl2(native)
        self.assertEqual(decoded['profile'], 'cf-warning-v1')
        self.assertIn(RED, self.render(decoded, color='always'))
        self.assertNotIn(RED, self.render(decoded))
        self.assertNotIn('#CFB', native['vdl2']['avlc']['acars']['msg_text'])

    def test_nested_fans_cpdlc_explicit_labels_units_and_free_text(self):
        native = native_frame()
        native['vdl2']['avlc']['acars'].update(label='BA', msg_text='ENCODED_PAYLOAD', sublabel='')
        native['vdl2']['avlc']['acars']['arinc622'] = {'msg_type': 'fans1a_cpdlc_msg', 'crc_ok': True,
            'cpdlc': {'err': False, 'atc_uplink_msg': {'atc_uplink_msg_element_id': {
                'choice_label': 'CLIMB TO AND MAINTAIN [altitude]', 'choice': 'uM20Altitude',
                'data': {'altitude': {'val': 35000, 'unit': 'ft'}, 'free_text': 'TEST MESSAGE'}}}}}
        output = self.render(decode_vdl2(native))
        self.assertIn('CPDLC: CLIMB TO AND MAINTAIN [altitude]', output)
        self.assertIn('altitude: 35000 ft', output)
        self.assertIn('TEST MESSAGE', output)
        self.assertNotIn('ENCODED_PAYLOAD', output)

    def test_xid_and_nested_atn_are_native_protocol_rows_with_useful_fields(self):
        xid = native_frame(False)
        xid['vdl2']['avlc'].update(frame_type='U', cmd='XID', xid={
            'err': False, 'type': 'XID_CMD_LE', 'type_descr': 'Link Establishment',
            'vdl_params': [{'name': 'dst_airport', 'value': 'KJFK'}, {'name': 'ac_location', 'value': {'loc': {'lat': 42.3, 'lon': -71.1}, 'alt': 120}}]})
        decoded = decode_vdl2(xid)
        output = self.render(decoded)
        self.assertEqual(decoded['kind'], 'xid')
        self.assertIn('XID: Link Establishment', output)
        self.assertIn('136.975 MHz; downlink; src A12345; dst 123456', output)
        self.assertIn('Destination: KJFK', output)
        self.assertIn('Approx position: 42.3 N, 71.1 W', output)
        self.assertNotIn('120 ft', output)
        self.assertNotIn('{', output)
        self.assertNotIn('acars', decoded['raw'])
        nested = native_frame(False)
        nested['vdl2']['avlc']['x25'] = {'pkt_type': 0, 'pkt_type_name': 'Data', 'clnp': {
            'cotp': {'pdu_list': [{'tpdu_code_descr': 'Data', 'cpdlc': {'err': False,
                'atc_downlink_message': {'choice_label': 'WILCO', 'choice': 'dM0NULL', 'data': {}}}}]}}}
        output = self.render(decode_vdl2(nested))
        self.assertIn('CPDLC', output)
        self.assertIn('WILCO', output)
        self.assertNotIn('"', output)

    def test_link_only_frames_hidden_unless_requested_and_parse_errors_are_rows(self):
        for frame in (native_frame(False), native_frame()):
            if 'acars' in frame['vdl2']['avlc']:
                frame['vdl2']['avlc']['acars']['msg_text'] = ''
                frame['vdl2']['avlc']['acars'].pop('sublabel')
                frame['vdl2']['avlc']['acars'].update(msg_num='', msg_num_seq='\x00', flight='')
            self.assertIsNone(decode_vdl2(frame))
            self.assertIsNotNone(decode_vdl2(frame, all_frames=True))
        bad = native_frame(False)
        bad['vdl2']['avlc']['acars'] = {'err': True}
        decoded = decode_vdl2(bad)
        self.assertEqual(decoded['kind'], 'acars_error')
        self.assertIn('ACARS decode error', self.render(decoded))

    def test_numbered_empty_acars_transactions_remain_visible(self):
        for label in ('Q0', '_d'):
            native = native_frame()
            acars = native['vdl2']['avlc']['acars']
            acars.update(label=label, reg='.N610DN', msg_text='', msg_num='S28', msg_num_seq='A')
            acars.pop('sublabel')
            decoded = decode_vdl2(native)
            self.assertEqual(decoded['kind'], 'acars')
            output = self.render(decoded)
            self.assertIn('S28A', output)
            self.assertIn('N610DN', output)
            self.assertIn(label, output)

    def test_malformed_structures_are_safe_input_errors(self):
        for field, value in (('t', []), ('t', {'sec': True}), ('t', {'sec': 1, 'usec': -1}),
                             ('t', {'sec': 10 ** 400}), ('avlc', []), ('freq', '136.975')):
            native = native_frame()
            native['vdl2'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                decode_vdl2(native)
        for field, value in (('src', 'A12345'), ('acars', [])):
            native = native_frame()
            native['vdl2']['avlc'][field] = value
            with self.assertRaises(ValueError):
                decode_vdl2(native)


def xid_frame(when=1791828301, address='A12345', frequency=136800000, retry=0):
    frame = native_frame(False, timestamp=when)
    frame['vdl2']['freq'] = frequency
    frame['vdl2']['avlc']['src']['addr'] = address
    frame['vdl2']['avlc']['dst']['addr'] = '213E65'
    frame['vdl2']['avlc'].update(frame_type='U', cmd='XID', xid={
        'err': False, 'type': 'XID_CMD_HO', 'type_descr': 'Handoff Initiation',
        'vdl_params': [{'name': 'xid_sequencing', 'value': {'seq': 2, 'retry': retry}},
                       {'name': 'dst_airport', 'value': 'KTPA'},
                       {'name': 'ac_location', 'value': {'loc': {'lat': 42.100002, 'lon': -71.5}, 'alt': 22000}}]})
    return frame


def catalog_entry(address, tail='N584QS'):
    return {tail: {'source': 'authored database fixture', 'as_of': '2026-12-14', 'type': 'TEST',
                   'attribution': {'airframe': {'registration': tail, 'icao24': address}}}}


def associated(frame, session, catalog):
    decoded = decode_vdl2(frame, catalog, all_frames=True)
    observation = session.observe(frame, timestamp(frame['vdl2']), catalog)
    decoded = session.enrich(decoded, observation, catalog)
    if decoded['kind'] == 'xid':
        decoded['display_lines'] = xid_lines(frame['vdl2'], decoded['xid_node'], decoded['fields'], observation)
    return decoded


class AircraftAssociationTests(unittest.TestCase):
    def test_database_identity_precedes_radio_and_compatible_flight_stays_recent(self):
        catalog = catalog_entry('A12345')
        session = AircraftSession()
        first = associated(xid_frame(), session, catalog)
        self.assertEqual(first['raw']['tail'], 'N584QS')
        self.assertEqual(first['raw'].get('flight', ''), '')
        acars = native_frame(timestamp=1791828302)
        associated(acars, session, catalog)
        xid = xid_frame(1791828303)
        original = copy.deepcopy(xid)
        result = associated(xid, session, catalog)
        self.assertEqual((result['raw']['tail'], result['raw']['flight']), ('N584QS', 'XX0001'))
        self.assertEqual(result['metadata']['type'], 'TEST')
        self.assertEqual(result['fields']['association']['tail_source'], 'offline aircraft catalog')
        self.assertEqual(xid, original)
        self.assertIs(result['original_raw'], xid)

    def test_conflicting_radio_keeps_own_row_but_not_its_flight_or_identity_on_later_xid(self):
        catalog = catalog_entry('A12345')
        session = AircraftSession()
        associated(native_frame(), session, catalog)
        conflict = native_frame(timestamp=1791828302)
        conflict['vdl2']['avlc']['acars'].update(reg='.N99999', flight='ZZ9999')
        own = associated(conflict, session, catalog)
        self.assertEqual((own['raw']['tail'], own['raw']['flight']), ('N99999', 'ZZ9999'))
        later = associated(xid_frame(1791828303), session, catalog)
        self.assertEqual(later['raw']['tail'], 'N584QS')
        self.assertEqual(later['raw'].get('flight', ''), '')
        self.assertTrue(any('conflict' in note for note in later['notes']))
        confirm = native_frame(timestamp=1791828304)
        confirm['vdl2']['avlc']['acars']['flight'] = 'XX0002'
        associated(confirm, session, catalog)
        self.assertEqual(associated(xid_frame(1791828305), session, catalog)['raw']['flight'], 'XX0002')

    def test_missing_database_address_uses_radio_fallback_and_missing_acars_fields(self):
        session, catalog = AircraftSession(), {}
        associated(native_frame(), session, catalog)
        xid = associated(xid_frame(), session, catalog)
        self.assertEqual((xid['raw']['tail'], xid['raw']['flight']), ('N584QS', 'XX0001'))
        self.assertEqual(xid['fields']['association']['tail_source'], 'recent valid ACARS fallback')
        missing = native_frame(timestamp=1791828302)
        missing['vdl2']['avlc']['acars'].update(reg='.......', flight='')
        original = copy.deepcopy(missing)
        view = associated(missing, session, catalog)
        self.assertEqual((view['raw']['tail'], view['raw']['flight']), ('N584QS', 'XX0001'))
        self.assertEqual(missing, original)

    def test_bad_crc_or_unparseable_acars_neither_learns_nor_gets_missing_identity_overlay(self):
        for acars_change in ({'crc_ok': False}, {'err': True}):
            session, catalog = AircraftSession(), {}
            invalid = native_frame()
            invalid['vdl2']['avlc']['acars'].update(acars_change)
            associated(invalid, session, catalog)
            self.assertEqual(associated(xid_frame(), session, catalog)['raw']['tail'], 'A12345')
        session = AircraftSession()
        associated(native_frame(), session, {})
        invalid = native_frame(timestamp=1791828301)
        invalid['vdl2']['avlc']['acars'].update(crc_ok=False, reg='', flight='')
        view = associated(invalid, session, {})
        self.assertEqual((view['raw']['tail'], view['raw']['flight']), ('', ''))

    def test_ambiguous_catalog_claims_are_order_independent_and_not_radio_fallback(self):
        for reverse in (False, True):
            entries = list({**catalog_entry('A12345', 'C-GABC'), **catalog_entry('B12345', 'CGABC')}.items())
            catalog = dict(reversed(entries) if reverse else entries)
            unique, ambiguous, unused, aliases = catalog_addresses(catalog)
            self.assertEqual(unique, {})
            self.assertEqual(ambiguous, {'A12345', 'B12345'})
        catalog = {**catalog_entry('A12345'), **catalog_entry('A12345', 'N99999')}
        session = AircraftSession()
        associated(native_frame(), session, catalog)
        view = associated(xid_frame(), session, catalog)
        self.assertEqual(view['raw']['tail'], 'A12345')
        self.assertNotIn('flight', view['raw'])
        self.assertTrue(any('Ambiguous' in note for note in view['notes']))

    def test_manual_address_claims_and_conflicting_attribution_are_conservative(self):
        manual = {'N584QS': {'source': 'manual fixture', 'as_of': '2026-12-14', 'icao24': 'A12345'}}
        view = associated(xid_frame(), AircraftSession(), manual)
        self.assertEqual(view['raw']['tail'], 'N584QS')
        manual['N584QS']['attribution'] = {'airframe': {'icao24': 'B12345', 'registration': 'N584QS'}}
        self.assertEqual(catalog_addresses(manual)[0], {})
        self.assertEqual(catalog_addresses(manual)[1], {'A12345', 'B12345'})

    def test_flight_identity_and_link_expiries_do_not_refresh_from_chatter(self):
        session, catalog = AircraftSession(identity_age=60, flight_age=10, link_age=5), {}
        associated(native_frame(), session, catalog)
        aged = associated(xid_frame(1791828311), session, catalog)
        self.assertEqual(aged['raw']['tail'], 'N584QS')
        self.assertEqual(aged['raw'].get('flight', ''), '')
        self.assertFalse(any('Previously observed' in line for line in aged['display_lines']))
        old = associated(xid_frame(1791828361), session, catalog)
        self.assertEqual(old['raw']['tail'], 'A12345')
        self.assertEqual(old['raw'].get('flight', ''), '')

    def test_changed_flight_replaces_previous_while_changed_radio_identity_is_quarantined(self):
        session, catalog = AircraftSession(), {}
        associated(native_frame(), session, catalog)
        new = native_frame(timestamp=1791828301)
        new['vdl2']['avlc']['acars']['flight'] = 'XX0002'
        associated(new, session, catalog)
        self.assertEqual(associated(xid_frame(1791828302), session, catalog)['raw']['flight'], 'XX0002')
        new['vdl2']['t']['sec'] += 2
        new['vdl2']['avlc']['acars']['reg'] = '.N99999'
        associated(new, session, catalog)
        quarantined = associated(xid_frame(1791828304), session, catalog)
        self.assertEqual(quarantined['raw']['tail'], 'A12345')
        self.assertEqual(quarantined['raw'].get('flight', ''), '')

    def test_per_aircraft_chronology_has_no_future_identity_or_unrelated_jitter_reset(self):
        session, catalog = AircraftSession(), {}
        associated(native_frame(), session, catalog)
        other = xid_frame(1791828299, address='B12345')
        associated(other, session, catalog)
        self.assertEqual(associated(xid_frame(), session, catalog)['raw']['flight'], 'XX0001')
        late = associated(xid_frame(1791828298), session, catalog)
        self.assertEqual(late['raw']['tail'], 'A12345')
        self.assertFalse(any('Previously observed' in line for line in late['display_lines']))
        catalog = catalog_entry('A12345')
        late = associated(xid_frame(1791828298), session, catalog)
        self.assertEqual(late['raw']['tail'], 'N584QS')
        self.assertEqual(late['raw'].get('flight', ''), '')

    def test_uplink_and_downlink_share_aircraft_but_ground_and_ambiguous_endpoints_do_not(self):
        session, catalog = AircraftSession(), {}
        up = native_frame()
        avlc = up['vdl2']['avlc']
        avlc['src'], avlc['dst'] = avlc['dst'], avlc['src']
        associated(up, session, catalog)
        self.assertEqual(associated(xid_frame(), session, catalog)['raw']['flight'], 'XX0001')
        ground = xid_frame(1791828302, address='123456')
        self.assertEqual(associated(ground, session, catalog)['raw']['tail'], '123456')
        ambiguous = native_frame(timestamp=1791828303)
        ambiguous['vdl2']['avlc']['dst']['type'] = 'Aircraft'
        fresh = AircraftSession()
        associated(ambiguous, fresh, catalog)
        self.assertEqual(associated(xid_frame(1791828304), fresh, catalog)['raw']['tail'], 'A12345')

    def test_invalid_placeholder_registration_address_and_state_capacity(self):
        for value in ('UNKNOWN', 'N--ABC', 'NABC-', 'NABC\x1b[31m', '123456', 'A12345'):
            session, catalog = AircraftSession(), {}
            frame = native_frame()
            frame['vdl2']['avlc']['acars']['reg'] = value
            associated(frame, session, catalog)
            self.assertEqual(associated(xid_frame(), session, catalog)['raw']['tail'], 'A12345', value)
        session, catalog = AircraftSession(max_aircraft=2), {}
        for index, address in enumerate(('A12345', 'B12345', 'C12345')):
            frame = native_frame(timestamp=1791828300 + index)
            frame['vdl2']['avlc']['src']['addr'] = address
            frame['vdl2']['avlc']['acars']['reg'] = 'N1234%d' % index
            associated(frame, session, catalog)
        self.assertEqual(len(session.states), 2)
        self.assertEqual(associated(xid_frame(1791828304), session, catalog)['raw']['tail'], 'A12345')
        fake_catalog = catalog_entry('000000', 'A12345')
        view = associated(xid_frame(), AircraftSession(), fake_catalog)
        self.assertEqual(view['metadata'], {})

    def test_xid_names_observations_units_retry_and_negative_zero(self):
        session, catalog = AircraftSession(), {}
        associated(native_frame(), session, catalog)
        first = associated(xid_frame(), session, catalog)
        text = '\n'.join(first['display_lines'])
        for expected in ('Previously observed: 136.975 MHz', '213E65 (Boston Logan International)',
                         'Destination: KTPA (Tampa International)', 'Approx position: 42.1 N, 71.5 W',
                         'Reported altitude: ~22,000 ft', 'Signal-to-noise: 27.7 dB'):
            self.assertIn(expected, text)
        repeated = associated(xid_frame(1791828302, retry=1), session, catalog)
        self.assertIn('retry 1 (repeat request)', '\n'.join(repeated['display_lines']))
        self.assertFalse(any('Previously observed' in line for line in repeated['display_lines']))
        for altitude, expected in ((0, 'below 1,000 ft'), (255000, '>=255,000 ft'), (-1000, None), (120, None)):
            frame = xid_frame(1791828303)
            location = frame['vdl2']['avlc']['xid']['vdl_params'][2]['value']
            location.update(loc={'lat': -0.0, 'lon': -0.000001}, alt=altitude)
            decoded = decode_vdl2(frame)
            text = '\n'.join(decoded['display_lines'])
            self.assertIn('Approx position: 0.0 N, 0.0 E', text)
            self.assertNotIn('-0.0', text)
            if expected:
                self.assertIn(expected, text)
            else:
                self.assertNotIn('Reported altitude:', text)
        response = xid_frame()
        response['vdl2']['avlc']['xid'].update(type='XID_RSP_HO', type_descr='Handoff Response')
        self.assertEqual(decode_vdl2(response)['summary'], 'XID: Handoff Response')


class Vdl2CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='vdl2-console-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'data' / 'vdl2'

    def command(self, *args):
        return [sys.executable, str(DISPLAY), '--color', 'never', '--data-dir', str(self.data), *map(str, args)]

    def run_display(self, *args):
        return subprocess.run(self.command(*args), capture_output=True, text=True, timeout=12)

    def script(self, name, text):
        path = self.root / name
        path.write_text('#!' + sys.executable + '\n' + text)
        path.chmod(0o755)
        return path

    def test_raw_stream_keeps_exact_json_whitespace_crlf_invalid_and_final_bytes(self):
        first = native_frame(timestamp=1791849599)  # October 12, 23:59:59 UTC
        second = native_frame(timestamp=1791849600)
        first['vdl2']['avlc']['acars']['msg_text'] = ''  # hidden, still logged
        first['vdl2']['avlc']['acars'].pop('sublabel')
        first['vdl2']['avlc']['acars'].update(msg_num='', msg_num_seq='\x00', flight='')
        first_bytes = json.dumps(first, indent=None).encode() + b'\r\n'
        second_bytes = json.dumps(second, separators=(',', ':')).encode()  # no final LF
        stream = self.script('stream.py', 'import os\nos.write(1, %r)\n' % (first_bytes + second_bytes))
        result = self.run_display('--command', stream)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.data / 'vdl2-20261012.jsonl').read_bytes(), first_bytes)
        self.assertEqual((self.data / 'vdl2-20261013.jsonl').read_bytes(), second_bytes)
        self.assertIn('2 valid native frames; 1 ACARS displayed; 1 link-only frames hidden', result.stdout)
        self.assertEqual(list(self.data.parent.glob('*.jsonl')), [])

    def test_raw_log_appends_and_offline_display_does_not_create_logs(self):
        line = json.dumps(native_frame()).encode() + b'\n'
        log = RawLog(self.data)
        log.write(line)
        log.close()
        another = RawLog(self.data)
        another.write(line)
        another.close()
        self.assertEqual((self.data / 'vdl2-20261012.jsonl').read_bytes(), line * 2)
        target = self.root / 'never-created'
        result = self.run_display('--data-dir', target, '--input', self.data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(target.exists())
        self.assertIn('2 valid native frames', result.stdout)

    def test_malformed_line_is_logged_and_error_does_not_swallow_valid_frames(self):
        line = json.dumps(native_frame()).encode() + b'\n'
        stream = self.script('bad-stream.py', 'import os\nos.write(1, %r)\n' % (b'not-json\r\n' + line))
        result = self.run_display('--command', stream)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Input error', result.stderr)
        self.assertIn('N584QS', result.stdout)
        self.assertEqual(b''.join(path.read_bytes() for path in sorted(self.data.glob('*.jsonl'))).count(b'not-json\r\n'), 1)

    def test_native_cli_uses_v4_defaults_mhz_suffix_json_stdout_and_no_filter(self):
        args = self.root / 'arguments.json'
        probe = self.script('probe.py', "print('1')\n")
        decoder = self.script('decoder.py', 'import json, sys\nfrom pathlib import Path\n'
            + 'Path(%r).write_text(json.dumps(sys.argv[1:]))\n' % str(args)
            + 'print(%r)\n' % json.dumps(native_frame()))
        result = self.run_display('--decoder', decoder, '--probe', probe, '136.100', '136.975')
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(args.read_text())
        for option, value in (('--gain', '49.6'), ('--correction', '0'), ('--bias', '0'),
                              ('--rtlsdr', '0'), ('--output', 'decoded:json:file:path=-')):
            self.assertEqual(actual[actual.index(option) + 1], value)
        self.assertEqual(actual[-2:], ['136.100M', '136.975M'])
        self.assertIn('--utc', actual)
        self.assertNotIn('--msg-filter', actual)

    def test_native_acars_decode_error_is_visible_without_failing_reception(self):
        frame = native_frame(False)
        frame['vdl2']['avlc']['acars'] = {'err': True}
        stream = self.script('unparseable.py', 'print(%r)\n' % json.dumps(frame))
        result = self.run_display('--command', stream)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ACARS decode error', result.stdout)
        self.assertIn('1 valid native frames; 0 ACARS displayed', result.stdout)
        self.assertNotIn('Input error', result.stderr)
        stored = json.loads((self.data / 'vdl2-20261012.jsonl').read_text())
        self.assertEqual(stored, frame)

    def test_probe_ambiguity_and_invalid_options_do_not_start_fake_decoder(self):
        marker = self.root / 'decoder-started'
        decoder = self.script('decoder.py', 'from pathlib import Path\nPath(%r).touch()\n' % str(marker))
        probe = self.script('probe.py', "print('2')\n")
        ambiguous = self.run_display('--decoder', decoder, '--probe', probe)
        invalid = self.run_display('--gain', 'nan', '--decoder', decoder, '--probe', probe)
        self.assertEqual(ambiguous.returncode, 2)
        self.assertIn('Multiple receivers detected', ambiguous.stderr)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn('--gain must be finite', invalid.stderr)
        self.assertFalse(marker.exists())

    def test_empty_final_dfb_block_completes_shared_report_but_native_assembly_is_not_repeated(self):
        from test_reports import body40
        first, last = native_frame(), native_frame(timestamp=1791828304)
        first['vdl2']['avlc']['acars'].update(reg='.NTEST1', msg_text=body40(), more=True)
        last['vdl2']['avlc']['acars'].update(reg='.NTEST1', msg_text='', msg_num_seq='B')
        path = self.root / 'empty-final.jsonl'
        path.write_text('\n'.join(json.dumps(row) for row in (first, last)) + '\n')
        result = self.run_display('--width', '200', '--details', '--input', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Complete derived report from parts A, B.', result.stdout)
        self.assertIn('2 ACARS displayed; 0 link-only frames hidden', result.stdout)
        last['vdl2']['avlc']['acars'].update(msg_text=body40(), reassembly='complete')
        path.write_text(json.dumps(last) + '\n')
        result = self.run_display('--width', '200', '--details', '--input', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Native ACARS reassembly: complete', result.stdout)
        self.assertNotIn('Complete derived report from parts', result.stdout)

    def test_header_and_all_frames_option_explain_display_filter(self):
        path = self.root / 'link-only.jsonl'
        path.write_text(json.dumps(native_frame(False)) + '\n')
        default = self.run_display('--width', '200', '--input', path)
        all_frames = self.run_display('--width', '200', '--all-frames', '--input', path)
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertEqual(all_frames.returncode, 0, all_frames.stderr)
        self.assertIn('Bare unnumbered ACARS ACKs and link-only frames hidden', default.stdout)
        self.assertIn('-Pvdl2AllFrames=true (Gradle)', default.stdout)
        self.assertIn('All native frames displayed (--all-frames)', all_frames.stdout)
        self.assertIn('1 link-only frames hidden', default.stdout)
        self.assertIn('0 link-only frames hidden', all_frames.stdout)

    def test_abrupt_final_line_gets_separate_daily_file_next_session(self):
        line = json.dumps(native_frame()).encode()
        for ending in (b'', b'\n'):
            log = RawLog(self.data)
            log.write(line + ending)
            log.close()
        self.assertEqual((self.data / 'vdl2-20261012.jsonl').read_bytes(), line)
        self.assertEqual((self.data / 'vdl2-20261012-2.jsonl').read_bytes(), line + b'\n')

    def test_offline_association_has_no_lookahead_or_cross_file_and_matches_simulated_live(self):
        first = xid_frame(1791828299)
        acars, last = native_frame(), xid_frame()
        one, two = self.root / 'one.jsonl', self.root / 'two.jsonl'
        data = ''.join(json.dumps(row) + '\n' for row in (first, acars, last))
        one.write_text(data)
        two.write_text(json.dumps(xid_frame(1791828302)) + '\n')
        result = self.run_display('--width', '220', '--input', one, '--input', two)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [line for line in result.stdout.splitlines() if ' | XID ' in line]
        self.assertEqual(len(rows), 3)
        identities = [(line.split(' | ')[2].strip(), line.split(' | ')[5].strip()) for line in rows]
        self.assertEqual(identities, [('A12345', '-'), ('N584QS', 'XX0001'), ('A12345', '-')])
        stream = self.script('same-input.py', 'import sys\nsys.stdout.write(%r)\n' % data)
        live = self.run_display('--width', '220', '--command', stream)
        self.assertEqual(live.returncode, 0, live.stderr)
        live_rows = [line for line in live.stdout.splitlines() if ' | XID ' in line]
        self.assertEqual(live_rows, rows[:2])
        self.assertEqual((self.data / 'vdl2-20261012.jsonl').read_text(), data)
        self.assertEqual(one.read_text(), data)

    def test_missing_report_keys_are_enriched_only_after_assembly_and_do_not_join(self):
        from test_reports import body40
        body = body40()
        cut = body.index('/C3') + 4
        first, last = native_frame(), native_frame(timestamp=1791828301)
        first['vdl2']['avlc']['acars'].update(reg='.NTEST1', msg_text=body[:cut], more=True)
        last['vdl2']['avlc']['acars'].update(reg='', flight='', msg_text=body[cut:], msg_num_seq='B')
        path = self.root / 'missing-report-keys.jsonl'
        raw = ''.join(json.dumps(row) + '\n' for row in (first, last))
        path.write_text(raw)
        result = self.run_display('--width', '220', '--details', '--input', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('Complete derived report from parts A, B.', result.stdout)
        self.assertIn('Display association for ICAO A12345', result.stdout)
        b_row = next(line for line in result.stdout.splitlines() if ' | D01B' in line)
        self.assertEqual((b_row.split(' | ')[2].strip(), b_row.split(' | ')[5].strip()), ('NTEST1', 'XX0001'))
        self.assertEqual(path.read_text(), raw)

    def test_malformed_native_then_valid_resets_association_and_nested_xid_is_safe(self):
        first, last = native_frame(), xid_frame()
        nested = last['vdl2']['avlc'].pop('xid')
        last['vdl2']['avlc']['x25'] = {'xid': nested}
        for malformed in ({'vdl2': None}, {'vdl2': []}, {'vdl2': {'t': None}}):
            path = self.root / 'invalid-native.jsonl'
            path.write_text(''.join(json.dumps(row) + '\n' for row in (first, malformed, last)))
            result = self.run_display('--width', '220', '--input', path)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('Input error:', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            row = next(line for line in result.stdout.splitlines() if ' | XID ' in line)
            self.assertEqual((row.split(' | ')[2].strip(), row.split(' | ')[5].strip()), ('A12345', '-'))
            self.assertIn('Reported altitude: ~22,000 ft', result.stdout)

    def fake_live(self, mode):
        line = json.dumps(native_frame())
        return self.script('owned-stream.py', '''import os, signal, sys, time
from pathlib import Path
root, mode = Path(sys.argv[1]), sys.argv[2]
line = %r
def stop(signum, frame):
    (root / 'stopped').write_text('graceful')
    if mode != 'closed':
        print(line, flush=True)
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(root / 'ready').write_text(str(os.getpid()))
print(line, flush=True)
if mode == 'failure':
    sys.exit(7)
if mode == 'closed':
    os.close(1)
while True:
    time.sleep(0.05)
    if mode == 'heartbeat':
        print(line, flush=True)
''' % line)

    def wait_ready(self, process):
        deadline = time.monotonic() + 5
        while not (self.root / 'ready').exists() and time.monotonic() < deadline:
            self.assertIsNone(process.poll())
            time.sleep(0.01)
        self.assertTrue((self.root / 'ready').exists())

    def test_sigterm_drains_final_native_frame_to_log(self):
        stream = self.fake_live('wait')
        process = subprocess.Popen(self.command('--command', stream, self.root, 'wait'), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.wait_ready(process)
        process.send_signal(signal.SIGTERM)
        output, errors = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, errors)
        self.assertEqual((self.root / 'stopped').read_text(), 'graceful')
        rows = (self.data / 'vdl2-20261012.jsonl').read_bytes().splitlines()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], rows[1])
        self.assertIn('2 valid native frames', output)

    def test_decoder_failure_is_propagated_and_closed_stdout_is_reaped(self):
        stream = self.fake_live('failure')
        failure = self.run_display('--command', stream, self.root, 'failure')
        self.assertEqual(failure.returncode, 7, failure.stderr)
        self.assertIn('N584QS', failure.stdout)
        closed = self.run_display('--command', stream, self.root, 'closed')
        self.assertNotEqual(closed.returncode, 0)
        self.assertEqual((self.root / 'stopped').read_text(), 'graceful')

    def test_broken_output_pipe_stops_only_owned_producer(self):
        stream = self.fake_live('heartbeat')
        process = subprocess.Popen(self.command('--command', stream, self.root, 'heartbeat'), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.wait_ready(process)
        child = int((self.root / 'ready').read_text())
        process.stdout.close()
        process.wait(timeout=10)
        self.assertEqual(process.returncode, 141, process.stderr.read())
        process.stderr.close()
        self.assertEqual((self.root / 'stopped').read_text(), 'graceful')
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)


if __name__ == '__main__':
    unittest.main()
