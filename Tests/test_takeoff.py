"""Authored IAE Report04 fixtures; all receiver input is saved or simulated."""
import copy
from datetime import datetime, timezone
import io
import json
import os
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
from acars_takeoff import PREFIX, Report04Session

DISPLAY = ROOT / 'Scripts/show-messages.py'
BASE = datetime(2026, 11, 3, 14, 21, tzinfo=timezone.utc).timestamp()


def authored_body(tail='NTEST1'):
    sections = (
        'CC%s,NOV03,142030,KBOS,KORD,1234' % tail,
        'C105,12345,4000,11,0010,0,0100,11,X',
        'CE0123,00321,185,280,1500,250,I62024',
        'EC011234,01234,00123,D3', 'EE015678,02345,00234,D3',
        'N101,00,00,00,00,00,00,01,5500,5495',
        'N201,00,00,00,00,00,00,01,5400,5395',
        'S11420,5500,0870,0910,1000,1590,1425',
        'S21430,5400,0880,0920,1001,1590,1425',
        'T13000,4000,025,15000,0100,21000',
        'T23100,4100,026,15100,0101,21100',
        'V103D01,00408,08000,220,090,0150,1,1',
        'V203D01,00408,08000,221,091,0151,1,1',
        'V3010,001,150,080,3500,0', 'V4011,002,151,081,3501,0',
    )
    return PREFIX + '/'.join(sections) + '/'


def frames(body=None, cuts='normal', tail='NTEST1', base=BASE):
    body = authored_body(tail) if body is None else body
    if cuts == 'normal':
        cuts = (body.index('/N2') - 2, body.index('/V2') - 5)
    boundaries = (0, *cuts, len(body))
    result = []
    for index, (left, right) in enumerate(zip(boundaries, boundaries[1:])):
        row = {'timestamp': base + index * 5, 'station_id': 'TEST', 'mode': '2',
               'tail': tail, 'flight': 'ZZ1234', 'label': 'H1',
               'msgno': 'D01' + chr(ord('A') + index),
               'block_id': str((7 + index * 3) % 10), 'text': '#DFB' + body[left:right]}
        if index < len(boundaries) - 2:
            row['end'] = True
        result.append(row)
    return result


def process(session, row, number=1):
    return session.process(decode_frame(row), 'synthetic:%d' % number)


def complete(decoded):
    return decoded['fields'].get('assembly', {}).get('complete', False) and not decoded['fields']['assembly'].get('duplicate')


