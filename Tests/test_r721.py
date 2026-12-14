"""Authored R721 fixtures; tests never open the receiver or received logs."""
import copy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import TextTable, decode_frame
from acars_r721 import PROFILE
from vdl2_messages import decode_vdl2


BASE = datetime(2026, 12, 14, 19, 10, 12, tzinfo=timezone.utc).timestamp()


def authored_body(tail='N9001J'):
    static = (-20.0, -19.5, -20.2, -19.8)
    mach = (.5, .501, .499, .502)
    total = [(temperature + 273.15) * (1 + .2 * speed ** 2) - 273.15
             for temperature, speed in zip(static, mach)]
    values = ['30.0', '30.1', '123456', '123455', '42.5000', '42.5001', '-71.5000', '-71.5001',
              '300.0', '300.1', '100.00', '100.01', '40', '41', '-150.0', '-150.1',
              '40.0', '40.1', '12000', '', '', '10000', '10001',
              *('%.3f' % value for value in total), *('%.3f' % value for value in static),
              '12001', '', '110.0000', '110.0010', '110.0020', '12500.0', '12501.0', '11999', '11998',
              *('%.5f' % value for value in mach)]
    return ('R721V0201,180302,, %s,5318410-07,900111,900112,00123,KBOS,KORD,'
            '19:10:04,2026:12:14,JBU9999 ,000010,010203,/O,' % tail) + ','.join(values) + ',:'


def frame(body=None, **changes):
    row = {'timestamp': BASE, 'station_id': 'AUTHORED', 'mode': '2', 'tail': 'N9001J',
           'flight': 'B69999', 'label': 'H1', 'msgno': '838A', 'block_id': '1',
           'text': '#T8B' + (authored_body() if body is None else body), 'end': False}
    row.update(changes)
    return row


def replace_value(body, index, token):
    header, payload = body.split('/O,')
    values = payload.split(',')
    values[index] = token
    return header + '/O,' + ','.join(values)


def native(row, **changes):
    acars = {'err': False, 'crc_ok': True, 'more': row.get('end', False), 'mode': '2',
             'label': row['label'], 'reg': '.' + row['tail'], 'flight': row['flight'],
             'msg_num': row['msgno'][:-1], 'msg_num_seq': row['msgno'][-1], 'blk_id': '1',
             'sublabel': 'T8', 'msg_text': row['text'][4:], 'reassembly': 'skipped'}
    acars.update(changes)
    return {'vdl2': {'t': {'sec': int(row['timestamp']), 'usec': 0}, 'freq': 136975000,
                     'station': 'AUTHORED', 'avlc': {
                         'src': {'addr': 'A00001', 'type': 'Aircraft'},
                         'dst': {'addr': '100001', 'type': 'Ground station'}, 'acars': acars}}}


