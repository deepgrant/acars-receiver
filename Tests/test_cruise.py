"""Authored A321 REP001/REP002 reports; tests never open receiver hardware."""
import copy
from datetime import datetime, timezone
import io
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import TextTable, decode_frame
from acars_reports import AircraftReportSession

BASE = datetime(2026, 12, 14, 18, 2, tzinfo=timezone.utc).timestamp()


def body001(tail='NTEST1', software='W52071'):
    return _body('001', tail, software)


def body002(tail='NTEST1', software='W52071'):
    return _body('002', tail, software)


def _body(number, tail, software):
    sections = ['CC%s,DEC14,180000,KBOS,KJFK,1234' % tail, 'C0SW012345670001',
                'C106,12345,5000,11,0010,0,0100,11,X', 'CEN250,35000,270,780,1500,250,' + software]
    if number == '002':
        sections.append('CNN251,35001,271,781,1501,251')
    sections.extend([
        'C21020420-2-121', 'C31234567', 'C45321231-23', 'C55321160-07',
        'C61020420-3-121', 'C73PXAT12345', 'C85321231-23', 'C95321160-07',
        'EC700001,01234,00567,001,780,01234', 'EE700002,02345,00678,002,781,02345',
        'F1' + ('03,' if number == '001' else '03,14,') + 'N250,35000,780,270',
        'G108000,09000,08001,08002,09001,09002', 'H108003,09003,08004,08005,09004,09005',
        'I107000,0100,0200,0300,04000,05000', 'J107001,0101,0201,0301,04001,05001',
        'K1001,01000,0200,0300,0400,05000,0600', 'L1N01,01001,0201,0301,0401,05001,0601',
        'M10001,0002,0003,0004,0005,0006,00007', 'N10002,0003,0004,0005,0006,0007,00008',
        'O1001,002,0003,00004,005,N250,0006', 'P1002,003,0004,00005,006,N251,0007',
        'Q10001,0002,0003,0004,0005,0006,0007', 'R10002,0003,0004,0005,0006,0007,0008',
        'S100001,00002,00003,00004,0005,0006', 'T100002,00003,00004,00005,0006,0007',
        'U100001,00002,0003,0004,00005,0006', 'V100002,00003,0004,0005,00006,0007',
        'W100001,00002,000003,00004,005,00006', 'X100002,00003,000004,00005,006,00007',
        'Y1N250,0001,0002,0003,0004,0005,006', 'Z1N251,0002,0003,0004,0005,0006,007',
        '1F0001,0002,N250,0003,00004,0005', '1G0002,0003,N251,0004,00005,0006',
        '1HN250,0001,0002,0003,004,N0005,0006', '1IN251,0002,0003,0004,005,N0006,0007',
        '1JN250,001,0002,0003,0004,0005,006', '1KN251,002,0003,0004,0005,0006,007',
        '1L00001,00002,00003,0004,0005,' + ('0006' if number == '001' else '00006'),
        '1M00002,00003,00004,0005,0006,' + ('0007' if number == '001' else '00007'),
    ])
    for tag in ('1R', '1S', '1T', '1U', '1V', '1W', '1X', '1Y', '1Z'):
        sections.append(tag + '00001,00002,0000A,0000B,XXXXX,00003')
    final = '1' if number == '001' else '2'
    for tag in ('A', 'B', 'C'):
        sections.append(final + tag + '00001,00002,0000A,0000B,XXXXX,00003')
    for tag in ('D', 'E'):
        sections.append(final + tag + '0000A,-----,-----,-----,XXXXX' + (',0001' if number == '002' else ''))
    if number == '002':
        sections.extend(['2F0900,N4000,120,0200,00001,N001,N002',
                         '2G0901,N4001,121,0201,N0002,N002,N003'])
    return 'A321,123456,1,1,TB000000/REP%s,64,01,4/' % number + '/'.join(sections) + '/:'


def frames(body, cuts=(), tail='NTEST1', group='D01', base=BASE):
    boundaries = (0, *cuts, len(body))
    result = []
    for index, (left, right) in enumerate(zip(boundaries, boundaries[1:])):
        frame = {'timestamp': base + index * 3, 'station_id': 'TEST', 'mode': '2',
                 'tail': tail, 'flight': 'ZZ1234', 'label': 'H1', 'block_id': str(index % 10),
                 'msgno': group + chr(ord('A') + index), 'text': '#DFB' + body[left:right]}
        if index + 1 < len(boundaries) - 1:
            frame['end'] = True
        result.append(frame)
    return result