class TakeoffTests(unittest.TestCase):
    def test_single_frame_has_matched_scaled_fields_and_human_labels(self):
        row = frames(cuts=())[0]
        original = copy.deepcopy(row)
        decoded = process(Report04Session(), row)
        fields = decoded['fields']
        self.assertEqual(decoded['profile'], 'a321-iae-report04-v1')
        self.assertTrue(complete(decoded))
        self.assertEqual(fields['report_time']['utc'], '2026-11-03T14:20:30+00:00')
        self.assertEqual(fields['total_air_temperature_c'], 12.3)
        self.assertEqual(fields['pressure_altitude_ft'], 321)
        self.assertEqual(fields['calibrated_airspeed_kt'], 185)
        self.assertEqual(fields['mach'], .280)
        self.assertEqual(fields['cg_percent'], 25.0)
        self.assertEqual(fields['gross_weight_raw'], '1500')
        self.assertEqual(fields['engines']['1'], {
            'epr_actual': 1.420, 'epr_command': 1.425, 'epr_limit': 1.590,
            'egt_c': 550.0, 'n1_percent': 87.0, 'n2_percent': 91.0, 'fuel_flow_raw': '1000'})
        self.assertNotIn('gross_weight_lb', fields)
        self.assertTrue(any('only with U.S. scaling' in note for note in decoded['notes']))
        self.assertTrue(any('8442116#page=26' in note for note in decoded['notes']))
        output = io.StringIO()
        TextTable(output, 80, details=True, color='always').write(decoded)
        self.assertIn('Air temp (total) +12.3 C; pressure altitude 321 ft', output.getvalue())
        self.assertIn('Calibrated airspeed 185 kt', output.getvalue())
        self.assertIn('Engine 1 pressure ratio: actual 1.420; commanded 1.425; limit 1.590', output.getvalue())
        self.assertIn('Exhaust temp 550.0 C; fan (N1) 87.0%; core (N2) 91.0%', output.getvalue())
        self.assertNotIn(RED, output.getvalue())
        self.assertEqual(row, original)
        self.assertIs(decoded['raw'], row)

    def test_three_parts_emit_safe_fields_immediately_then_one_complete_report(self):
        session = Report04Session()
        rows = frames()
        original = copy.deepcopy(rows)
        a, b, c = [process(session, row, number) for number, row in enumerate(rows, 1)]
        self.assertFalse(complete(a))
        self.assertFalse(complete(b))
        self.assertTrue(complete(c))
        self.assertEqual(a['fields']['engines'], {})
        self.assertIn('waiting for B', a['display_lines'][0])
        self.assertIn('Engine 1 pressure ratio', '\n'.join(b['display_lines']))
        self.assertIn('Engine 2 pressure ratio', '\n'.join(b['display_lines']))
        self.assertNotIn('Reported ', '\n'.join(b['display_lines']))
        self.assertEqual(c['fields']['assembly']['parts'], ['A', 'B', 'C'])
        sources = c['fields']['assembly']['source_frames']
        self.assertEqual([item['text'] for item in sources], [row['text'] for row in rows])
        self.assertEqual([item['source'] for item in sources], ['synthetic:1', 'synthetic:2', 'synthetic:3'])
        output = io.StringIO()
        table = TextTable(output, 80, details=True, color='never')
        for decoded in (a, b, c):
            table.write(decoded)
        self.assertEqual(table.count, 3)
        self.assertEqual(output.getvalue().count('Complete derived report from parts A, B, C.'), 3)  # display, Frame, Fields
        c_output = io.StringIO()
        TextTable(c_output, 80, details=True, color='never').write(c)
        self.assertNotIn('earlier parts not verified', c_output.getvalue())
        self.assertEqual(rows, original)

    def test_every_two_part_boundary_including_crossed_tags_and_numbers(self):
        body = authored_body()
        for cut in range(1, len(body)):
            with self.subTest(cut=cut):
                session = Report04Session()
                rows = frames(body, cuts=(cut,))
                process(session, rows[0])
                final = process(session, rows[1])
                self.assertTrue(complete(final))
                self.assertEqual(final['fields']['engines']['2']['epr_actual'], 1.430)

    def test_missing_late_and_orphan_parts_stay_incomplete_and_visible(self):
        rows = frames()
        self.assertIsNone(process(Report04Session(), rows[1])['profile'])
        self.assertIsNone(process(Report04Session(), rows[2])['profile'])
        session = Report04Session()
        process(session, rows[0])
        missing = process(session, rows[2])
        self.assertFalse(complete(missing))
        output = io.StringIO()
        TextTable(output, 80, color='never').write(missing)
        self.assertIn('Missing B before C; report incomplete.', output.getvalue())
        self.assertIn(rows[2]['text'][4:20], output.getvalue())
        late = process(session, dict(rows[1], timestamp=BASE + 15))
        self.assertFalse(complete(late))

    def test_duplicates_remain_frames_but_do_not_append_or_complete_twice(self):
        session, output = Report04Session(), io.StringIO()
        table = TextTable(output, 80, color='never')
        for row in frames():
            table.write(process(session, row))
            repeated = process(session, dict(row, timestamp=row['timestamp'] + 1))
            self.assertTrue(repeated['fields']['assembly']['duplicate'])
            table.write(repeated)
        self.assertEqual(table.count, 6)
        self.assertEqual(output.getvalue().count('Complete derived report from parts A, B, C.'), 1)

    def test_interleaved_aircraft_and_radio_block_jumps_are_supported(self):
        session = Report04Session()
        first, second = frames(), frames(tail='NTEST2', base=BASE + 1)
        finals = []
        for a, b in zip(first, second):
            finals.extend((process(session, a), process(session, b)))
        self.assertTrue(complete(finals[-2]))
        self.assertTrue(complete(finals[-1]))
        self.assertEqual(finals[-2]['fields']['registration'], 'NTEST1')
        self.assertEqual(finals[-1]['fields']['registration'], 'NTEST2')
        self.assertEqual([frame['block_id'] for frame in finals[-1]['fields']['assembly']['source_frames']], ['7', '0', '3'])

    def test_identity_and_reception_order_do_not_mix_groups(self):
        for changes in ({'flight': 'ZZ9999'}, {'station_id': 'OTHER'}, {'mode': 'A'},
                        {'timestamp': BASE - 1}, {'timestamp': None}):
            with self.subTest(changes=changes):
                session, rows = Report04Session(), frames()
                process(session, rows[0])
                process(session, dict(rows[1], **changes))
                self.assertFalse(complete(process(session, rows[2])))

    def test_conflicts_and_fast_number_reuse_are_quarantined_then_expire(self):
        session, rows = Report04Session(), frames()
        process(session, rows[0])
        changed = frames(authored_body().replace('1500,250', '1501,250'), base=BASE + 30)
        conflicting = process(session, changed[0])
        self.assertIn('Conflicting/reused part', '\n'.join(conflicting['display_lines']))
        self.assertNotIn('/complete]', conflicting['summary'])
        for row in changed[1:]:
            self.assertFalse(complete(process(session, row)))
        later = frames(authored_body().replace('1500,250', '1501,250'), base=BASE + 200)
        for row in later:
            decoded = process(session, row)
        self.assertTrue(complete(decoded))
        self.assertEqual(decoded['fields']['gross_weight_raw'], '1501')
        session = Report04Session()
        process(session, rows[0])
        full_conflict = frames(authored_body().replace('1500,250', '1501,250'), cuts=(), base=BASE + 20)[0]
        conflicted = process(session, full_conflict)
        self.assertFalse(conflicted['fields']['report_complete'])
        self.assertNotIn('/complete]', conflicted['summary'])

    def test_unmatched_aircraft_engines_schemas_and_tail_mismatch_stay_raw(self):
        body = authored_body()
        for changed in (body.replace('A32104', 'A32004'), body.replace('A32104', 'A31904'),
                        body.replace('I62024', 'C62024'), body.replace('I62024', 'I99999'),
                        body.replace('/S2', '/S1'), body.replace('1420,5500', '0420,5500'),
                        body.replace('CCNTEST1', 'CCNOTHER')):
            with self.subTest(changed=changed[:50]):
                row = frames(changed, cuts=())[0]
                decoded = process(Report04Session(), row)
                self.assertFalse(complete(decoded))
                self.assertNotEqual(decoded.get('fields', {}).get('report_complete'), True)

    def test_complete_claim_requires_a_final_a_or_a_validated_complete_chain(self):
        row = frames(cuts=())[0]
        for change in ({'end': True}, {'end': 'false'}, {'end': 0}, {'msgno': 'D01B'}, {'msgno': ''}):
            with self.subTest(change=change):
                decoded = decode_frame(dict(row, **change))
                self.assertFalse(decoded['fields'].get('report_complete', False))
        malformed = dict(row, text=row['text'][:-20])
        self.assertFalse(process(Report04Session(), malformed)['fields'].get('report_complete', False))

    def test_unrelated_matched_report_is_not_relabelled_on_a_number_conflict(self):
        session = Report04Session()
        process(session, frames()[0])
        # A matched FMC report in a different namespace stays independent.
        fmc = {'label': 'H1', 'tail': 'NTEST1', 'flight': 'ZZ1234', 'station_id': 'TEST', 'mode': '2',
               'msgno': 'D01A', 'timestamp': BASE + 1,
               'text': '#M1BPRG/TS142100,031126/DTKORD,09R,100,/PR1234'}
        decoded = process(session, fmc)
        self.assertEqual(decoded['profile'], 'fmc-prg-tags-v1')
        reference = [json.loads(line) for line in (ROOT / 'docs/acars_20261012.reference.jsonl').read_bytes().splitlines()]
        track = dict(frames()[0], text=reference[276]['text'], timestamp=BASE + 2)
        decoded = process(session, track)
        self.assertEqual(decoded['profile'], 'trp-widebody70-v1')
        self.assertNotIn('Previous Report04', '\n'.join(decoded['display_lines']))

    def test_age_capacity_and_size_limits_bound_state(self):
        session = Report04Session(max_age=10)
        rows = frames()
        process(session, rows[0])
        self.assertFalse(complete(process(session, dict(rows[1], timestamp=BASE + 11))))
        self.assertEqual(len(session.groups), 0)
        session = Report04Session(max_groups=2)
        for index in range(3):
            process(session, frames(tail='NTEST%d' % index)[0])
        self.assertEqual(len(session.groups), 2)
        session = Report04Session(max_bytes=len(rows[0]['text']) - 3)
        process(session, rows[0])
        oversized = process(session, rows[1])
        self.assertFalse(complete(oversized))
        self.assertTrue(any('size limit' in note for note in oversized['notes']))


class TakeoffCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='acars-takeoff-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_display(self, *paths):
        return subprocess.run([sys.executable, str(DISPLAY), '--color', 'never', *map(str, paths)],
                              capture_output=True, text=True, timeout=15)

    def write_rows(self, name, rows):
        path = self.root / name
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    def test_file_boundaries_and_invalid_lines_do_not_join_reports(self):
        rows = frames()
        a = self.write_rows('a.jsonl', rows[:1])
        bc = self.write_rows('b.jsonl', rows[1:])
        result = self.run_display(a, bc)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('Complete derived report', result.stdout)
        path = self.root / 'broken.jsonl'
        path.write_text(json.dumps(rows[0]) + '\nBAD JSON\n' + ''.join(json.dumps(row) + '\n' for row in rows[1:]))
        result = self.run_display(path)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('Complete derived report', result.stdout)
        self.assertIn('3 received blocks displayed; 1 invalid input lines.', result.stdout)

    def test_surrogates_do_not_drop_valid_json_frames(self):
        rows = frames()
        rows[1]['text'] += '\ud800'
        path = self.write_rows('surrogate.jsonl', rows)
        result = self.run_display(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(r'\ud800', result.stdout)
        self.assertIn('3 received blocks displayed; 0 invalid input lines.', result.stdout)
        self.assertNotIn('Complete derived report', result.stdout)

    def test_simulated_live_stream_prints_engines_before_final_part(self):
        input_path = self.write_rows('simulated.jsonl', frames())
        release = self.root / 'release'
        script = self.root / 'producer.py'
        script.write_text('''import sys,time
from pathlib import Path
rows=Path(sys.argv[1]).read_text().splitlines()
for row in rows[:2]: print(row,flush=True)
while not Path(sys.argv[2]).exists(): time.sleep(.01)
print(rows[2],flush=True)
''')
        process = subprocess.Popen([sys.executable, str(DISPLAY), '--color', 'never', '--command',
                                    sys.executable, str(script), str(input_path), str(release)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        output, deadline = b'', time.monotonic() + 5
        while b'Engine 2 pressure ratio' not in output and time.monotonic() < deadline:
            if select.select([process.stdout], [], [], .1)[0]:
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk: break
                output += chunk
        self.assertIn(b'Engine 2 pressure ratio', output)
        self.assertNotIn(b'Complete derived report', output)
        release.write_text('go')
        rest, error = process.communicate(timeout=10)
        output += rest
        self.assertEqual(process.returncode, 0, error)
        self.assertEqual(output.count(b'Complete derived report from parts A, B, C.'), 1)
        self.assertIn(b'3 received blocks displayed', output)


if __name__ == '__main__':
    unittest.main()
