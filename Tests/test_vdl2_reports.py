"""Shared report views through saved native input and an owned fake producer."""
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from test_cruise import BASE, body001, body002, frames
from test_r721 import authored_body, frame as r721_frame
from test_vdl2 import native_frame


ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT / 'Scripts/show-vdl2.py'


def native_report(row):
    """Wrap authored ACARS in native JSON, retaining opaque nested fields."""
    instant = row['timestamp']
    native = native_frame(timestamp=math.floor(instant))
    node = native['vdl2']
    node['t']['usec'] = round((instant - math.floor(instant)) * 1000000)
    node['station'] = row.get('station_id', 'TEST')
    node['avlc']['raw_frame'] = '01027e00ff03'
    node['avlc']['test_opaque'] = {'bytes': [0, 255], 'nested': {'value': 'unaltered'}}
    text = row['text']
    assert text.startswith(('#DFB', '#T8B'))
    node['avlc']['acars'].update(
        reg='.' + row['tail'], mode=row.get('mode', '2'),
        label=row.get('label', 'H1'), blk_id=row.get('block_id', '0'),
        flight=row.get('flight', 'ZZ1234'), msg_num=row['msgno'][:-1],
        msg_num_seq=row['msgno'][-1], sublabel=text[1:3],
        msg_text=text[4:], more=row.get('end', False), reassembly='unknown')
    return native


