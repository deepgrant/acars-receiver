"""Authored A321 fixtures; the real receiver/logs are never opened by tests."""
import copy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import RED, TextTable, decode_frame
from acars_reports import AircraftReportSession

DISPLAY = ROOT / 'Scripts/show-messages.py'
BASE = datetime(2026, 12, 6, 21, 29, tzinfo=timezone.utc).timestamp()


def body01(tail='NTEST1'):
    return ('A01/A32101,1,1/CC%s,DEC06,211440,KBOS,KORD,1234/' % tail +
            'C106,16638,5000,12,0010,0,0100,12,X/CEN092,29005,299,772,1685,286,I62024/'
            'EC017192,02618,01106,73,25/EE016904,00819,00334,73/'
            'N11339,1338,4039,0820,0871,0347,10494/N21339,1338,3998,0814,0872,0339,10322/'
            'S116918,0729,1721,4430,09061,066/S216251,0700,1698,4373,09032,066/'
            'T1099,080,00,025,48,158,06763,N099/T2097,080,00,019,46,190,06753,N097/'
            'V103D04,00208,08000,244,113,N063/V203D04,00208,08000,257,111,0002/'
            'V3005,002,269/V4013,002,206/')


def body38():
    return ('A38/A32138,1,1/C1TRP,212838,KBOS,KORD,09,8,16840/'
            'C2427600,-0733661,289,01683,461,0305,1/C3427098,-0728012,262,01680,436,0345,1/'
            'C4426511,-0722807,205,01679,413,0445,1/C5425928,-0718018,143,01678,375,0577,1/'
            'C6425217,-0714131,098,01678,294,0696,1/C70000070,0000028,0581,27860,15159,-37/'
            'C80000622,0000115,0473,26483,14839,-31/C90003595,0000155,0482,26067,14719,-19/'
            'C00003447,0000061,0317,26322,14639,-07/E10002628,0000074,0234,22132,14639,01/'
            'E20042421,01111,00920,00007,-0027,06,253/E3000,01/')


def body40(tail='NTEST1'):
    return ('A40/A32140,1,1/C1%s,DEC06,212832,KBOS,KORD,1234/' % tail +
            'C271,16701,0001,10,0011,0,1100,10,X/C30122,09932,251,455,1678,286,I62024/C40978/')


def frames(body, cuts=(), tail='NTEST1', group='D01', base=BASE):
    boundaries = (0, *cuts, len(body))
    rows = []
    for index, (left, right) in enumerate(zip(boundaries, boundaries[1:])):
        row = {'timestamp': base + index * 4, 'station_id': 'TEST', 'mode': '2',
               'tail': tail, 'flight': 'ZZ1234', 'label': 'H1', 'block_id': str(index * 3),
               'msgno': group + chr(ord('A') + index), 'text': '#DFB' + body[left:right]}
        if index < len(boundaries) - 2:
            row['end'] = True
        rows.append(row)
    return rows


def split_frames(number):
    body = {'01': body01, '38': body38, '40': body40}[number]()
    if number == '01':
        cuts = (body.index(',0347') + 4, body.index(',113,N063') + 1)
    elif number == '38':
        cuts = (body.index('/C6') + 2, body.index('/E1') + 12)
    else:
        cuts = (body.index('/C3') + 6, body.index('/C4'))
    return frames(body, cuts)


def process(session, row, line=1):
    return session.process(decode_frame(row), 'authored:%d' % line)


def completed(decoded):
    assembly = decoded['fields'].get('assembly', {})
    return assembly.get('complete', False) and not assembly.get('duplicate', False)


