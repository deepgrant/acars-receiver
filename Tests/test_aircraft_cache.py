"""Aircraft cache maintenance uses synthetic local sources; never USB or network."""
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from acars_messages import AircraftCatalog, TextTable, decode_frame, load_catalog

CACHE = ROOT / 'Scripts/build-aircraft-cache.py'
spec = importlib.util.spec_from_file_location('aircraft_cache', CACHE)
cache_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache_module)


class AircraftCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='acars-aircraft-cache-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.catalog = self.root / 'catalog.json'
        self.catalog.write_text('{"description":"keep this", "custom":{"v":1}, "aircraft":{}}\n')
        self.log = self.root / 'acars_20260930.jsonl'
        self.log.write_text('{"tail":"NTEST","flight":"AA1234"}\n')
        self.source = self.root / 'source.zip'
        self.report = self.root / 'review.json'
        self.write_source()

    def write_source(self, aircraft=None, types=None, **overrides):
        files = {
            'dbversion.json': {'version': 7},
            'types.json': types or {'A321': ['AIRBUS A-321', 'L2J', 'M'], 'B738': ['BOEING 737-800', 'L2J', 'M']},
            'operators.json': {'AAA': ['Owner is not an operator association', 'U.S.', 'CALL']},
            'aircrafts.json': aircraft or {'A00001': ['NTEST', 'A321', '00'], 'A00002': ['C-FEJF', 'B738', '00', '']},
            'LICENSE': 'ODC Attribution License (ODC-By)\nSynthetic fixture, not production data.',
        }
        files.update(overrides)
        with zipfile.ZipFile(self.source, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, value in files.items():
                archive.writestr(name, value if isinstance(value, str) else json.dumps(value))

    def refresh(self, *extra):
        return subprocess.run([sys.executable, str(CACHE), '--catalog', str(self.catalog),
            '--source', str(self.source), '--input', str(self.log),
            '--report', str(self.report), '--cache-dir', str(self.root / 'cache'),
            '--checked-on', '2026-12-06', '--offline', *map(str, extra)],
            capture_output=True, text=True, timeout=15)

    def success(self, *extra):
        result = self.refresh(*extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(self.catalog.read_text()), json.loads(self.report.read_text())

    def failure_preserves_catalog(self, *extra):
        before = self.catalog.read_bytes()
        result = self.refresh(*extra)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('Aircraft cache error:', result.stderr)
        self.assertEqual(before, self.catalog.read_bytes())
        return result

    def curated(self, **changes):
        entry = dict(type='A321', model='Airbus A321-231', airline='Curated Airlines',
                     source='https://example.test/curated', as_of='2001-01-01', unknown={'keep': True})
        entry.update(changes)
        return entry

    def write_catalog(self, entries):
        self.catalog.write_text(json.dumps({'custom': {'preserve': 1}, 'aircraft': entries}))

    def native_vdl2(self, tail='.NTEST', address='A00001', uplink=False, **quality):
        acars = dict(err=False, crc_ok=True, reg=tail)
        acars.update(quality)
        aircraft = {'type': 'Aircraft', 'addr': address}
        ground = {'type': 'Ground station', 'addr': '123456'}
        return {'vdl2': {'app': {'name': 'dumpvdl2'}, 't': {'sec': 1797255900},
            'avlc': {'frame_type': 'I', 'src': ground if uplink else aircraft,
                     'dst': aircraft if uplink else ground, 'acars': acars}}}

    def write_vdl2(self, *frames):
        self.log.write_text(''.join(json.dumps(frame) + '\n' for frame in frames))

    def write_bts(self, rows, zip_csv=True):
        self.bts = self.root / ('flights.zip' if zip_csv else 'flights.csv')
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['FlightDate', 'Tail_Number', 'DOT_ID_Operating_Airline',
                         'Cancelled', 'DOT_ID_Marketing_Airline', 'Operating_Airline '])
        writer.writerows(rows)
        if zip_csv:
            with zipfile.ZipFile(self.bts, 'w') as archive:
                archive.writestr('flights.csv', buffer.getvalue())
                archive.writestr('readme.html', '<p>Synthetic BTS schema</p>')
        else:
            self.bts.write_text(buffer.getvalue())
        self.carriers = self.root / 'carriers.csv'
        self.carriers.write_text('Code,Description\n100,Regional Operator Inc.: RE\n200,Marketing Airline Inc.: MK\n')
        return ['--bts-source', self.bts, '--bts-carriers', self.carriers, '--bts-period', '2026-09']

    def test_adds_partial_attributed_airframe_without_inventing_operator(self):
        original_log = self.log.read_bytes()
        document, report = self.success()
        entry = document['aircraft']['NTEST']
        self.assertEqual(entry['type'], 'A321')
        self.assertEqual(entry['model'], 'AIRBUS A-321')
        self.assertNotIn('airline', entry)
        attribution = entry['attribution']['airframe']
        source = document['sources'][attribution['source_id']]
        self.assertEqual(source['version'], 7)
        self.assertEqual(source['sha256'], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(source['license'], 'ODC-By-1.0')
        self.assertIn('Mictronics', source['attribution'])
        self.assertEqual(attribution['icao24'], 'A00001')
        self.assertEqual(attribution['match'], 'exact-registration')
        self.assertEqual(document['custom'], {'v': 1})
        self.assertEqual(len(report['added']), 1)
        self.assertEqual(self.log.read_bytes(), original_log)
        rendered = io.StringIO()
        TextTable(rendered, 200, details=True).write(decode_frame({'tail': 'ntest'}, load_catalog(self.catalog)))
        self.assertIn('AIRBUS A-321', rendered.getvalue())
        self.assertIn('source_id', rendered.getvalue())

    def test_six_field_source_imports_only_established_airframe_fields(self):
        # First row reproduces the layout in the provider's indexedDB v536.
        self.write_source(aircraft={
            '004002': ['Z-WPA', 'B732', '00', '', '23677', '1986'],
            'A00001': ['NTEST', 'A321', '00', 'AAA', '', ''],
        }, types={'B732': ['BOEING 737-200', 'L2J', 'M'],
                  'A321': ['AIRBUS A-321', 'L2J', 'M']})
        self.log.write_text('{"tail":"Z-WPA"}\n{"tail":"NTEST"}\n')
        document, report = self.success()
        for tail, aircraft_type, model, icao24 in (
                ('Z-WPA', 'B732', 'BOEING 737-200', '004002'),
                ('NTEST', 'A321', 'AIRBUS A-321', 'A00001')):
            with self.subTest(tail=tail):
                entry = document['aircraft'][tail]
                self.assertEqual(set(entry), {'type', 'model', 'source', 'as_of', 'attribution'})
                self.assertEqual(entry['type'], aircraft_type)
                self.assertEqual(entry['model'], model)
                self.assertEqual(entry['attribution']['airframe']['icao24'], icao24)
                self.assertEqual(entry['attribution']['airframe']['fields'], ['type', 'model'])
        self.assertEqual(len(report['added']), 2)

    def test_extended_source_rows_remain_strictly_validated_before_publication(self):
        valid = ['NOTHEARD', 'A321', '00', '', 'synthetic', '2001']
        invalid_rows = [valid[:2], valid[:5], valid + ['unknown-column']]
        invalid_rows.extend(valid[:index] + [None] + valid[index + 1:] for index in range(6))
        self.report.write_bytes(b'previous review report\n')
        for row in invalid_rows:
            with self.subTest(row=row):
                # Even an unrequested registration must pass source validation.
                self.write_source(aircraft={'A00001': ['NTEST', 'A321', '00'], 'A00002': row})
                result = self.failure_preserves_catalog()
                self.assertIn('Unknown Mictronics row schema in aircrafts.json: A00002', result.stderr)
                self.assertEqual(self.report.read_bytes(), b'previous review report\n')

    def test_six_field_source_still_requires_valid_icao24(self):
        self.write_source(aircraft={'00400Z': ['NTEST', 'A321', '00', '', '', '']})
        result = self.failure_preserves_catalog()
        self.assertIn('Invalid ICAO24', result.stderr)

    def test_same_source_replay_keeps_catalog_bytes_mtime_and_check_date(self):
        self.success()
        before, mtime = self.catalog.read_bytes(), self.catalog.stat().st_mtime_ns
        document, _ = self.success('--checked-on', '2027-01-01')
        self.assertEqual(before, self.catalog.read_bytes())
        self.assertEqual(mtime, self.catalog.stat().st_mtime_ns)
        self.assertEqual(document['aircraft']['NTEST']['as_of'], '2026-12-06')
        self.assertIn('Unchanged catalog', self.refresh().stdout)

    def test_hyphen_variants_create_one_record_and_both_display_case_insensitively(self):
        self.log.write_text('{"tail":"cfejf"}\n{"tail":"C-FEJF"}\n')
        document, _ = self.success()
        self.assertEqual(list(document['aircraft']), ['C-FEJF'])
        catalog = load_catalog(self.catalog)
        self.assertIsInstance(catalog, AircraftCatalog)
        for tail in ('cfejf', 'c-fejf', 'C-FEJF'):
            self.assertEqual(decode_frame({'tail': tail}, catalog)['metadata']['type'], 'B738')

    def test_catalog_alias_collisions_are_unresolved_but_exact_keys_work(self):
        self.write_catalog({'C-FEJF': self.curated(), 'CF-EJF': self.curated(type='B738')})
        self.log.write_text('{"tail":"CFEJF"}\n')
        before = self.catalog.read_bytes()
        _, report = self.success()
        self.assertEqual(before, self.catalog.read_bytes())
        self.assertEqual(report['review'][0]['reason'], 'ambiguous-existing-alias')
        catalog = load_catalog(self.catalog)
        self.assertEqual(decode_frame({'tail': 'CFEJF'}, catalog)['metadata'], {})
        self.assertEqual(decode_frame({'tail': 'cf-ejf'}, catalog)['metadata']['type'], 'B738')

    def test_source_duplicate_registrations_and_aliases_are_not_conflated(self):
        for rows, tail in (({'A00001': ['NTEST', 'A321', ''], 'A00002': ['NTEST', 'A321', '']}, 'NTEST'),
                           ({'A00001': ['C-FEJF', 'A321', ''], 'A00002': ['CF-EJF', 'A321', '']}, 'CFEJF')):
            with self.subTest(tail=tail):
                self.write_source(aircraft=rows)
                self.log.write_text(json.dumps({'tail': tail}) + '\n')
                document, report = self.success()
                self.assertEqual(document['aircraft'], {})
                self.assertEqual(report['review'][0]['reason'], 'ambiguous-source-registration')

    def test_exact_source_registration_precedes_normalized_candidate(self):
        self.write_source(aircraft={'A00001': ['C-FEJF', 'B738', ''], 'A00002': ['CF-EJF', 'A321', '']})
        self.log.write_text('{"tail":"C-FEJF"}\n')
        document, _ = self.success()
        self.assertEqual(document['aircraft']['C-FEJF']['type'], 'B738')

    def test_preserves_curated_values_unknown_keys_and_old_dates(self):
        original = self.curated(type='A320')
        self.write_catalog({'NTEST': original, 'MISSING': self.curated()})
        before = self.catalog.read_bytes()
        document, report = self.success()
        self.assertEqual(document['aircraft']['NTEST'], original)
        self.assertEqual(document['aircraft']['MISSING'], self.curated())
        self.assertEqual(before, self.catalog.read_bytes())
        self.assertEqual({item['reason'] for item in report['review']}, {'type-disagreement', 'model-disagreement'})

    def test_enriches_missing_field_without_overwriting_existing_attribution(self):
        original = self.curated()
        del original['type']
        self.write_catalog({'NTEST': original})
        document, _ = self.success()
        entry = document['aircraft']['NTEST']
        for field, value in original.items():
            self.assertEqual(entry[field], value)
        self.assertEqual(entry['type'], 'A321')
        self.assertEqual(entry['attribution']['airframe']['fields'], ['type'])

    def test_missing_type_definition_still_allows_type_only_entry(self):
        self.write_source(aircraft={'A00001': ['NTEST', 'UNKNOWN', '00']})
        document, _ = self.success()
        self.assertEqual(document['aircraft']['NTEST']['type'], 'UNKNOWN')
        self.assertNotIn('model', document['aircraft']['NTEST'])
        self.assertTrue(load_catalog(self.catalog))

    def test_directory_default_filter_excludes_recorded_and_other_capture_names(self):
        (self.root / 'recorded-test-example.jsonl').write_text('not json\n')
        (self.root / 'acars-capture.jsonl').write_text('not json\n')
        document, report = self.success('--input', self.root)
        self.assertEqual(report['frames'], 1)
        self.assertEqual(set(document['aircraft']), {'NTEST'})

    def test_vdl2_saved_file_uses_clean_paired_address_and_preserves_raw_bytes(self):
        self.write_vdl2(self.native_vdl2(tail=' ..ntest. '),
                        self.native_vdl2(tail='.NTEST', uplink=True),
                        self.native_vdl2(tail='.cfejf', address='a00002'))
        before = self.log.read_bytes()
        document, report = self.success()
        self.assertEqual(set(document['aircraft']), {'NTEST', 'C-FEJF'})
        self.assertEqual(document['aircraft']['C-FEJF']['attribution']['airframe']['icao24'], 'A00002')
        self.assertEqual(len(report['vdl2_verified_associations']), 2)
        self.assertEqual(report['registrations'], 2)
        self.assertEqual(report['frames'], 3)
        self.assertEqual(before, self.log.read_bytes())

    def test_explicit_vdl2_directory_includes_daily_segments_but_default_stays_acars_only(self):
        native = json.dumps(self.native_vdl2()) + '\n'
        (self.root / 'vdl2-20261214.jsonl').write_text(native)
        (self.root / 'vdl2-20261214-2.jsonl').write_text(native)
        (self.root / 'vdl2-capture.jsonl').write_text('not json\n')
        (self.root / 'vdl2-20261214-0.jsonl').write_text('not json\n')
        (_, files, frames, _, pairs, _) = cache_module.read_registrations([self.root], include_vdl2=False)
        self.assertEqual((files, frames, dict(pairs)), (1, 1, {}))
        document, report = self.success('--input', self.root)
        self.assertEqual(report['log_files'], 3)
        self.assertEqual(report['frames'], 3)
        self.assertEqual(set(document['aircraft']), {'NTEST'})

    def test_vdl2_link_errors_missing_crc_and_invalid_pairings_are_ignored(self):
        frames = [self.native_vdl2(err=True), self.native_vdl2(crc_ok=False),
                  self.native_vdl2(err=0), self.native_vdl2(tail=''),
                  self.native_vdl2(address='FFFFFF'), self.native_vdl2(address='000000'),
                  self.native_vdl2(address='A0000Z'), self.native_vdl2(tail='.G<STBH')]
        frames[0]['vdl2']['avlc'].pop('acars')
        frames.append(self.native_vdl2())
        frames[-1]['vdl2']['avlc']['acars'].pop('crc_ok')
        frames.append(self.native_vdl2())
        frames[-1]['vdl2']['avlc']['dst'] = {'type': 'Aircraft', 'addr': 'A00002'}
        self.write_vdl2(*frames)
        document, report = self.success()
        self.assertEqual(document['aircraft'], {})
        self.assertEqual(report['vdl2_verified_associations'], [])
        self.assertEqual(sum(report['ignored_vdl2_frames'].values()), len(frames) - 1)
        self.assertEqual(report['unusable_received_tails'][0]['tail'], 'G<STBH')

    def test_vdl2_conflicting_heard_addresses_or_registrations_do_not_enrich(self):
        cases = [(self.native_vdl2(), self.native_vdl2(address='A00003')),
                 (self.native_vdl2(), self.native_vdl2(tail='.NOTHER'))]
        for frames in cases:
            with self.subTest(frames=frames):
                self.write_vdl2(*frames)
                before = self.catalog.read_bytes()
                document, report = self.success()
                self.assertEqual(before, self.catalog.read_bytes())
                self.assertEqual(document['aircraft'], {})
                self.assertTrue(all(item['reason'].startswith('vdl2-conflicting-received-')
                                    for item in report['review']))

    def test_vdl2_source_address_disagreement_preserves_entire_existing_entry(self):
        original = self.curated()
        del original['airline']
        self.write_catalog({'NTEST': original})
        self.write_vdl2(self.native_vdl2(address='A00099'))
        before = self.catalog.read_bytes()
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE']])
        _, report = self.success(*args)
        self.assertEqual(before, self.catalog.read_bytes())
        self.assertEqual(report['review'][0]['reason'], 'vdl2-source-icao24-disagreement')

    def test_vdl2_conflict_also_blocks_traditional_alias_in_mixed_inputs(self):
        self.write_vdl2(self.native_vdl2(tail='.C-FEJF', address='A00099'))
        with self.log.open('a') as stream:
            stream.write('{"tail":"CFEJF"}\n')
        document, report = self.success()
        self.assertEqual(document['aircraft'], {})
        self.assertEqual(report['review'][0]['reason'], 'vdl2-source-icao24-disagreement')

    def test_vdl2_missing_or_ambiguous_airframe_source_does_not_promote_radio_identity(self):
        self.write_vdl2(self.native_vdl2(tail='.NBTS'))
        args = self.write_bts([['2026-09-12', 'NBTS', 100, '0.00', 200, 'RE']])
        document, report = self.success(*args)
        self.assertEqual(document['aircraft'], {})
        self.assertEqual(report['review'][0]['reason'], 'vdl2-source-registration-not-found')
        self.assertEqual(report['no_mictronics_match'], ['NBTS'])
        self.assertEqual(report['unmatched'], ['NBTS'])
        self.write_source(aircraft={'A00001': ['NBTS', 'A321', ''], 'A00002': ['NBTS', 'A321', '']})
        document, report = self.success(*args)
        self.assertEqual(document['aircraft'], {})
        self.assertEqual(report['review'][0]['reason'], 'vdl2-source-registration-ambiguous')

    def test_vdl2_conflicting_permanent_identity_or_registration_is_preserved(self):
        for tail, address, top_level in (('NTEST', 'A00099', False), ('NOLD', 'A00001', False),
                                          ('NTEST', 'a00099', True), ('NOLD', 'a00001', True)):
            with self.subTest(tail=tail, top_level=top_level):
                original = self.curated()
                if top_level:
                    original['icao24'] = address
                else:
                    original['attribution'] = {'airframe': {'icao24': address}}
                self.write_catalog({tail: original})
                self.write_vdl2(self.native_vdl2())
                before = self.catalog.read_bytes()
                _, report = self.success()
                self.assertEqual(before, self.catalog.read_bytes())
                self.assertEqual(report['review'][0]['reason'], 'vdl2-existing-airframe-disagreement')

    def test_vdl2_source_supported_enrichment_retains_existing_registration_spelling(self):
        self.write_catalog({'CFEJF': {'source': 'curated', 'as_of': '2026-01-01', 'airline': 'Curated'}})
        self.write_vdl2(self.native_vdl2(tail='.CFEJF', address='A00002'))
        document, report = self.success()
        self.assertEqual(set(document['aircraft']), {'CFEJF'})
        self.assertEqual(document['aircraft']['CFEJF']['type'], 'B738')
        self.assertEqual(report['enriched'][0]['registration'], 'CFEJF')

    def test_vdl2_can_add_only_source_supported_icao_without_rewriting_matching_metadata(self):
        original = self.curated(model='AIRBUS A-321')
        self.write_catalog({'NTEST': original})
        self.write_vdl2(self.native_vdl2())
        document, report = self.success()
        entry = document['aircraft']['NTEST']
        self.assertEqual({key: value for key, value in entry.items() if key != 'attribution'}, original)
        self.assertEqual(entry['attribution']['airframe']['icao24'], 'A00001')
        self.assertEqual(entry['attribution']['airframe']['fields'], ['icao24'])
        self.assertEqual(report['enriched'], [{'registration': 'NTEST', 'fields': ['icao24']}])
        before = self.catalog.read_bytes()
        self.success()
        self.assertEqual(before, self.catalog.read_bytes())
        self.write_catalog({'NTEST': self.curated()})  # Different model remains a disagreement.
        before = self.catalog.read_bytes()
        self.success()
        self.assertEqual(before, self.catalog.read_bytes())

    def test_invalid_or_pending_last_log_line_does_not_partially_write(self):
        for bad in ('{"tail":', '[]', '{"timestamp":NaN}', '{"tail":23}'):
            with self.subTest(bad=bad):
                self.log.write_text('{"tail":"NTEST"}\n' + bad)
                result = self.failure_preserves_catalog()
                self.assertIn('safe rerun', result.stderr)
        self.log.write_text('{"tail":"NTEST"}\n')
        self.success()

    def test_unusable_received_registration_is_reported_without_guessing_or_dropping_valid_frames(self):
        self.log.write_text('{"tail":"NTEST"}\n{"tail":"G<STBH"}\n')
        original = self.log.read_bytes()
        document, report = self.success()
        self.assertEqual(set(document['aircraft']), {'NTEST'})
        self.assertEqual(report['unusable_received_tails'][0]['tail'], 'G<STBH')
        self.assertEqual(report['frames'], 2)
        self.assertEqual(original, self.log.read_bytes())

    def test_output_paths_cannot_overwrite_source_or_message_inputs(self):
        for path in (self.source, self.log, self.catalog):
            with self.subTest(path=path):
                before = path.read_bytes()
                self.failure_preserves_catalog('--report', path)
                self.assertEqual(path.read_bytes(), before)

    def test_distinct_canonical_hyphenation_does_not_merge_records_or_operator_fields(self):
        self.write_catalog({'C-FEJF': self.curated()})
        self.write_source(aircraft={'A00001': ['C-FEJF', 'A321', ''], 'A00002': ['CF-EJF', 'B738', '']})
        self.log.write_text('{"tail":"CF-EJF"}\n')
        args = self.write_bts([['2026-09-12', 'C-FEJF', 100, '0.00', 200, 'RE']])
        document, _ = self.success(*args)
        self.assertEqual(document['aircraft']['C-FEJF'], self.curated())
        self.assertEqual(document['aircraft']['CF-EJF']['type'], 'B738')
        self.assertNotIn('airline', document['aircraft']['CF-EJF'])
        catalog = load_catalog(self.catalog)
        self.assertEqual(decode_frame({'tail': 'CFEJF'}, catalog)['metadata'], {})

    def test_ambiguous_unhyphenated_existing_key_does_not_override_exact_source_identity(self):
        self.write_catalog({'CFEJF': self.curated()})
        self.write_source(aircraft={'A00001': ['C-FEJF', 'A321', ''], 'A00002': ['CF-EJF', 'B738', '']})
        self.log.write_text('{"tail":"CF-EJF"}\n')
        before = self.catalog.read_bytes()
        _, report = self.success()
        self.assertEqual(before, self.catalog.read_bytes())
        self.assertEqual(report['review'][0]['reason'], 'ambiguous-existing-source-identity')

    def test_bts_only_registration_is_matched_without_fabricated_airframe(self):
        self.log.write_text('{"tail":"NBTS"}\n')
        args = self.write_bts([['2026-09-12', 'NBTS', 100, '0.00', 200, 'RE']])
        document, report = self.success(*args)
        entry = document['aircraft']['NBTS']
        self.assertEqual(entry['airline'], 'Regional Operator Inc.')
        self.assertNotIn('type', entry)
        self.assertEqual(entry['as_of'], '2026-12-06')
        self.assertEqual(report['unmatched'], [])
        self.assertEqual(report['no_mictronics_match'], ['NBTS'])

    def test_corrupt_unknown_or_invalid_source_preserves_catalog(self):
        cases = [lambda: self.source.write_bytes(b'PK truncated archive'),
                 lambda: self.write_source(**{'aircrafts.json': '{bad'}),
                 lambda: self.write_source(**{'dbversion.json': {'version': '7'}}),
                 lambda: self.write_source(**{'types.json': {'A321': ['changed schema']}}),
                 lambda: self.write_source(**{'LICENSE': 'Unknown license'}),
                 lambda: self.write_source(**{'new-schema.json': {}}),
                 lambda: self.write_source(**{'dbversion.json': '{"version":7,"version":8}'})]
        for write in cases:
            with self.subTest(case=write):
                write()
                self.failure_preserves_catalog()

    def test_checksum_mismatch_and_bad_catalog_abort(self):
        self.failure_preserves_catalog('--source-sha256', '0' * 64)
        self.catalog.write_text('{bad')
        self.failure_preserves_catalog()

    def test_dated_bts_operator_is_separate_from_marketing_and_current_date(self):
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE'],
                               ['2026-09-29', 'NTEST', 100, '0.00', 200, 'RE']])
        document, _ = self.success(*args)
        entry = document['aircraft']['NTEST']
        self.assertEqual(entry['airline'], 'Regional Operator Inc.')
        operator = entry['attribution']['operator']
        self.assertEqual(operator['observed_on'], '2026-09-29')
        self.assertEqual(operator['operating_carrier_id'], '100')
        self.assertEqual(document['sources'][operator['source_id']]['period'], '2026-09')
        self.assertIn('carrier_names_source_id', operator)
        before = self.catalog.read_bytes()
        self.success(*args, '--checked-on', '2027-01-01')
        self.assertEqual(before, self.catalog.read_bytes())

    def test_bts_cancellations_mixed_carriers_and_unknown_ids_do_not_add_airline(self):
        for rows in ([['2026-09-12', 'NTEST', 100, '1.00', 200, 'RE']],
                     [['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE'],
                      ['2026-09-29', 'NTEST', 200, '0.00', 200, 'MK']],
                     [['2026-09-12', 'NTEST', 9999, '0.00', 200, '??']]):
            with self.subTest(rows=rows):
                self.write_catalog({})
                args = self.write_bts(rows)
                document, _ = self.success(*args)
                self.assertNotIn('airline', document['aircraft']['NTEST'])

    def test_bts_name_discrepancy_retains_curated_operator_and_provenance(self):
        original = self.curated()
        self.write_catalog({'NTEST': original})
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE']])
        document, report = self.success(*args)
        self.assertEqual(document['aircraft']['NTEST'], original)
        discrepancy = [item for item in report['review'] if item['reason'].startswith('operator-')][0]
        self.assertEqual(discrepancy['reason'], 'operator-name-discrepancy-pending-review')

    def test_type_conflict_preserves_entire_entry_including_unknown_operator(self):
        original = self.curated(type='B738')
        del original['airline']
        del original['model']
        self.write_catalog({'NTEST': original})
        before = self.catalog.read_bytes()
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE']])
        document, report = self.success(*args)
        self.assertEqual(document['aircraft']['NTEST'], original)
        self.assertEqual(before, self.catalog.read_bytes())
        conflict = [item for item in report['review'] if item['reason'] == 'type-disagreement'][0]
        self.assertTrue(conflict['entry_preserved'])
        self.assertEqual(report['enriched'], [])

    def test_changed_attributed_icao24_preserves_entire_entry_despite_matching_type(self):
        original = self.curated()
        del original['airline']
        del original['model']
        original['attribution'] = {'airframe': {'icao24': 'a00099', 'source_id': 'earlier-evidence'}}
        self.write_catalog({'NTEST': original})
        before = self.catalog.read_bytes()
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE']])
        document, report = self.success(*args)
        self.assertEqual(document['aircraft']['NTEST'], original)
        self.assertEqual(before, self.catalog.read_bytes())
        conflict = [item for item in report['review'] if item['reason'] == 'icao24-disagreement'][0]
        self.assertTrue(conflict['entry_preserved'])
        self.assertEqual(conflict['retained'], 'a00099')
        self.assertEqual(conflict['source_value'], 'A00001')
        self.assertEqual(report['enriched'], [])

    def test_bad_bts_period_schema_or_truncated_csv_prevents_all_updates(self):
        args = self.write_bts([['2026-10-12', 'NTEST', 100, '0.00', 200, 'RE']], zip_csv=False)
        self.failure_preserves_catalog(*args)
        self.bts.write_text('FlightDate,Tail_Number\n2026-09-12,NTEST\n')
        self.failure_preserves_catalog(*args)
        args = self.write_bts([['2026-09-12', 'NTEST', 100, '0.00', 200, 'RE']], zip_csv=False)
        self.bts.write_text(self.bts.read_text() + '2026-09-12,NTEST')
        self.failure_preserves_catalog(*args)

    def test_offline_requires_local_sources_and_does_not_fall_back_to_network(self):
        opts = cache_module.parser().parse_args(['--catalog', str(self.catalog), '--input', str(self.log),
            '--cache-dir', str(self.root / 'missing'), '--offline'])
        with mock.patch.object(cache_module, 'download', side_effect=AssertionError('network must not run')):
            with self.assertRaises(FileNotFoundError):
                cache_module.run(opts)

    def test_truncated_download_and_concurrent_edit_preserve_previous_files(self):
        target = self.root / 'download.zip'
        target.write_bytes(b'previous source')
        response = io.BytesIO(b'partial')
        response.headers = {'Content-Length': '100'}
        with mock.patch.object(cache_module, 'urlopen', return_value=response):
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                cache_module.download('https://example.test/source.zip', target, 1000)
        self.assertEqual(target.read_bytes(), b'previous source')
        with self.assertRaisesRegex(ValueError, 'changed during'):
            cache_module.atomic_bytes(target, b'replacement', expected=b'older baseline')
        self.assertEqual(target.read_bytes(), b'previous source')


if __name__ == '__main__':
    unittest.main()
