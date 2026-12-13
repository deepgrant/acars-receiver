"""Saved-message and simulated streaming tests; never open a receiver."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import (RED, RESET, TextTable, color_enabled, decode_frame, interpret,
                            load_catalog, reception_time)

DISPLAY = ROOT / 'Scripts/show-messages.py'
REFERENCE = ROOT / 'docs/acars_20261012.reference.jsonl'


def synthetic_warning(text='NAV LS TUNING DISAGREE'):
    return {'tail': 'TESTWRN', 'flight': 'ZZ0001', 'label': 'H1', 'msgno': 'C01A',
            'timestamp': datetime(2026, 11, 2, 14, tzinfo=timezone.utc).timestamp(),
            'text': '#CFB.1/WRN/WN2611021330  343620006' + text}


class AircraftAlertTests(unittest.TestCase):
    def render(self, frame, color='never', width=80, details=False):
        stream = io.StringIO()
        TextTable(stream, width, details, color=color).write(decode_frame(frame))
        return stream.getvalue()

    def test_warning_reference_phase_wording_and_distinct_report_time(self):
        frame = synthetic_warning()
        original = json.dumps(frame)
        decoded = decode_frame(frame)
        self.assertEqual(decoded['profile'], 'cf-warning-v1')
        self.assertEqual(decoded['alert_kind'], 'warning')
        self.assertEqual(decoded['fields']['reference'], '3436200')
        self.assertEqual(decoded['fields']['ata_chapter'], '34')
        self.assertEqual(decoded['fields']['flight_phase'], '06')
        self.assertEqual(decoded['fields']['reported_text'], 'NAV LS TUNING DISAGREE')
        self.assertEqual(decoded['fields']['report_time_utc'], '2026-11-02T13:30:00+00:00')
        self.assertEqual(decoded['reception'].strftime('%H:%M %Z'), '09:00 EST')
        output = self.render(frame, width=220)
        self.assertIn('C01A Warning: NAV LS TUNING DISAGREE', output.splitlines()[0])
        self.assertIn('Landing system tuning disagreement', output)
        self.assertIn('Reported 2026-11-02 08:30 EST (2026-11-02 13:30Z)', output)
        self.assertIn('ATA 34 Navigation; reference 3436200; phase 06 (cruise)', output)
        self.assertTrue(any('f-cp090601e1.en.pdf#page=52' in note for note in decoded['notes']))
        self.assertEqual(json.dumps(frame), original)
        self.assertIs(decoded['raw'], frame)

    def test_warning_profile_requires_valid_date_framing_and_reference_width(self):
        frame = synthetic_warning()
        examples = [dict(frame, label='15'), dict(frame, text=frame['text'].replace('#CFB', '#DFB')),
                    dict(frame, text=frame['text'].replace('2611021330', '2611322560')),
                    dict(frame, text=frame['text'].replace('343620006', '34362006')),
                    dict(frame, text=frame['text'].replace('343620006', '3436200006')),
                    dict(frame, text=frame['text'].replace('343620006', '３43620006'))]
        for example in examples:
            with self.subTest(example=example):
                self.assertIsNone(interpret(example).get('alert_kind'))
                self.assertNotIn(RED, self.render(example, color='always'))

    def test_fault_report_keeps_class_and_classification_as_sent(self):
        frame = dict(synthetic_warning(), text='#CFB.1/FLR/FR2611021330  34123406AFS    1,,,,,,,MONITOR CHANNEL 2,HARD')
        decoded = interpret(frame)
        self.assertEqual(decoded['alert_kind'], 'fault')
        self.assertEqual(decoded['fields']['reference'], '341234')
        self.assertEqual(decoded['fields']['flight_phase'], '06')
        self.assertEqual(decoded['fields']['source'], 'AFS')
        self.assertEqual(decoded['fields']['fault_class_code'], '1')
        self.assertEqual(decoded['fields']['fault_classification'], 'HARD')
        self.assertIn('Fault: MONITOR CHANNEL 2', self.render(frame))
        variant = dict(frame, text=frame['text'].replace('AFS    1', 'VSC    X2'))
        self.assertEqual(interpret(variant)['fields']['fault_class_code'], 'X2')
        self.assertIn('class code as sent X2', self.render(variant))

    def test_affirmative_diagnostics_need_a_precise_line_and_report_context(self):
        for text, kind in (('INPUT BUS ERROR', 'error'), ('INTERNAL FAULT', 'fault'), ('CH A&B FAULT', 'fault')):
            frame = dict(synthetic_warning(), text='#CFB  ' + text + '\r\nEquation ID: T-001234\r\nLRU DIAGNOSTIC DATA')
            with self.subTest(text=text):
                decoded = interpret(frame)
                self.assertEqual(decoded['profile'], 'cf-diagnostic-alert-v1')
                self.assertEqual(decoded['alert_kind'], kind)
                self.assertIn(text, decoded['fields']['reported_diagnostics'])
                self.assertIn(RED, self.render(frame, color='always'))
        for body in ('INPUT BUS ERROR', 'NO INPUT BUS ERROR\nEquation ID: T-001234',
                     'INTERNAL FAULT CLEARED\nLRU DIAGNOSTIC DATA',
                     'NO FAULTS DETECTED\nLRU DIAGNOSTIC DATA',
                     'WARNING TEXT IN A PERFORMANCE REPORT', 'LRU OK/INFO\nERROR COUNT 0'):
            frame = dict(synthetic_warning(), text='#CFB' + body)
            with self.subTest(body=body):
                self.assertIsNone(interpret(frame).get('alert_kind'))
                self.assertNotIn(RED, self.render(frame, color='always'))

    def test_clear_reports_generic_cfb_link_events_and_parity_are_not_red(self):
        for text in ('NO FAULTS', 'NO ACTIVE WARNINGS DETECTED', 'NO ERRORS FOUND', 'FAULT CLEARED', 'NONE'):
            frame = synthetic_warning(text)
            self.assertIsNone(interpret(frame)['alert_kind'])
            self.assertNotIn(RED, self.render(frame, color='always'))
        for frame in ({'label': 'SA', 'text': '0LS142259V'},
                      {'label': 'H1', 'text': '#CFBPERFORMANCE 0.0 1.0'},
                      {'label': 'Q0', 'text': '', 'error': 3}):
            self.assertNotIn(RED, self.render(frame, color='always', details=True))
        self.assertIn('3 detected parity errors; decoder accepted', self.render(
            {'label': 'Q0', 'text': '', 'error': 3}, details=True))

    def test_red_is_added_after_sanitizing_and_does_not_change_wrapping(self):
        frame = synthetic_warning('NAV ALERT ' + '\x1b[0m \x1b[32m ' + 'X' * 90)
        for width in (60, 80, 220):
            plain = self.render(frame, width=width)
            colored = self.render(frame, color='always', width=width)
            self.assertEqual(re.sub(r'\x1b\[[0-9;]*m', '', colored), plain)
            self.assertIn(r'\x1b[32m', colored)
            self.assertEqual(set(re.findall(r'\x1b\[[0-9;]*m', colored)), {RED, RESET})
            for line in colored.splitlines():
                self.assertTrue(line.startswith(RED))
                self.assertTrue(line.endswith(RESET))

    def test_color_policy_respects_terminal_transport_redirection_and_controls(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        tty, pipe = Terminal(), io.StringIO()
        self.assertTrue(color_enabled('auto', tty, environment={}))
        self.assertFalse(color_enabled('auto', pipe, environment={}))
        self.assertTrue(color_enabled('auto', pipe, environment={'ACARS_STDOUT_TTY': '1'}))
        self.assertFalse(color_enabled('auto', tty, environment={'ACARS_STDOUT_TTY': '0'}))
        self.assertFalse(color_enabled('auto', tty, environment={'NO_COLOR': '1'}))
        self.assertFalse(color_enabled('auto', tty, environment={'TERM': 'dumb'}))
        self.assertTrue(color_enabled('always', pipe, environment={'NO_COLOR': '1', 'TERM': 'dumb'}))
        self.assertFalse(color_enabled('never', tty, environment={'ACARS_STDOUT_TTY': '1'}))
        self.assertTrue(color_enabled('auto', pipe, 'stderr', {'ACARS_STDERR_TTY': '1', 'ACARS_STDOUT_TTY': '0'}))


class InterpretationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frames = [json.loads(line) for line in REFERENCE.read_bytes().splitlines()]
        cls.catalog = load_catalog()

    def synthetic_trp(self):
        # Authored values exercise the measured 70-character grammar without
        # copying a newly received frame or vendoring an upstream test fixture.
        def row(latitude, longitude, altitude, tas, sat):
            return ('%8.4f%9.4f%05d65432%04d0.0120.008 12.34 -56.78 12345%3d 123OFF'
                    % (latitude, longitude, altitude, tas, sat))
        partial = row(41.2500, -72.2500, 34998, 451, -50)[23:]
        return {'tail': 'TESTTRP', 'flight': 'ZZ1234', 'label': 'H1', 'msgno': 'D90B',
                'text': '#DFB' + '\r\n'.join((partial,
                    row(41.1250, -72.5000, 35000, 450, -50),
                    row(41.0000, -72.7500, 35004, 452, -49)))}

    def test_trp_continuation_decodes_two_observations_and_aligned_partial(self):
        frame = self.synthetic_trp()
        original = json.dumps(frame)
        decoded = decode_frame(frame)
        self.assertEqual(decoded['profile'], 'trp-widebody70-v1')
        self.assertEqual(decoded['summary'], 'Weather track [B/final]')
        fields = decoded['fields']
        self.assertFalse(fields['header_present'])
        self.assertNotIn('departure', fields)
        self.assertNotIn('header_time_utc', fields)
        self.assertEqual(len(fields['observations']), 2)
        for observation, latitude, longitude, altitude, tas in zip(fields['observations'],
                (41.1250, 41.0000), (-72.5000, -72.7500), (35000, 35004), (450, 452)):
            self.assertEqual(observation['latitude'], latitude)
            self.assertEqual(observation['longitude'], longitude)
            self.assertEqual(observation['pressure_altitude_ft'], altitude)
            self.assertEqual(observation['true_airspeed_kt'], tas)
            self.assertEqual(observation['static_air_temperature_c'], -50 if tas == 450 else -49)
            self.assertNotIn('time', observation)
            self.assertIn('OFF', observation['unparsed_fields'][-1])
            for unsupported in ('weight', 'fuel', 'edr', 'wind', 'phase'):
                self.assertNotIn(unsupported, observation)
        partial = fields['leading_partial']
        self.assertEqual(partial['true_airspeed_kt'], 451)
        self.assertEqual(partial['static_air_temperature_c'], -50)
        for absent in ('latitude', 'longitude', 'pressure_altitude_ft'):
            self.assertNotIn(absent, partial)
            self.assertIn(absent, partial['missing_fields'])
        self.assertEqual(json.dumps(frame), original)
        self.assertIs(decoded['raw'], frame)

    def test_trp_frozen_opening_and_continuation_keep_split_rows_separate(self):
        opening = self.frames[276]
        continuation = self.frames[277]
        a, b = interpret(opening), interpret(continuation)
        self.assertEqual(a['profile'], 'trp-widebody70-v1')
        self.assertEqual(b['profile'], 'trp-widebody70-v1')
        self.assertEqual(a['fields']['departure'], 'LIMC')
        self.assertEqual(a['fields']['destination'], 'KJFK')
        self.assertEqual(a['fields']['header_time_utc'], '175021')
        self.assertEqual(len(a['fields']['observations']), 2)
        self.assertEqual(len(b['fields']['observations']), 2)
        prefix = a['fields']['unparsed_lines'][-1]['raw']
        suffix = b['fields']['leading_partial']['raw']
        self.assertEqual(len(prefix), 23)
        self.assertEqual(len(suffix), 47)
        self.assertEqual(len(prefix + suffix), 70)
        # No combined observation is synthesized even with both frames present.
        stream = io.StringIO()
        table = TextTable(stream, 80, details=True)
        table.write(decode_frame(opening))
        table.write(decode_frame(continuation))
        output = stream.getvalue()
        self.assertEqual(table.count, 2)
        self.assertIn('D55A Weather track [A/more]', output)
        self.assertIn('D55B Weather track [B/final]', output)
        self.assertIn('earlier parts not verified', output)
        self.assertIn(prefix, output)
        self.assertIn(suffix, output)

    def test_trp_reference_fields_and_pinned_attribution(self):
        decoded = interpret(self.frames[276])
        observations = decoded['fields']['observations']
        self.assertEqual([(row['pressure_altitude_ft'], row['true_airspeed_kt'], row['static_air_temperature_c'])
                          for row in observations], [(40000, 487, -57), (39999, 478, -57)])
        self.assertTrue(any('aacbd17eb09cbc4456c13bb545e54f1f0eafd823' in note for note in decoded['notes']))
        self.assertTrue(any('weather_observation.ts' in note for note in decoded['notes']))

    def test_trp_headerless_match_requires_continuation_and_exact_valid_fields(self):
        frame = self.synthetic_trp()
        for msgno in ('D90A', '', 'garbage'):
            with self.subTest(msgno=msgno):
                self.assertIsNone(interpret(dict(frame, msgno=msgno))['profile'])
        for label, prefix in (('15', '#DFB'), ('H1', '#CFB'), ('H1', '#M1B')):
            with self.subTest(label=label, prefix=prefix):
                self.assertIsNone(interpret(dict(frame, label=label, text=frame['text'].replace('#DFB', prefix)))['profile'])
        for header in ('TRP EGLL KJFK 07  8 117   0  0 256199', 'UNRELATED HEADER',
                       'TRP missing route 175021'):
            body = frame['text'].split('\r\n')[1:]
            text = '#DFB' + '\r\n'.join([header, *body])
            self.assertIsNone(interpret(dict(frame, text=text))['profile'])
        for original, changed in ((' 41.1250', ' 91.1250'), (' -72.5000', '-182.5000'),
                                   ('35000', '35x00'), ('0450', '０450'), ('-50', '-99'),
                                   ('0.012', '0.12')):
            with self.subTest(original=original, changed=changed):
                malformed = frame['text'].replace(original, changed)
                self.assertIsNone(interpret(dict(frame, text=malformed))['profile'])

    def test_trp_default_is_compact_ascii_and_details_expose_framing_and_opaque_values(self):
        frame = self.synthetic_trp()
        stream = io.StringIO()
        TextTable(stream, 80).write(decode_frame(frame))
        output = stream.getvalue()
        self.assertEqual(len(output.splitlines()), 4)
        self.assertIn('D90B Weather track [B/final]', output)
        self.assertIn('Partial: position/alt missing; TAS 451 kt; SAT -50 C', output)
        self.assertIn('pressure alt 35,000 ft; TAS 450 kt; SAT -50 C', output)
        self.assertNotIn(r'\r\n', output)
        self.assertNotIn('OFF', output)
        self.assertTrue(output.isascii())
        for line in output.splitlines():
            self.assertLessEqual(len(line), 80)
        stream = io.StringIO()
        TextTable(stream, 80, details=True).write(decode_frame(frame))
        details = stream.getvalue()
        self.assertIn('Source: #DFB / Flight data acquisition', details)
        self.assertIn('Report D90, part B (continuation); final block', details)
        self.assertIn('earlier parts not verified', details)
        self.assertIn('Opening/header absent', details)
        self.assertIn('65432', details)
        self.assertIn('OFF', details)

    def test_unknown_multiline_payload_preserves_lines_and_escapes_other_controls(self):
        frame = {'tail': 'TEST', 'label': 'H1', 'msgno': 'D10B',
                 'text': '#DFBFirst record\r\nSecond record\n\nLast\r\x1b[31m\t\u202e'}
        stream = io.StringIO()
        TextTable(stream, 80).write(decode_frame(frame))
        output = stream.getvalue()
        self.assertNotIn(r'\r\n', output)
        self.assertIn('    First record\n    Second record\n    \n    Last', output)
        self.assertIn(r'Last\r\x1b[31m\t\u202e', output)
        self.assertNotIn('\x1b', output)
        self.assertTrue(output.isascii())
        stream = io.StringIO()
        TextTable(stream, 80).write(decode_frame(dict(frame, msgno='D10B\nFORGED')))
        self.assertIn(r'D10B\nFORGED', stream.getvalue())
        self.assertNotIn('\n    FORGED', stream.getvalue())

    def test_fst_profile_matches_real_layout_and_preserves_raw(self):
        raw = self.frames[68]  # fixed reference line 69
        before = json.dumps(raw)
        decoded = decode_frame(raw, self.catalog)
        self.assertEqual(decoded['profile'], 'fst01-decimal-v1')
        self.assertEqual(decoded['fields']['departure'], 'EGLL')
        self.assertEqual(decoded['fields']['destination'], 'KJFK')
        self.assertEqual(decoded['fields']['position'], (42.3239, -71.1474))
        self.assertEqual(decoded['fields']['flight_level'], 380)
        self.assertEqual(decoded['fields']['temperature_c'], -50)
        self.assertIn('Temp -50 C', decoded['summary'])
        self.assertIn('6025021919944813112514581423', decoded['summary'])
        self.assertEqual(json.dumps(raw), before)
        self.assertIs(decoded['raw'], raw)

    def test_fst_southern_eastern_variant_and_explicit_positive_temperature(self):
        decoded = interpret({'label': '15', 'text': 'FST01YSSYNZAAS334455E1511234380 195 468 P12C 12345'})
        self.assertEqual(decoded['fields']['position'], (-33.4455, 151.1234))
        self.assertEqual(decoded['fields']['temperature_c'], 12)

    def test_fst_requires_label_exact_width_valid_position_and_temperature_layout(self):
        example = self.frames[68]['text']
        for label, text in [('H1', example), ('15', example.replace('N423239', 'N42323')),
                            ('15', example.replace('N423239', 'N993239')),
                            ('15', '(2N42237W 71248OFF1210261451B1818------- (Z')]:
            with self.subTest(label=label, text=text):
                self.assertIsNone(interpret({'label': label, 'text': text})['profile'])
        for remainder in (' 195 468 -60C 123', ' 195 M60C 468 123', ' 195 468 M60F 123'):
            decoded = interpret({'label': '15', 'text': example[:31] + remainder})
            self.assertEqual(decoded['profile'], 'fst01-decimal-v1')
            self.assertNotIn('temperature_c', decoded['fields'])

    def test_fmc_pos_uses_minutes_and_keeps_unknown_numbers_uninterpreted(self):
        first = interpret(self.frames[64])
        self.assertEqual(first['profile'], 'fmc-pos-ddm-v1')
        self.assertAlmostEqual(first['fields']['position'][0], 42.045)
        self.assertAlmostEqual(first['fields']['position'][1], -71.28)
        self.assertEqual(first['fields']['next_waypoint'], 'PVD')
        self.assertEqual(first['fields']['next_eta_utc'], '142429')
        self.assertIn('25846', first['fields']['unparsed_tail'])
        self.assertIn('checksum not verified', first['notes'][0])
        second = interpret(self.frames[285])
        self.assertAlmostEqual(second['fields']['position'][0], 43 + 25.3 / 60)
        self.assertAlmostEqual(second['fields']['position'][1], -(70 + 36.5 / 60))
        malformed = dict(self.frames[64], text=self.frames[64]['text'].replace('N42027', 'N42627'))
        self.assertIsNone(interpret(malformed)['profile'])

    def test_fmc_progress_only_extracts_valid_tagged_fields(self):
        decoded = interpret(self.frames[443])
        self.assertEqual(decoded['profile'], 'fmc-prg-tags-v1')
        self.assertEqual(decoded['fields']['destination'], 'EGLL')
        self.assertEqual(decoded['fields']['runway'], '09R')
        self.assertEqual(decoded['fields']['report_time_utc'], '223029')
        self.assertNotIn('altitude', decoded['fields'])
        for runway in ('00', '39', '09 R', '99'):
            frame = dict(self.frames[443], text=self.frames[443]['text'].replace('09R', runway))
            self.assertIsNone(interpret(frame)['profile'])

    def test_link_events_and_oooi_keep_event_time_separate(self):
        decoded = interpret({'label': 'SA', 'text': '0LS142259V'})
        self.assertEqual(decoded['meaning'], 'Link lost')
        self.assertIn('SATCOM lost 14:22:59Z', decoded['summary'])
        self.assertIsNone(interpret({'label': 'SA', 'text': '0LS242259V'})['profile'])
        decoded = interpret({'label': 'QR', 'text': 'KBEDKTEB23590012'})
        self.assertEqual(decoded['fields']['event'], 'ON')
        self.assertEqual(decoded['fields']['event_time_utc'], '2359')
        self.assertEqual(decoded['fields']['unparsed_tail'], '0012')
        self.assertIn('date unresolved', decoded['notes'][0])

    def test_unsupported_payloads_do_not_invent_semantics_or_units(self):
        proprietary = {'label': 'H1', 'text': '#DFB0611-00001100 20999 20999 79 -16.0', 'msgno': 'D17E', 'end': True}
        decoded = decode_frame(proprietary)
        self.assertIsNone(decoded['profile'])
        self.assertEqual(decoded['fields'], {'sublabel': 'DF'})
        self.assertNotIn('feet', decoded['summary'])
        self.assertEqual(interpret({'label': '1L', 'text': '0000000150'})['meaning'], 'Airline-specific')
        self.assertEqual(interpret({'label': 'ZZ', 'text': ''})['meaning'], 'Unknown label')
        self.assertEqual(interpret({'label': '_d', 'text': ''})['meaning'], 'Demand / response')
        self.assertEqual(interpret({'label': 'Q7', 'text': ''})['meaning'], 'Delay message')
        self.assertEqual(interpret({'label': '5U', 'text': ''})['meaning'], 'Weather request')
        self.assertEqual(interpret({'label': '5V', 'text': ''})['meaning'], 'Unknown label')

    def test_registration_enrichment_is_attributed_and_never_inferred_from_flight(self):
        known = decode_frame({'tail': 'N817NW', 'flight': 'NW0182'}, self.catalog)
        self.assertEqual(known['metadata']['airline'], 'Delta Air Lines')
        self.assertIn('source', known['metadata'])
        unknown = decode_frame({'tail': 'NOT-KNOWN', 'flight': 'NW0182'}, self.catalog)
        self.assertEqual(unknown['metadata'], {})

    def test_eastern_time_uses_dst_and_distinguishes_repeated_hour(self):
        summer = reception_time(1791828300.09302)
        self.assertEqual(summer.strftime('%H:%M:%S %Z'), '14:05:00 EDT')
        first = reception_time(1793511000)  # 2026-11-01 05:30 UTC
        second = reception_time(1793514600)  # 2026-11-01 06:30 UTC
        self.assertEqual(first.strftime('%H:%M %Z'), '01:30 EDT')
        self.assertEqual(second.strftime('%H:%M %Z'), '01:30 EST')
        for timestamp in (None, '123', True, float('nan'), float('inf'), 10 ** 400):
            self.assertIsNone(reception_time(timestamp))

    def test_ascii_table_preserves_duplicates_empty_msgno_fragments_and_sanitizes(self):
        stream = io.StringIO()
        table = TextTable(stream, 200, details=True)
        empty = decode_frame({'timestamp': 1791828300, 'label': '_d', 'tail': 'N817NW',
                              'flight': 'NW0182', 'msgno': 'S61A', 'text': ''}, self.catalog)
        table.write(empty)
        table.write(empty)
        table.write(decode_frame({'label': 'H1', 'text': '\x1b[31mEVIL\n\r\t\u202e', 'end': True}))
        output = stream.getvalue()
        self.assertEqual(table.count, 3)
        self.assertEqual(output.count('S61A'), 4)  # displayed message plus raw JSON
        self.assertIn('more blocks follow', output)
        self.assertIn(r'\x1b[31m', output)
        self.assertIn(r'\u202e', output)
        self.assertNotIn('\x1b', output)
        self.assertTrue(output.isascii())

    def test_narrow_table_stays_within_terminal_width(self):
        stream = io.StringIO()
        table = TextTable(stream, 80)
        table.header('saved input')
        table.write(decode_frame(self.frames[68], self.catalog))
        for line in stream.getvalue().splitlines():
            self.assertLessEqual(len(line), 80, line)
        self.assertIn('FST01', interpret(self.frames[68])['notes'][0])


class DisplayCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='acars-display-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def display(self, *args):
        env = dict(os.environ)
        # These invocations are direct Python processes with newly captured
        # streams, rather than the Gradle formatter's original console pipes.
        env.pop('ACARS_STDOUT_TTY', None)
        env.pop('ACARS_STDERR_TTY', None)
        return subprocess.run([sys.executable, str(DISPLAY), *map(str, args)],
                              env=env, capture_output=True, text=True, timeout=15)

    def test_alert_color_is_forced_or_clean_for_redirected_output(self):
        path = self.root / 'synthetic-warning.jsonl'
        path.write_text(json.dumps(synthetic_warning()) + '\n')
        auto = self.display('--width', '80', path)
        forced = self.display('--width', '80', '--color', 'always', path)
        never = self.display('--width', '80', '--color', 'never', path)
        self.assertEqual(auto.returncode, 0, auto.stderr)
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertEqual(never.returncode, 0, never.stderr)
        self.assertNotIn(RED, auto.stdout)
        self.assertNotIn(RED, never.stdout)
        self.assertIn(RED, forced.stdout)
        self.assertEqual(re.sub(r'\x1b\[[0-9;]*m', '', forced.stdout), never.stdout)

    def test_input_and_argument_errors_have_safe_optional_red_styling(self):
        path = self.root / 'bad.jsonl'
        path.write_text('not json\n')
        red = self.display('--color', 'always', path)
        plain = self.display('--color', 'never', path)
        self.assertEqual(red.returncode, 1)
        self.assertIn(RED + 'Input error:', red.stderr)
        self.assertNotIn(RED, plain.stderr)
        early = self.display('--color=always', '--unknown-option')
        self.assertEqual(early.returncode, 2)
        self.assertIn(RED, early.stderr)
        missing = self.root / 'missing\x1b[32m.jsonl'
        safe = self.display('--color', 'always', missing)
        self.assertNotIn('\x1b[32m', safe.stderr)
        self.assertIn(r'\x1b[32m', safe.stderr)

    def test_offline_reference_has_all_frames_and_preserves_bytes(self):
        before = hashlib.sha256(REFERENCE.read_bytes()).hexdigest()
        result = self.display('--width', '200', REFERENCE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('478 received blocks displayed; 0 invalid input lines.', result.stdout)
        self.assertIn('EGLL -> KJFK', result.stdout)
        self.assertIn('British Airways', result.stdout)
        self.assertIn('Austrian Airlines', result.stdout)
        self.assertTrue(result.stdout.isascii())
        self.assertEqual(hashlib.sha256(REFERENCE.read_bytes()).hexdigest(), before)
        self.assertEqual(before, '0788caf5224dedd91ae02780e4e82a2e47703d07cc6ee961231c5e2a8757ed8e')

    def test_directory_input_and_bad_line_reports_keep_valid_rows_in_order(self):
        (self.root / 'b.jsonl').write_text('{"tail":"SECOND","text":"end"}\n')
        (self.root / 'a.jsonl').write_bytes(b'{"tail":"FIRST","text":"start"}\r\nnot-json\n[]\n{"timestamp":NaN}\n')
        original = (self.root / 'a.jsonl').read_bytes()
        result = self.display(self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn('a.jsonl:2', result.stderr)
        self.assertIn('a.jsonl:3', result.stderr)
        self.assertIn('a.jsonl:4', result.stderr)
        self.assertIn('2 received blocks displayed; 3 invalid input lines.', result.stdout)
        self.assertLess(result.stdout.index('FIRST'), result.stdout.index('SECOND'))
        self.assertEqual((self.root / 'a.jsonl').read_bytes(), original)

    def test_catalog_requires_attribution_and_custom_catalog_is_used(self):
        path = self.root / 'catalog.json'
        path.write_text(json.dumps({'aircraft': {'TEST': {'type': 'B772'}}}))
        result = self.display('--catalog', path)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nonempty source', result.stderr)
        path.write_text(json.dumps({'aircraft': {'TEST': {
            'type': 'TEST', 'model': 'Test model', 'airline': 'Test operator',
            'as_of': '2026-12-05', 'source': 'test fixture'}}}))
        records = self.root / 'messages.jsonl'
        records.write_text('{"tail":"TEST","text":"message"}\n')
        result = self.display('--catalog', path, '--details', records)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Test operator', result.stdout)
        self.assertIn('Catalog as of 2026-12-05: test fixture', result.stdout)

    def fake_stream(self, mode):
        script = self.root / 'stream.py'
        script.write_text('''import json, os, signal, sys, time
from pathlib import Path
assert os.environ['ACARS_STDOUT_FORMAT'] == 'json'
root, mode = Path(sys.argv[1]), sys.argv[2]
def emit(tail):
    print(json.dumps({'tail':tail,'msgno':'S61A','label':'_d','text':''}), flush=True)
def stop(signum, frame):
    (root / 'stopped').write_text('graceful')
    if mode != 'closed':
        emit('FINAL')
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(root / 'ready').write_text(str(os.getpid()))
emit('FIRST')
if mode == 'failure':
    sys.exit(7)
if mode == 'closed':
    os.close(1)
while True:
    time.sleep(0.05)
    if mode == 'heartbeat':
        emit('NEXT')
''')
        return [sys.executable, str(DISPLAY), '--command', sys.executable,
                str(script), str(self.root), mode]

    def wait_ready(self, process):
        deadline = time.monotonic() + 5
        while not (self.root / 'ready').exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail('Display exited before fake decoder started: ' + str(process.communicate()))
            time.sleep(0.01)
        self.assertTrue((self.root / 'ready').exists())

    def test_live_stream_is_flushed_and_sigterm_drains_final_frame(self):
        process = subprocess.Popen(self.fake_stream('wait'), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.wait_ready(process)
        self.assertTrue(select.select([process.stdout], [], [], 2)[0], 'No promptly flushed display output')
        process.send_signal(signal.SIGTERM)
        output, errors = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, errors)
        self.assertIn('FIRST', output)
        self.assertIn('FINAL', output)
        self.assertEqual((self.root / 'stopped').read_text(), 'graceful')

    def test_live_decoder_failure_is_propagated(self):
        result = subprocess.run(self.fake_stream('failure'), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn('FIRST', result.stdout)

    def test_closed_decoder_stdout_is_reaped_and_not_reported_as_success(self):
        result = subprocess.run(self.fake_stream('closed'), capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / 'stopped').read_text(), 'graceful')

    def test_broken_display_pipe_reaps_owned_decoder(self):
        process = subprocess.Popen(self.fake_stream('heartbeat'), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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

    def test_portable_launcher_default_and_json_mode_keep_native_logging(self):
        bundle = self.root / 'bundle with spaces'
        (bundle / 'bin').mkdir(parents=True)
        (bundle / 'data').mkdir()
        shutil.copy(ROOT / 'Scripts/start-acars.command', bundle / 'start-acars.command')
        (bundle / 'start-acars.command').chmod(0o755)
        probe = bundle / 'bin/check-sdr'
        probe.write_text('#!/bin/sh\nif [ "$1" = "--count" ]; then echo 1; else echo "Fake receiver"; fi\n')
        probe.chmod(0o755)
        decoder = bundle / 'bin/acarsdec'
        decoder.write_text('#!' + sys.executable + '''
import json, sys
from pathlib import Path
args = sys.argv[1:]
Path(__file__).with_name('arguments.json').write_text(json.dumps(args))
row = '{"tail":"TEST","text":"message"}'
if 'json:file' in args:
    print(row, flush=True)
else:
    print('FULL MESSAGE', flush=True)
path = next(x.split('json:file:path=',1)[1].split(',rotate=',1)[0] for x in args if x.startswith('json:file:path='))
with open(path, 'a') as stream:
    stream.write(row + '\\n')
''')
        decoder.chmod(0o755)
        log = bundle / 'data/acars.jsonl'
        log.write_bytes(b'original bytes\r\n')
        env = dict(os.environ)
        env.pop('ACARS_STDOUT_FORMAT', None)
        launcher = bundle / 'start-acars.command'
        full = subprocess.run([str(launcher), '131.550'], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(full.returncode, 0, full.stderr)
        self.assertIn('FULL MESSAGE', full.stdout)
        streamed = subprocess.run([str(launcher), '131.550'], env=dict(env, ACARS_STDOUT_FORMAT='json'), capture_output=True, text=True, timeout=10)
        self.assertEqual(streamed.returncode, 0, streamed.stderr)
        self.assertEqual(json.loads(streamed.stdout)['tail'], 'TEST')
        self.assertIn('Fake receiver', streamed.stderr)
        self.assertIn('Receiver settings:', streamed.stderr)
        arguments = json.loads((bundle / 'bin/arguments.json').read_text())
        self.assertIn('json:file:path=' + str(log) + ',rotate=daily', arguments)
        self.assertIn('json:file', arguments)
        self.assertNotIn('full:file', arguments)
        self.assertEqual(arguments[arguments.index('-g') + 1], '49.6')
        self.assertEqual(arguments[arguments.index('-p') + 1], '0')
        self.assertTrue(log.read_bytes().startswith(b'original bytes\r\n'))


if __name__ == '__main__':
    unittest.main()