class R721Tests(unittest.TestCase):
    def test_complete_exact_variant_preserves_raw_and_qualifies_every_inference(self):
        row = frame()
        before = copy.deepcopy(row)
        decoded = decode_frame(row)
        self.assertEqual(decoded['profile'], PROFILE)
        self.assertEqual(decoded['summary'], 'A220 R721V0201 (inferred)')
        self.assertEqual(decoded['meaning'], 'A220 (inferred)')
        fields = decoded['fields']
        self.assertTrue(fields['report_complete'])
        self.assertEqual(fields['registration'], 'N9001J')
        self.assertEqual(fields['header_flight'], 'JBU9999')
        self.assertEqual((fields['departure'], fields['destination']), ('KBOS', 'KORD'))
        self.assertEqual(fields['field_confidence'], 'inferred')
        self.assertEqual(fields['report_time']['utc'], '2026-12-14T19:10:04+00:00')
        self.assertFalse(fields['report_time']['date_inferred'])
        self.assertEqual(fields['report_time']['timezone_confidence'], 'inferred')
        self.assertIn('14:10:04 EST', fields['report_time']['display'])
        self.assertIn('2026-12-14 19:10:04Z', fields['report_time']['display'])
        self.assertEqual(fields['positions'][0]['latitude'], 42.5)
        self.assertEqual(fields['positions'][1]['longitude'], -71.5001)
        self.assertEqual(fields['positions'][1]['payload_indices'], [5, 7])
        self.assertTrue(all(pair['field_confidence'] == 'inferred' for pair in fields['positions']))
        self.assertEqual(len(fields['payload_fields_raw']), 44)
        self.assertEqual(fields['payload_fields_raw'][2], '123456')
        self.assertEqual(fields['payload_fields_raw'][19:21], ['', ''])
        self.assertEqual([item['raw'] for item in fields['inferred_engine_ids']], ['900111', '900112'])
        self.assertTrue(all(item['engine_assignment'] is None for item in fields['inferred_engine_ids']))
        self.assertEqual(len(fields['air_data_channels']), 4)
        for number, channel in enumerate(fields['air_data_channels']):
            self.assertEqual(channel['field_confidence'], 'inferred')
            self.assertEqual(channel['payload_indices']['candidate_mach'], 40 + number)
        self.assertEqual(fields['air_data_channels'][0]['candidate_mach'], .5)
        self.assertEqual(fields['air_data_channels'][0]['candidate_static_air_temperature_c'], -20)
        self.assertTrue(fields['air_data_cross_check']['passed'])
        self.assertLess(fields['air_data_cross_check']['maximum_absolute_residual_c'], .001)
        self.assertEqual(row, before)
        self.assertIs(decoded['raw'], row)
        serialized = json.dumps(fields)
        for forbidden in ('altitude_ft', 'airspeed_kt', 'egt_c', 'n1_percent', 'n2_percent', 'fuel_flow_lb'):
            self.assertNotIn(forbidden, serialized)

    def test_narrow_and_wide_ascii_show_candidates_side_by_side(self):
        decoded = decode_frame(frame())
        for width in (60, 80, 120, 220):
            with self.subTest(width=width):
                stream = io.StringIO()
                TextTable(stream, width, color='never').write(decoded)
                output = stream.getvalue()
                self.assertIn('Inferred approximate position', output)
                self.assertIn('900111 | ID field 2: 900112', output)
                self.assertTrue(any(all('Ch%d' % number in line for number in range(1, 5))
                                    for line in output.splitlines()))
                self.assertTrue(any('0.50000' in line and '0.50200' in line for line in output.splitlines()))
                self.assertIn('Recorded', output)
                self.assertIn('EST', output)
                self.assertIn('19:10:04Z', output)
                self.assertTrue(output.isascii())
                self.assertTrue(all(len(line) <= width for line in output.splitlines()))
                self.assertNotIn('123456', output)
                self.assertNotIn('12500.0', output)
        stream = io.StringIO()
        TextTable(stream, 220, details=True, color='never').write(decoded)
        self.assertIn('"payload_fields_raw"', stream.getvalue())
        self.assertIn('"field_confidence": "inferred"', stream.getvalue())
        self.assertIn('"candidate_mach": 0.5', stream.getvalue())
        self.assertIn('"engine_assignment": null', stream.getvalue())
        self.assertIn('"assumed_timezone": "UTC"', stream.getvalue())
        self.assertIn('not proof', stream.getvalue())

    def test_format_version_header_and_full_length_are_required(self):
        body = authored_body()
        invalid = [body.replace('R721V0201', 'R721V0202'), body.replace('180302', '180303'),
                   body.replace('5318410-07', '5318410-08'), body.replace('000010', '000011'),
                   body.replace('JBU9999 ', 'JBU9999'), body.replace(',/O,', ',/P,'),
                   body.replace(',/O,', ',unexpected,/O,'), body.replace('/O,', '/O,/O,'),
                   body[:-1], body + '/', body + '\n', body[:-3] + ',:',
                   replace_value(body, 2, '12345'), replace_value(body, 19, '0'),
                   replace_value(body, 20, '0'), replace_value(body, 31, ''),
                   replace_value(body, 32, '12002'), replace_value(body, 33, '110.000'),
                   replace_value(body, 40, 'NaN'), replace_value(body, 40, '0.5000'),
                   replace_value(body, 40, '1e-1'), replace_value(body, 23, '+1.000')]
        for candidate in invalid:
            with self.subTest(candidate=candidate):
                row = frame(candidate)
                decoded = decode_frame(row)
                self.assertIsNone(decoded['profile'])
                self.assertIn(candidate, decoded['summary'])
                self.assertIs(decoded['raw'], row)

    def test_label_sublabel_tail_and_final_frame_are_required(self):
        for changes in ({'label': '15'}, {'text': '#T9B' + authored_body()},
                        {'tail': 'N9002J'}, {'tail': ''}, {'end': True}, {'end': 'false'}):
            with self.subTest(changes=changes):
                self.assertIsNone(decode_frame(frame(**changes))['profile'])

    def test_invalid_explicit_recorded_dates_and_times_stay_generic(self):
        body = authored_body()
        for old, new in [('2026:12:14', '2026:02:30'), ('2026:12:14', '2026:13:14'),
                         ('2026:12:14', '2026:00:14'), ('19:10:04', '24:10:04'),
                         ('19:10:04', '19:60:04'), ('19:10:04', '19:10:60')]:
            with self.subTest(new=new):
                self.assertIsNone(decode_frame(frame(body.replace(old, new)))['profile'])

    def test_recorded_date_is_independent_of_reception_and_converts_dst(self):
        for received in (None, BASE + 86400, -62135596800, 253402214400):
            with self.subTest(received=received):
                decoded = decode_frame(frame(timestamp=received))
                self.assertEqual(decoded['fields']['report_time']['utc'], '2026-12-14T19:10:04+00:00')
        body = authored_body().replace('2026:12:14', '2026:07:14')
        decoded = decode_frame(frame(body))
        self.assertIn('15:10:04 EDT', decoded['fields']['report_time']['display'])

    def test_position_pair_and_four_channel_relation_plausibility_are_required(self):
        body = authored_body()
        for index, value in ((4, '90.0001'), (6, '-180.0001'), (5, '43.5000'),
                             (7, '-72.5000'), (23, '90.000'), (27, '-99.000'),
                             (40, '1.50000'), (43, '0.90000')):
            with self.subTest(index=index, value=value):
                self.assertIsNone(decode_frame(frame(replace_value(body, index, value)))['profile'])
        # The alternative observed missing-value position retains the same layout.
        body = replace_value(replace_value(body, 31, ''), 32, '12002')
        self.assertEqual(decode_frame(frame(body))['profile'], PROFILE)

    def test_native_shared_path_and_explicit_crc_failure_preserve_original(self):
        record = native(frame())
        before = copy.deepcopy(record)
        decoded = decode_vdl2(record)
        self.assertEqual(decoded['profile'], PROFILE)
        self.assertTrue(decoded['payload_interpretation_allowed'])
        self.assertIs(decoded['original_raw'], record)
        self.assertEqual(record, before)
        record = native(frame(), crc_ok=False)
        decoded = decode_vdl2(record)
        self.assertIsNone(decoded['profile'])
        self.assertFalse(decoded['payload_interpretation_allowed'])
        self.assertIn(authored_body(), decoded['summary'])
        self.assertTrue(any('CRC check failed' in line for line in decoded['display_lines']))
        self.assertIs(decoded['original_raw'], record)
        # An untrusted native child must not replace the preserved payload view.
        record['vdl2']['avlc']['acars']['cpdlc'] = {'choice_label': 'UNTRUSTED CPDLC'}
        decoded = decode_vdl2(record)
        self.assertIsNone(decoded['profile'])
        self.assertIn(authored_body(), decoded['summary'])
        self.assertNotIn('UNTRUSTED CPDLC', decoded['summary'])


if __name__ == '__main__':
    unittest.main()