class AircraftReportTests(unittest.TestCase):
    def test_report01_scaled_fields_and_side_by_side_engines_in_normal_ascii(self):
        row = frames(body01())[0]
        before = copy.deepcopy(row)
        decoded = process(AircraftReportSession(), row)
        self.assertTrue(completed(decoded))
        fields = decoded['fields']
        self.assertEqual(decoded['profile'], 'a321-iae-report01-v1')
        self.assertEqual(fields['pressure_altitude_ft'], 29005)
        self.assertEqual(fields['calibrated_airspeed_kt'], 299)
        self.assertEqual(fields['mach'], .772)
        self.assertEqual(fields['total_air_temperature_c'], -9.2)
        self.assertEqual(fields['cg_percent'], 28.6)
        self.assertEqual(fields['report_time']['utc'], '2026-12-06T21:14:40+00:00')
        self.assertEqual(fields['engines']['1'], {'epr_actual': 1.339, 'epr_command': 1.338,
            'egt_c': 403.9, 'n1_percent': 82.0, 'n2_percent': 87.1,
            'fuel_flow_raw': '0347', 'other_raw': '10494'})
        self.assertEqual(fields['engines']['2']['egt_c'], 399.8)
        for width in (60, 80, 120, 180, 200):
            with self.subTest(width=width):
                output = io.StringIO()
                TextTable(output, width, color='always').write(decoded)
                lines = output.getvalue().splitlines()
                self.assertTrue(any('Engine 1' in line and 'Engine 2' in line for line in lines))
                self.assertTrue(any('403.9' in line and '399.8' in line for line in lines))
                self.assertTrue(any('82.0' in line and '81.4' in line for line in lines))
                self.assertIn('Engine cruise Report 01', ' '.join(output.getvalue().split()))
                self.assertNotIn('10494', output.getvalue())
                self.assertNotIn('1685', output.getvalue())
                self.assertNotIn('0347', output.getvalue())
                self.assertTrue(output.getvalue().isascii())
                self.assertNotIn(RED, output.getvalue())
                self.assertTrue(all(len(line) <= width for line in lines))
        details = io.StringIO()
        TextTable(details, 80, details=True).write(decoded)
        self.assertIn('"fuel_flow_raw": "0347"', details.getvalue())
        self.assertIn('"other_raw": "10494"', details.getvalue())
        self.assertIn('"gross_weight_raw": "1685"', details.getvalue())
        self.assertNotIn('fuel_flow_lb', details.getvalue())
        self.assertIs(decoded['raw'], row)
        self.assertEqual(row, before)

    def test_report38_extracts_only_five_positions_and_keeps_remaining_fields(self):
        session = AircraftReportSession()
        rows = split_frames('38')
        before = copy.deepcopy(rows)
        a, b, final = [process(session, row, index) for index, row in enumerate(rows, 1)]
        self.assertEqual(len(a['fields']['positions']), 4)
        self.assertEqual(len(b['fields']['positions']), 5)
        self.assertIn('Position C6: 42.5217N 71.4131W', b['display_lines'])
        self.assertTrue(completed(final))
        fields = final['fields']
        self.assertEqual(fields['header_time_utc'], '212838')
        self.assertEqual(fields['header_other_raw'], ['09', '8', '16840'])
        self.assertEqual([p['section'] for p in fields['positions']], ['C2', 'C3', 'C4', 'C5', 'C6'])
        self.assertEqual(fields['positions'][0], {'section': 'C2', 'latitude': 42.7600,
            'longitude': -73.3661, 'other_raw': ['289', '01683', '461', '0305', '1']})
        self.assertEqual(fields['sections']['E3'], '000,01')
        self.assertIn('16:28:38 EST', fields['report_time']['display'])
        self.assertTrue(fields['report_time']['date_inferred'])
        self.assertIn('date inferred near reception', fields['report_time']['display'])
        self.assertNotIn('altitude', json.dumps(fields))
        self.assertNotIn('time', json.dumps(fields['positions']))
        self.assertEqual([source['text'] for source in fields['assembly']['source_frames']], [row['text'] for row in rows])
        self.assertEqual(rows, before)
        output = io.StringIO()
        TextTable(output, 80).write(final)
        self.assertIn('Track positions Report 38', output.getvalue())
        self.assertNotIn('27860', output.getvalue())

    def test_report38_header_clock_infers_nearest_day_or_keeps_explicit_utc_only(self):
        body = body38().replace('212838', '235958')
        row = frames(body, base=datetime(2026, 12, 7, 0, 1, tzinfo=timezone.utc).timestamp())[0]
        decoded = decode_frame(row)
        self.assertEqual(decoded['fields']['report_time']['utc'], '2026-12-06T23:59:58+00:00')
        decoded = decode_frame(dict(row, timestamp=None))
        self.assertFalse(decoded['fields']['report_time']['date_inferred'])
        self.assertIn('23:59:58Z (UTC; date unavailable)', '\n'.join(decoded['display_lines']))
        self.assertNotIn('utc', decoded['fields']['report_time'])

    def test_report38_extreme_timestamps_keep_utc_and_do_not_interrupt_following_frames(self):
        with tempfile.TemporaryDirectory(prefix='acars-report38-dates-') as directory:
            for value in (253402214400, -62135596800):
                with self.subTest(timestamp=value):
                    row = frames(body38(), base=value)[0]
                    report = decode_frame(row)
                    self.assertFalse(report['fields']['report_time']['date_inferred'])
                    self.assertIn('UTC; date unavailable', report['fields']['report_time']['display'])
                    path = Path(directory) / 'dates.jsonl'
                    path.write_text(json.dumps(row) + '\n' + json.dumps({'tail': 'AFTER', 'text': 'Still readable'}) + '\n')
                    result = subprocess.run([sys.executable, str(DISPLAY), str(path)],
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('Still readable', result.stdout)
                    self.assertIn('2 received blocks displayed; 0 invalid input lines.', result.stdout)

    def test_report40_marks_inference_in_default_and_details_with_unscaled_weight(self):
        decoded = process(AircraftReportSession(), frames(body40())[0])
        self.assertTrue(completed(decoded))
        fields = decoded['fields']
        self.assertEqual(fields['field_confidence'], 'inferred')
        self.assertEqual(fields['total_air_temperature_c'], 12.2)
        self.assertEqual(fields['pressure_altitude_ft'], 9932)
        self.assertEqual(fields['calibrated_airspeed_kt'], 251)
        self.assertEqual(fields['mach'], .455)
        self.assertEqual(fields['cg_percent'], 28.6)
        self.assertEqual(fields['gross_weight_raw'], '1678')
        self.assertIn('pressure_altitude_ft', fields['inferred_fields'])
        self.assertIn('environment fields inferred', decoded['summary'])
        output = io.StringIO()
        TextTable(output, 80, details=True).write(decoded)
        text = output.getvalue()
        self.assertIn('Inferred Air temp (total) +12.2 C; pressure altitude 9932 ft', text)
        self.assertIn('Report purpose/trigger and C4 meaning are unverified.', text)
        self.assertIn('"field_confidence": "inferred"', text)
        self.assertIn('"C4": "0978"', text)
        self.assertNotIn('gross_weight_lb', text)
        for removed in (',286', ',1678,286'):
            changed = body40().replace(removed, '')
            self.assertIsNone(decode_frame(frames(changed)[0])['profile'])

    def test_all_two_part_boundaries_preserve_split_prefixes_tags_and_numbers(self):
        for make_body in (body01, body38, body40):
            body = make_body()
            for cut in range(1, len(body)):
                with self.subTest(report=body[:3], cut=cut):
                    session = AircraftReportSession()
                    rows = frames(body, (cut,))
                    process(session, rows[0])
                    final = process(session, rows[1])
                    self.assertTrue(completed(final))
                    self.assertEqual(final['fields']['assembly']['parts'], ['A', 'B'])

    def test_temperature_sign_forms_preserve_correct_tenths(self):
        for make_body, original in ((body01, 'N092'), (body40, '0122')):
            for token, expected in (('N099', -9.9), ('P123', 12.3), ('0123', 12.3), ('+123', 12.3), ('-123', -12.3)):
                with self.subTest(report=make_body.__name__, token=token):
                    body = make_body().replace(original, token, 1)
                    self.assertEqual(decode_frame(frames(body)[0])['fields']['total_air_temperature_c'], expected)
        body = body38().replace(',15159,-37/', ',15159,05/')
        self.assertTrue(completed(process(AircraftReportSession(), frames(body)[0])))

    def test_coordinates_allow_endpoints_and_reject_invalid_ranges_or_widths(self):
        for lat, lon, expected in (('900000', '1800000', (90, 180)),
                                   ('-900000', '-1800000', (-90, -180)),
                                   ('+000000', '+0000000', (0, 0))):
            body = body38().replace('427600,-0733661', lat + ',' + lon)
            position = decode_frame(frames(body)[0])['fields']['positions'][0]
            self.assertEqual((position['latitude'], position['longitude']), expected)
        for bad in ('900001,-0733661', '427600,-1800001', '42760,-0733661', '427600,-073366', '427600,N0733661'):
            with self.subTest(bad=bad):
                self.assertIsNone(decode_frame(frames(body38().replace('427600,-0733661', bad))[0])['profile'])

    def test_unknown_variants_duplicate_or_missing_sections_and_bad_values_stay_raw(self):
        changes = [(body01(), [('A32101', 'A32001'), ('I62024', 'C62024'), ('I62024', 'I99999'),
                              ('NTEST1,DEC06', 'OTHER1,DEC06'), ('/N2', '/N1'), ('/N2', '/NX'),
                              ('1339,1338', '0339,1338'), ('0820,0871', '1820,0871'),
                              ('DEC06,211440', 'DEC99,211440'), ('299,772', '299,9999')]),
                   (body38(), [('A32138', 'A32038'), ('TRP,212838', 'TRP,242838'), ('/C3', '/C2'),
                              ('/E3', '/E4'), (',09,8,16840', ',09,08,16840')]),
                   (body40(), [('A32140', 'A31940'), ('I62024', 'C62024'), ('/C40978/', '/C40978/EXTRA/'),
                              ('09932,251', '99932,251'), ('0122,09932', '9999,09932')])]
        for body, substitutions in changes:
            for old, new in substitutions:
                with self.subTest(old=old, new=new):
                    row = frames(body.replace(old, new))[0]
                    decoded = process(AircraftReportSession(), row)
                    self.assertIsNone(decoded['profile'])
                    self.assertFalse(completed(decoded))
                    self.assertIn(row['text'][4:], decoded['summary'])
                    self.assertIs(decoded['raw'], row)

    def test_shared_session_guards_gaps_orphans_identity_conflicts_and_duplicate_reversals(self):
        for number in ('01', '38', '40'):
            with self.subTest(report=number):
                rows = split_frames(number)
                session = AircraftReportSession()
                self.assertIsNone(process(session, rows[1])['profile'])
                first = process(session, rows[0])
                repeat = process(session, dict(rows[0], timestamp=BASE - .0001))
                if first['profile']:
                    self.assertTrue(repeat['fields']['assembly']['duplicate'])
                self.assertFalse(completed(process(session, rows[2])))
                self.assertFalse(completed(process(session, rows[1])))
                for identity in ({'tail': 'NTEST2'}, {'flight': 'ZZ9999'}, {'station_id': 'OTHER'}, {'mode': 'A'}, {'timestamp': BASE - 1}):
                    session = AircraftReportSession()
                    process(session, rows[0])
                    process(session, dict(rows[1], **identity))
                    self.assertFalse(completed(process(session, rows[2])))
                session = AircraftReportSession()
                process(session, rows[0])
                conflict = dict(rows[0], text=rows[0]['text'].replace('KBOS', 'KJFK'), timestamp=BASE + 1)
                process(session, conflict)
                for row in rows[1:]:
                    self.assertFalse(completed(process(session, row)))
                later = [dict(row, timestamp=row['timestamp'] + 200) for row in rows]
                for row in later:
                    final = process(session, row)
                self.assertTrue(completed(final))

    def test_mixed_report_families_cannot_supply_continuations(self):
        session = AircraftReportSession()
        process(session, split_frames('01')[0])
        for row in split_frames('38')[1:]:
            self.assertFalse(completed(process(session, row)))
        # A separate report group or non-DF application keeps its identity.
        unrelated = {'timestamp': BASE + 20, 'tail': 'NTEST1', 'flight': 'ZZ1234', 'station_id': 'TEST',
            'mode': '2', 'msgno': 'D01B', 'label': 'H1', 'text': '#M1BPRG/TS142100,061226/DTKORD,09R,100,/PR1234'}
        self.assertEqual(process(session, unrelated)['profile'], 'fmc-prg-tags-v1')
        good = process(session, frames(body40(), group='D02', base=BASE + 25)[0])
        self.assertTrue(completed(good))

    def test_completeness_needs_valid_a_final_flag_and_schema(self):
        for body in (body01(), body38(), body40()):
            row = frames(body)[0]
            for changes in ({'end': True}, {'end': 'false'}, {'end': 0}, {'msgno': 'D01B'}, {'msgno': ''}):
                with self.subTest(report=body[:3], changes=changes):
                    self.assertFalse(decode_frame(dict(row, **changes))['fields'].get('report_complete', False))
            self.assertFalse(completed(process(AircraftReportSession(), dict(row, text=row['text'][:-10]))))

    def test_duplicate_frames_are_counted_without_reemitting_complete_reports(self):
        session = AircraftReportSession()
        output = io.StringIO()
        table = TextTable(output, 80)
        rows = split_frames('01')
        before = copy.deepcopy(rows)
        for row in rows:
            table.write(process(session, row))
            table.write(process(session, dict(row, timestamp=row['timestamp'] - .0001)))
        self.assertEqual(table.count, 6)
        self.assertEqual(output.getvalue().count('Complete derived report from parts A, B, C.'), 1)
        self.assertEqual(rows, before)


class AircraftReportCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='acars-reports-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_rows(self, name, rows):
        path = self.root / name
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def test_saved_and_simulated_live_share_all_three_decoders(self):
        rows = [*frames(body01(), group='D01'), *frames(body38(), group='D02', base=BASE + 10),
                *frames(body40(), group='D03', base=BASE + 20)]
        path = self.write_rows('authored.jsonl', rows)
        saved = subprocess.run([sys.executable, str(DISPLAY), '--color', 'never', '--width', '80', str(path)],
                               capture_output=True, text=True, timeout=10)
        producer = self.root / 'producer.py'
        producer.write_text('import pathlib,sys\nfor line in pathlib.Path(sys.argv[1]).read_text().splitlines(): print(line,flush=True)\n')
        live = subprocess.run([sys.executable, str(DISPLAY), '--color', 'never', '--width', '80', '--command',
                               sys.executable, str(producer), str(path)], capture_output=True, text=True, timeout=10)
        for result in (saved, live):
            self.assertEqual(result.returncode, 0, result.stderr)
            for text in ('Engine cruise Report 01', 'Track positions Report 38', 'Report 40',
                         'Position C6: 42.5217N 71.4131W', 'environment fields inferred', '403.9 |     399.8'):
                self.assertIn(text, result.stdout)
            self.assertIn('3 received blocks displayed', result.stdout)

    def test_new_layouts_reset_at_file_boundaries_and_invalid_lines(self):
        for number in ('01', '38', '40'):
            rows = split_frames(number)
            a = self.write_rows('a.jsonl', rows[:1])
            bc = self.write_rows('bc.jsonl', rows[1:])
            result = subprocess.run([sys.executable, str(DISPLAY), str(a), str(bc)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('Complete derived report', result.stdout)
            broken = self.root / 'bad.jsonl'
            broken.write_text(json.dumps(rows[0]) + '\nBAD JSON\n' + ''.join(json.dumps(row) + '\n' for row in rows[1:]))
            result = subprocess.run([sys.executable, str(DISPLAY), str(broken)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn('Complete derived report', result.stdout)
            self.assertIn('3 received blocks displayed; 1 invalid input lines.', result.stdout)

    def test_report01_engines_stream_before_final_block(self):
        path = self.write_rows('stream.jsonl', split_frames('01'))
        release = self.root / 'release'
        producer = self.root / 'producer.py'
        producer.write_text('''import pathlib,sys,time
rows=pathlib.Path(sys.argv[1]).read_text().splitlines()
for row in rows[:2]: print(row,flush=True)
while not pathlib.Path(sys.argv[2]).exists(): time.sleep(.01)
print(rows[2],flush=True)
''')
        child = subprocess.Popen([sys.executable, str(DISPLAY), '--color', 'never', '--width', '80', '--command',
                                  sys.executable, str(producer), str(path), str(release)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        output, deadline = b'', time.monotonic() + 5
        while b'403.9 |     399.8' not in output and time.monotonic() < deadline:
            if select.select([child.stdout], [], [], .1)[0]:
                chunk = child.stdout.read1(65536)
                if not chunk:
                    break
                output += chunk
        self.assertIn(b'Engine 1 |  Engine 2', output)
        self.assertIn(b'403.9 |     399.8', output)
        self.assertNotIn(b'Complete derived report', output)
        release.write_text('go')
        rest, error = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, error)
        self.assertEqual((output + rest).count(b'Complete derived report from parts A, B, C.'), 1)


if __name__ == '__main__':
    unittest.main()