def authored_native_reports():
    first, second = body001(), body002()
    rows = [*frames(first, (len(first) // 2,), group='D11'),
            *frames(second, (len(second) // 3, len(second) * 2 // 3),
                    group='D12', base=BASE + 20)]
    # Simultaneous-channel retransmissions remain rows, without a second report.
    rows.append(dict(rows[-1], timestamp=rows[-1]['timestamp'] - .0001))
    rows.append(r721_frame(authored_body(), timestamp=BASE + 40))
    return [native_report(row) for row in rows]


class NativeReportCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='vdl2-reports-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'logged'
        self.producer = self.root / 'producer.py'
        self.producer.write_text('import pathlib,sys\n'
                                 'sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes())\n'
                                 'sys.stdout.buffer.flush()\n')

    def run_display(self, *args):
        return subprocess.run([sys.executable, str(DISPLAY), '--color', 'never',
                               '--data-dir', str(self.data), *map(str, args)],
                              capture_output=True, text=True, timeout=12)

    def write_native(self, rows, name='authored.jsonl'):
        path = self.root / name
        # Keep formatting and CRLF deliberately different from detail rendering.
        data = b''.join(json.dumps(row, separators=(', ', ': ')).encode() + b'\r\n'
                        for row in rows)
        path.write_bytes(data)
        return path, data

    def run_live(self, path, *args):
        return self.run_display(*args, '--command', sys.executable, self.producer, path)

    def report_rows(self, output):
        lines = output.splitlines()
        start = next(index for index, line in enumerate(lines)
                     if re.match(r'^[0-9]{2}:[0-9]{2}:[0-9]{2} \| ', line))
        end = next(index for index in range(start, len(lines))
                   if re.match(r'^(?:[0-9]+ received blocks|VDL2:)', lines[index]))
        return '\n'.join(lines[start:end])

    def test_saved_and_owned_live_show_identical_report_rows_and_preserve_native_bytes(self):
        rows = authored_native_reports()
        path, data = self.write_native(rows)
        saved = self.run_display('--width', '80', '--input', path)
        self.assertFalse(self.data.exists())
        live = self.run_live(path, '--width', '80')
        for result in (saved, live):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('REP001 engine cruise', result.stdout)
            self.assertIn('REP002 cruise performance', result.stdout)
            self.assertIn('A220 R721V0201 (inferred)', result.stdout)
            self.assertIn('7 ACARS displayed; 0 link-only frames hidden', result.stdout)
            self.assertEqual(result.stdout.count('Complete derived report from parts A, B.'), 1)
            self.assertEqual(result.stdout.count('Complete derived report from parts A, B, C.'), 1)
            self.assertIn('Duplicate part C; original frame retained.', result.stdout)
            self.assertTrue(any('Engine 1' in line and 'Engine 2' in line
                                for line in result.stdout.splitlines()))
            for label, left, right in (('Serial (ESN)', '700001', '700002'),
                                       ('Hours (EHRS)', '1234', '2345'),
                                       ('Cycles (ECYC)', '567', '678')):
                self.assertTrue(any(label in line and left in line and right in line
                                    for line in result.stdout.splitlines()))
            self.assertIn('CE total air temp -25.0 C; pressure alt 35000 ft', result.stdout)
            self.assertIn('CN total air temp -25.1 C; pressure alt 35001 ft', result.stdout)
            self.assertIn('Inferred air data; channels are not engine assignments.', result.stdout)
        self.assertEqual(self.report_rows(saved.stdout), self.report_rows(live.stdout))
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(b''.join(member.read_bytes() for member in sorted(self.data.glob('*.jsonl'))), data)

    def test_details_keep_each_original_nested_frame_and_engine_identity(self):
        rows = authored_native_reports()
        path, data = self.write_native(rows)
        for mode, result in (('saved', self.run_display('--width', '220', '--details', '--input', path)),
                             ('live', self.run_live(path, '--width', '220', '--details'))):
            self.assertEqual(result.returncode, 0, result.stderr)
            raw = [json.loads(line.removeprefix('  Raw: '))
                   for line in result.stdout.splitlines() if line.startswith('  Raw: ')]
            self.assertEqual(raw, rows)
            fields = [json.loads(line.removeprefix('  Fields: '))
                      for line in result.stdout.splitlines() if line.startswith('  Fields: ')]
            complete = [field for field in fields
                        if field.get('assembly', {}).get('complete')
                        and not field['assembly'].get('duplicate')]
            self.assertEqual([field['assembly']['parts'] for field in complete],
                             [['A', 'B'], ['A', 'B', 'C']])
            for field in complete:
                for number in ('1', '2'):
                    self.assertTrue(field['engines'][number]['serial'])
                    self.assertIsInstance(field['engines'][number]['hours'], int)
                    self.assertIsInstance(field['engines'][number]['cycles'], int)
                sources = field['assembly']['source_frames']
                self.assertEqual(''.join(source['text'][4:] for source in sources),
                                 body001() if len(sources) == 2 else body002())
                first = 1 if len(sources) == 2 else 3
                self.assertEqual([source['source'] for source in sources],
                                 ['%s:%d' % (path, line) for line in range(first, first + len(sources))]
                                 if mode == 'saved' else ['decoder stdout'] * len(sources))
            self.assertNotIn('cn_environment', complete[0])
            self.assertEqual(complete[1]['cn_environment']['mach'], .781)
            self.assertIn('"field_confidence": "inferred"', result.stdout)
        self.assertEqual(path.read_bytes(), data)

    def test_crc_failed_payloads_remain_visible_without_report_interpretation_or_assembly(self):
        rows = [native_report(frames(body001(), group='D21')[0]),
                native_report(r721_frame(authored_body(), timestamp=BASE + 10))]
        for row in rows:
            row['vdl2']['avlc']['acars']['crc_ok'] = False
        path, data = self.write_native(rows)
        for result in (self.run_display('--width', '220', '--details', '--input', path),
                       self.run_live(path, '--width', '220', '--details')):
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count('  Profile: unmatched'), 2)
            self.assertEqual(result.stdout.count('  Note: Native ACARS CRC check failed'), 2)
            self.assertNotIn('Complete derived report', result.stdout)
            raw = [json.loads(line.removeprefix('  Raw: '))
                   for line in result.stdout.splitlines() if line.startswith('  Raw: ')]
            self.assertEqual(raw, rows)
        self.assertEqual(path.read_bytes(), data)


if __name__ == '__main__':
    unittest.main()