def process(session, frame):
    return session.process(decode_frame(frame), 'authored')


def complete(decoded):
    assembly = decoded['fields'].get('assembly', {})
    return assembly.get('complete', False) and not assembly.get('duplicate', False)


class CruiseReportTests(unittest.TestCase):
    def test_exact_common_header_and_engine_identity_in_both_reports(self):
        for builder, number in ((body001, '001'), (body002, '002')):
            with self.subTest(number=number):
                row = frames(builder())[0]
                original = copy.deepcopy(row)
                decoded = process(AircraftReportSession(), row)
                fields = decoded['fields']
                self.assertTrue(complete(decoded))
                self.assertEqual(decoded['profile'], 'a321-rep-cruise-v1')
                self.assertEqual(fields['report_number'], number)
                self.assertEqual(fields['total_air_temperature_c'], -25.0)
                self.assertEqual(fields['pressure_altitude_ft'], 35000)
                self.assertEqual(fields['calibrated_airspeed_kt'], 270)
                self.assertEqual(fields['mach'], .780)
                self.assertEqual(fields['cg_percent'], 25.0)
                self.assertEqual(fields['gross_weight_raw'], '1500')
                self.assertEqual(fields['engines']['1'], {'serial': '700001', 'hours': 1234,
                                  'cycles': 567, 'other_raw': ['001', '780', '01234']})
                self.assertEqual(fields['engines']['2']['hours'], 2345)
                self.assertEqual(fields['report_time']['utc'], '2026-12-14T18:00:00+00:00')
                self.assertIn('13:00:00 EST', fields['report_time']['display'])
                self.assertEqual(fields['sections']['G1'], '08000,09000,08001,08002,09001,09002')
                self.assertEqual(row, original)
                self.assertIs(decoded['raw'], row)

    def test_ascii_engines_stay_side_by_side_and_unknown_numbers_stay_in_details(self):
        for builder in (body001, body002):
            decoded = process(AircraftReportSession(), frames(builder())[0])
            for width in (60, 80, 220):
                with self.subTest(report=builder.__name__, width=width):
                    output = io.StringIO()
                    TextTable(output, width, color='never').write(decoded)
                    text = output.getvalue()
                    self.assertTrue(any('Engine 1' in line and 'Engine 2' in line for line in text.splitlines()))
                    self.assertTrue(any('700001' in line and '700002' in line for line in text.splitlines()))
                    self.assertTrue(any('1234' in line and '2345' in line for line in text.splitlines()))
                    self.assertIn('Recorded', text)
                    self.assertIn('13:00:00 EST', text)
                    self.assertNotIn('08000,09000', text)
                    self.assertNotIn('1500', text)
                    self.assertTrue(text.isascii())
                    self.assertTrue(all(len(line) <= width for line in text.splitlines()))
            output = io.StringIO()
            TextTable(output, 80, details=True, color='never').write(decoded)
            self.assertIn('"gross_weight_raw": "1500"', output.getvalue())
            self.assertIn('"other_raw"', output.getvalue())
            self.assertNotIn('gross_weight_lb', output.getvalue())

    def test_rep002_cn_is_a_distinct_atmospheric_set_and_rejects_impossible_values(self):
        decoded = process(AircraftReportSession(), frames(body002())[0])
        cn = decoded['fields']['cn_environment']
        self.assertEqual(cn, {'total_air_temperature_c': -25.1, 'pressure_altitude_ft': 35001,
                             'calibrated_airspeed_kt': 271, 'mach': .781,
                             'gross_weight_raw': '1501', 'cg_percent': 25.1})
        self.assertEqual(decoded['fields']['pressure_altitude_ft'], 35000)
        self.assertIn('CE total air temp -25.0 C; pressure alt 35000 ft', decoded['display_lines'])
        self.assertIn('CN total air temp -25.1 C; pressure alt 35001 ft', decoded['display_lines'])
        self.assertIn('CN CAS 271 kt; Mach 0.781; CG 25.1%', decoded['display_lines'])
        for changed in ('N251,95001,271,781,1501,251', 'N251,35001,671,781,1501,251',
                        'N251,35001,271,78X,1501,251', 'N251,35001,271,781,1501'):
            with self.subTest(changed=changed):
                invalid = body002().replace('N251,35001,271,781,1501,251', changed)
                self.assertIsNone(process(AircraftReportSession(), frames(invalid)[0])['profile'])

    def test_all_split_boundaries_include_header_tags_digits_and_terminator(self):
        for builder in (body001, body002):
            body = builder()
            for cut in range(1, len(body)):
                with self.subTest(report=builder.__name__, cut=cut):
                    rows = frames(body, (cut,))
                    session = AircraftReportSession()
                    process(session, rows[0])
                    decoded = process(session, rows[1])
                    self.assertTrue(complete(decoded))
                    self.assertEqual([item['text'] for item in decoded['fields']['assembly']['source_frames']],
                                     [row['text'] for row in rows])

    def test_ten_short_blocks_and_repeated_final_do_not_duplicate_the_report(self):
        body = body002(software='W52053')
        rows = frames(body, tuple(range(206, len(body), 206)))
        self.assertGreater(len(rows), 8)
        session = AircraftReportSession()
        for row in rows:
            decoded = process(session, row)
        self.assertTrue(complete(decoded))
        duplicate = process(session, dict(rows[-1], timestamp=rows[-1]['timestamp'] + 1))
        self.assertEqual(duplicate['fields']['assembly']['parts'], [chr(65 + i) for i in range(len(rows))])
        self.assertTrue(duplicate['fields']['assembly']['duplicate'])
        self.assertFalse(complete(duplicate))
        self.assertFalse(any('Serial' in line for line in duplicate['display_lines']))

    def test_gaps_timeout_changed_identity_and_conflicts_never_join(self):
        body = body002()
        rows = frames(body, (body.index('/EE') + 4, body.index('/1R') + 3))
        scenarios = ((rows[0], rows[2]),
                     (rows[0], dict(rows[1], timestamp=BASE + 121), dict(rows[2], timestamp=BASE + 124)),
                     (rows[0], dict(rows[1], flight='ZZ9999'), rows[2]),
                     (rows[0], dict(rows[0], text=rows[0]['text'].replace('1500,250', '1501,250')), rows[1], rows[2]),
                     (rows[1], rows[2]))
        for scenario in scenarios:
            session = AircraftReportSession()
            for row in scenario:
                decoded = process(session, row)
                self.assertFalse(complete(decoded))
        session = AircraftReportSession()
        process(session, rows[0])
        missing = process(session, rows[2])
        self.assertIn('Missing B before C', ' '.join(missing['display_lines']))

    def test_other_reports_and_unknown_layout_variants_fall_back_without_units(self):
        body = body001()
        changes = (('REP001', 'REP003'), ('W52071', 'W99999'), ('64,01,4', '64,02,4'),
                   ('1020420-2-121', '9999999-2-121'), ('700001,01234,00567', '700001,01234,00001,00567'),
                   ('A321,123456', 'A320,123456'), ('N250,35000', 'N250,95000'))
        for before, after in changes:
            with self.subTest(after=after):
                decoded = process(AircraftReportSession(), frames(body.replace(before, after))[0])
                self.assertIsNone(decoded['profile'])
                self.assertNotIn('mach', decoded['fields'])
        incomplete = process(AircraftReportSession(), frames(body[:-1])[0])
        self.assertFalse(complete(incomplete))
        self.assertIn('incomplete', ' '.join(incomplete['notes']))

    def test_invalid_final_terminators_are_raw_directly_and_cannot_complete_a_chain(self):
        for builder in (body001, body002):
            body = builder()
            for invalid in (body[:-2], body[:-1], body + '/', body + 'BAD', body[:-1] + ';'):
                with self.subTest(report=builder.__name__, suffix=invalid[-8:]):
                    self.assertIsNone(decode_frame(frames(invalid)[0])['profile'])
                    cut = invalid.index('/EE') + 6
                    session = AircraftReportSession()
                    first, final = frames(invalid, (cut,))
                    process(session, first)
                    decoded = process(session, final)
                    self.assertFalse(complete(decoded))
                    self.assertIsNone(decoded['profile'])
                    self.assertIn('incomplete', ' '.join(decoded['notes']))


if __name__ == '__main__':
    unittest.main()
