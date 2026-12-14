#!/usr/bin/env python3
"""Conservatively add attributed aircraft metadata for registrations heard in logs.

This is an explicit maintenance command. Reception and replay stay fully offline.
No source used here is evidence of retirement or registration reassignment, so
existing catalog values are never replaced or deleted.
"""
import argparse
from collections import defaultdict
import copy
from contextlib import contextmanager
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import fcntl
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.request import Request, urlopen
import zipfile

from acars_messages import (DEFAULT_CATALOG, ROOT, ascii_text, catalog_registration,
                            compact_registration, compatible_registration, load_catalog, parse_line)


MIC_SOURCE = 'https://raw.githubusercontent.com/Mictronics/aircraft-database/main/indexedDB.zip'
MIC_PROJECT = 'https://github.com/Mictronics/aircraft-database'
BTS_LOOKUP = 'https://www.transtats.bts.gov/Download_Lookup.asp?Y11x72=Y_NVeYVaR_VQ'
BTS_BASE = 'https://transtats.bts.gov/PREZIP/'
BTS_PREFIX = 'On_Time_Marketing_Carrier_On_Time_Performance_Beginning_January_2018_'
LICENSE_URL = 'https://opendatacommons.org/licenses/by/1-0/'
DAILY_LOG = re.compile(r'acars_[0-9]{8}\.jsonl\Z')
VDL2_DAILY_LOG = re.compile(r'vdl2-[0-9]{8}(?:-[1-9][0-9]*)?\.jsonl\Z')
REGISTRATION = re.compile(r'[A-Z0-9]+(?:-[A-Z0-9]+)*\Z')
ICAO24 = re.compile(r'[0-9A-F]{6}\Z')


def object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key: ' + key)
        result[key] = value
    return result


def strict_json(data):
    def invalid(token):
        raise ValueError('Invalid JSON constant: ' + token)
    return json.loads(data, object_pairs_hook=object_without_duplicates, parse_constant=invalid)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_bytes(path, content, expected=None):
    """Preserve bytes/mtime for identical output; reject concurrent catalog edits."""
    path = Path(path)
    current = path.read_bytes() if path.exists() else None
    if expected is not None and current != expected:
        raise ValueError('Catalog changed during refresh; retry after reviewing concurrent edits')
    if current == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o777)
        if expected is not None and path.read_bytes() != expected:
            raise ValueError('Catalog changed during refresh; retry after reviewing concurrent edits')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return True


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False) + '\n').encode('utf-8')


@contextmanager
def publication_lock(catalog, cache_dir):
    # Hold only while checking/publishing; downloads and large BTS reads run unlocked.
    # The project cache directory is fixed by Gradle, so concurrent project tasks
    # share this lock even when their report paths differ.
    cache_dir.mkdir(parents=True, exist_ok=True)
    identifier = hashlib.sha256(str(catalog.resolve()).encode()).hexdigest()[:16]
    with (cache_dir / ('catalog-' + identifier + '.lock')).open('a') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def download(url, path, limit):
    """Only publish complete downloads; callers validate before using any data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.download-', dir=path.parent)
    try:
        request = Request(url, headers={'User-Agent': 'acars-receiver-aircraft-cache/1'})
        with os.fdopen(descriptor, 'wb') as stream, urlopen(request, timeout=60) as response:
            expected = response.headers.get('Content-Length')
            expected = int(expected) if expected is not None else None
            if expected is not None and expected > limit:
                raise ValueError('Source download exceeds size limit')
            size = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError('Source download exceeds size limit')
                stream.write(chunk)
            if expected is not None and size != expected:
                raise ValueError('Incomplete source download')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def native_vdl2_pair(frame):
    """Extract only the aircraft endpoint paired with clean native ACARS."""
    vdl2 = frame['vdl2']
    if not isinstance(vdl2, dict) or not isinstance(vdl2.get('avlc'), dict):
        raise ValueError('Expected native vdl2.avlc object')
    avlc = vdl2['avlc']
    acars = avlc.get('acars')
    if (avlc.get('frame_type') != 'I' or not isinstance(acars, dict)
            or acars.get('err') is not False or acars.get('crc_ok') is not True):
        return '', '', 'not-clean-native-acars'
    endpoints = [avlc.get(key) for key in ('src', 'dst')]
    aircraft = [node for node in endpoints if isinstance(node, dict)
                and node.get('type') == 'Aircraft']
    if len(aircraft) != 1:
        return '', '', 'ambiguous-aircraft-endpoint'
    address = aircraft[0].get('addr')
    if (not isinstance(address, str) or not ICAO24.fullmatch(address.upper())
            or address.upper() in ('000000', 'FFFFFF')):
        return '', '', 'invalid-aircraft-address'
    tail = acars.get('reg', '')
    if not isinstance(tail, str):
        raise ValueError('Expected string ACARS registration')
    # Strip only native padding; retain internal registration hyphens.
    tail = tail.strip('. ').upper()
    if not tail:
        return '', '', 'missing-acars-registration'
    if len(tail) > 16 or not REGISTRATION.fullmatch(tail):
        return tail, '', 'unusable-acars-registration'
    return tail, address.upper(), None


def read_registrations(inputs, include_vdl2=True):
    paths = set()
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            paths.update(p for p in path.iterdir() if p.is_file()
                         and (DAILY_LOG.fullmatch(p.name)
                              or include_vdl2 and VDL2_DAILY_LOG.fullmatch(p.name)))
        elif path.is_file():
            paths.add(path)
        else:
            raise ValueError('Missing message input: ' + str(path))
    if not paths:
        raise ValueError('No daily ACARS or VDL2 JSONL files found; supply --input for another saved log')
    registrations, count, unusable = set(), 0, []
    vdl2_pairs, ignored = defaultdict(set), defaultdict(int)
    for path in sorted(paths):
        with path.open('r', encoding='utf-8') as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    frame = parse_line(line)
                    if not isinstance(frame, dict):
                        raise ValueError('Expected an ACARS JSON object')
                    count += 1
                    if 'vdl2' in frame:
                        tail, address, reason = native_vdl2_pair(frame)
                        if reason == 'unusable-acars-registration':
                            unusable.append({'file': path.name, 'line': number, 'tail': tail})
                        elif reason:
                            ignored[reason] += 1
                        else:
                            vdl2_pairs[tail].add(address)
                        continue
                    tail = frame.get('tail', '')
                    if not isinstance(tail, str):
                        raise ValueError('Expected string tail')
                    tail = tail.upper()
                    if tail and (len(tail) > 16 or not REGISTRATION.fullmatch(tail)):
                        unusable.append({'file': path.name, 'line': number, 'tail': tail})
                    elif tail:
                        registrations.add(tail)
                except (ValueError, TypeError) as error:
                    raise ValueError('%s:%d: %s (an active log may need a safe rerun)' % (path, number, error)) from error
    return sorted(registrations), len(paths), count, unusable, vdl2_pairs, dict(ignored)


def permanent_addresses(entry):
    attribution = entry.get('attribution', {})
    airframe = attribution.get('airframe', {}) if isinstance(attribution, dict) else {}
    values = [entry.get('icao24'), airframe.get('icao24') if isinstance(airframe, dict) else None]
    return {value.upper() for value in values if isinstance(value, str) and value}


def verified_vdl2_registrations(document, pairs, exact, aliases):
    """Require a unique heard pair and an agreeing permanent source identity.

    Heard addresses select source-supported records; they never create an
    independent registration/ICAO association or rewrite an existing identity.
    """
    by_registration, by_address = defaultdict(set), defaultdict(set)
    for tail, addresses in pairs.items():
        by_registration[compact_registration(tail)].update(addresses)
        for address in addresses:
            by_address[address].add(tail)
    identities = defaultdict(list)
    for tail, entry in document['aircraft'].items():
        for address in permanent_addresses(entry):
            identities[address].append(tail)
    accepted, review, verified = [], [], []
    keys = {tail.upper(): tail for tail in document['aircraft']}
    for tail, addresses in sorted(pairs.items()):
        details = {'registration': tail, 'received_icao24': sorted(addresses)}
        if len(by_registration[compact_registration(tail)]) != 1:
            review.append(dict(details, reason='vdl2-conflicting-received-addresses'))
            continue
        address = next(iter(addresses))
        heard_tails = by_address[address]
        if any(not compatible_registration(left, right) for left in heard_tails for right in heard_tails):
            review.append(dict(details, reason='vdl2-conflicting-received-registrations',
                               received_registrations=sorted(heard_tails)))
            continue
        item, match = source_match(tail, exact, aliases)
        if item is None:
            review.append(dict(details, reason='vdl2-source-registration-' + match))
            continue
        if item['icao24'] != address:
            review.append(dict(details, reason='vdl2-source-icao24-disagreement',
                               source_value=item['icao24']))
            continue
        other_tails = [value for value in identities[address]
                       if not compatible_registration(value, item['registration'])]
        key = catalog_registration(keys, tail)
        entry = document['aircraft'].get(keys.get(key), {})
        previous = permanent_addresses(entry)
        if other_tails or previous - {address}:
            review.append(dict(details, reason='vdl2-existing-airframe-disagreement',
                               retained_icao24=sorted(previous), existing_registrations=sorted(other_tails),
                               entry_preserved=True))
            continue
        accepted.append(tail)
        verified.append({'registration': item['registration'], 'icao24': address, 'match': match})
    return accepted, review, verified


def read_mictronics(path, tails=None):
    required = {'dbversion.json', 'types.json', 'operators.json', 'aircrafts.json', 'LICENSE'}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if set(names) != required or len(names) != len(required):
            raise ValueError('Unknown Mictronics archive schema: expected four JSON files and LICENSE')
        if sum(info.file_size for info in archive.infolist()) > 100 * 1024 * 1024:
            raise ValueError('Mictronics archive exceeds expanded size limit')
        data = {name: strict_json(archive.read(name)) for name in required if name.endswith('.json')}
        license_text = archive.read('LICENSE').decode('utf-8')
    if 'ODC Attribution License (ODC-By)' not in license_text:
        raise ValueError('Unrecognized Mictronics license; review source before importing')
    version = data['dbversion.json']
    if not isinstance(version, dict) or set(version) != {'version'} or type(version['version']) is not int or version['version'] < 1:
        raise ValueError('Unknown Mictronics database version schema')
    for name in ('types.json', 'operators.json', 'aircrafts.json'):
        rows = data[name]
        if not isinstance(rows, dict) or not rows:
            raise ValueError('Empty or unknown Mictronics schema: ' + name)
        for key, row in rows.items():
            # indexedDB v536 uses six strings; older exports used three/four.
            # Registration/type remain at 0/1 in the provider's readsb importer.
            # Validate every column, but import only those established fields.
            lengths = (3, 4, 6) if name == 'aircrafts.json' else (3,)
            if (not key or not isinstance(row, list) or len(row) not in lengths
                    or any(not isinstance(value, str) for value in row)):
                raise ValueError('Unknown Mictronics row schema in %s: %s' % (name, key))
            if name == 'aircrafts.json' and not re.fullmatch(r'[0-9A-Fa-f]{6}', key):
                raise ValueError('Invalid ICAO24 in Mictronics aircrafts.json: ' + key)
    wanted = {compact_registration(tail) for tail in tails} if tails is not None else None
    exact, aliases = defaultdict(list), defaultdict(list)
    for hex_address, row in data['aircrafts.json'].items():
        registration, aircraft_type = row[:2]
        registration = registration.upper()
        if not registration or not REGISTRATION.fullmatch(registration):
            continue
        if wanted is not None and compact_registration(registration) not in wanted:
            continue
        item = {'registration': registration, 'icao24': hex_address.upper(), 'type': aircraft_type}
        type_row = data['types.json'].get(aircraft_type)
        if type_row and type_row[0].strip():
            item['model'] = type_row[0].strip()
        exact[registration].append(item)
        aliases[compact_registration(registration)].append(item)
    return version['version'], exact, aliases


def source_match(tail, exact, aliases):
    rows = exact.get(tail, [])
    match = 'exact-registration'
    if not rows:
        rows = aliases.get(compact_registration(tail), [])
        match = 'unambiguous-hyphen-variant'
        if len(rows) == 1 and not compatible_registration(tail, rows[0]['registration']):
            rows = []
    return (rows[0], match) if len(rows) == 1 else (None, 'ambiguous' if rows else 'not-found')


def source_record(sources, name, path, checked_on, **details):
    digest = sha256(path)
    identifier = '%s-%s-%s' % (name, details.get('version', details.get('period', 'lookup')), digest[:12])
    record = dict(name=name, sha256=digest, checked_on=checked_on, **details)
    if identifier in sources:
        # A replay checks the same source bytes; keep its first check date.
        old = sources[identifier]
        if not isinstance(old, dict) or any(old.get(key) != value for key, value in record.items() if key != 'checked_on'):
            raise ValueError('Existing source definition disagrees with source bytes: ' + identifier)
        return identifier, old
    return identifier, record


def csv_rows(path):
    """BTS publishes one CSV plus readme HTML; stream its full contents/CRC."""
    archive = zipfile.ZipFile(path) if zipfile.is_zipfile(path) else None
    try:
        if archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
            members = [info for info in files if info.filename.lower().endswith('.csv')]
            if (len(members) != 1 or len(files) > 20
                    or any(not info.filename.lower().endswith(('.csv', '.html', '.htm', '.txt')) for info in files)
                    or sum(info.file_size for info in files) > 3 * 1024 ** 3):
                raise ValueError('Expected one BTS CSV with optional readme files')
            raw = archive.open(members[0])
        else:
            raw = Path(path).open('rb')
        with raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError('Missing or duplicate CSV column names')
            for number, row in enumerate(reader, 2):
                if None in row or any(value is None for value in row.values()):
                    raise ValueError('Malformed CSV row %d' % number)
                yield row
    finally:
        if archive:
            archive.close()


def read_carriers(path):
    carriers = {}
    for row in csv_rows(path):
        if not {'Code', 'Description'} <= row.keys():
            raise ValueError('Unknown BTS carrier lookup schema')
        code, name = row['Code'].strip(), row['Description'].strip()
        # BTS appends its carrier code to the published Description. Keep the
        # human name for display; DOT ID and source still identify the record.
        name = re.sub(r': [A-Z0-9]{2,3}$', '', name)
        if not code.isdecimal() or not name:
            raise ValueError('Invalid BTS carrier lookup row')
        if code in carriers and carriers[code] != name:
            raise ValueError('Conflicting BTS carrier lookup ID: ' + code)
        carriers[code] = name
    if not carriers:
        raise ValueError('Empty BTS carrier lookup')
    return carriers


def read_bts(path, period, tails):
    required = {'DOT_ID_Operating_Airline', 'FlightDate', 'Tail_Number', 'Cancelled'}
    wanted = {compact_registration(tail) for tail in tails}
    observations = {}
    count = 0
    for row in csv_rows(path):
        if not required <= row.keys():
            raise ValueError('Unknown BTS flight CSV schema: operating ID/date/tail/cancellation required')
        day = date.fromisoformat(row['FlightDate'])
        if day.strftime('%Y-%m') != period:
            raise ValueError('BTS flight date is outside selected period: ' + str(day))
        try:
            cancelled = Decimal(row['Cancelled'])
        except InvalidOperation as error:
            raise ValueError('Invalid BTS cancellation value') from error
        if cancelled not in (Decimal(0), Decimal(1)):
            raise ValueError('Invalid BTS cancellation value')
        count += 1
        tail = row['Tail_Number'].strip().upper()
        if cancelled or not tail or compact_registration(tail) not in wanted:
            continue
        code = row['DOT_ID_Operating_Airline'].strip()
        if not REGISTRATION.fullmatch(tail) or not code.isdecimal():
            raise ValueError('Invalid BTS operating carrier registration/ID')
        observation = observations.get(tail)
        if observation is None:
            observations[tail] = (day, {code})
        else:
            observation[1].add(code)
            observations[tail] = (max(day, observation[0]), observation[1])
    if not count:
        raise ValueError('Empty BTS flight CSV')
    exact, aliases = defaultdict(list), defaultdict(list)
    for tail, (day, codes) in observations.items():
        item = {'registration': tail, 'observed_on': str(day), 'carrier_ids': sorted(codes)}
        exact[tail].append(item)
        aliases[compact_registration(tail)].append(item)
    return exact, aliases


def merge_catalog(document, tails, exact, aliases, source_id, source, bts=None, vdl2_tails=()):
    updated = copy.deepcopy(document)
    aircraft = updated['aircraft']
    # load_catalog has already rejected case duplicates. Keep original key spelling.
    keys = {tail.upper(): tail for tail in aircraft}
    report = {'added': [], 'enriched': [], 'review': [], 'unmatched': [], 'no_mictronics_match': []}
    used_sources = set()
    for tail in tails:
        item, match = source_match(tail, exact, aliases)
        key = catalog_registration(keys, tail)
        if key is None and any(compatible_registration(value, tail) for value in keys):
            report['review'].append({'registration': tail, 'reason': 'ambiguous-existing-alias'})
            continue
        if key is None and item:
            # Two heard spellings share the single source registration record.
            canonical = item['registration']
            key = catalog_registration(keys, canonical)
            if key is None and any(compatible_registration(value, canonical) for value in keys):
                report['review'].append({'registration': tail, 'reason': 'ambiguous-existing-alias'})
                continue
        original_key = keys.get(key) if key else None
        if (item and key and key != item['registration']
                and len(aliases.get(compact_registration(tail), [])) > 1):
            report['review'].append({'registration': tail, 'reason': 'ambiguous-existing-source-identity'})
            continue
        entry = aircraft.get(original_key) if original_key else None
        changes = []
        if item and entry is not None:
            type_conflict = bool(entry.get('type') and item.get('type') and entry['type'] != item['type'])
            attribution = entry.get('attribution', {})
            airframe = attribution.get('airframe', {}) if isinstance(attribution, dict) else {}
            previous_icao24 = airframe.get('icao24') if isinstance(airframe, dict) else None
            identity_conflict = (isinstance(previous_icao24, str) and previous_icao24
                                 and previous_icao24.upper() != item['icao24'])
            if type_conflict or identity_conflict:
                # A different type/airframe identity could indicate reassignment.
                # Keep the entire old entry, including an unknown operator, intact.
                if type_conflict:
                    report['review'].append({'registration': tail, 'reason': 'type-disagreement',
                                             'retained': entry['type'], 'source_value': item['type'],
                                             'source_id': source_id, 'entry_preserved': True})
                if identity_conflict:
                    report['review'].append({'registration': tail, 'reason': 'icao24-disagreement',
                                             'retained': previous_icao24, 'source_value': item['icao24'],
                                             'source_id': source_id, 'entry_preserved': True})
                if entry.get('model') and item.get('model') and entry['model'] != item['model']:
                    report['review'].append({'registration': tail, 'reason': 'model-disagreement',
                                             'retained': entry['model'], 'source_value': item['model'],
                                             'source_id': source_id, 'entry_preserved': True})
                continue
        if item:
            if entry is None:
                original_key = item['registration']
                entry = {'source': MIC_PROJECT, 'as_of': source['checked_on']}
            attribution = entry.get('attribution', {})
            if not isinstance(attribution, dict):
                report['review'].append({'registration': tail, 'reason': 'existing-attribution-schema-preserved'})
                continue
            for field in ('type', 'model'):
                value = item.get(field)
                if not value:
                    continue
                if entry.get(field) and entry[field] != value:
                    report['review'].append({'registration': tail, 'reason': field + '-disagreement',
                                             'retained': entry[field], 'source_value': value,
                                             'source_id': source_id})
                elif not entry.get(field):
                    entry[field] = value
                    changes.append(field)
            if (not changes and tail in vdl2_tails and original_key in aircraft
                    and 'airframe' not in attribution
                    and not any(entry.get(field) and item.get(field) and entry[field] != item[field]
                                for field in ('type', 'model'))):
                # A source-confirmed VDL2 pair can add the missing address even
                # when the existing display fields already match the source.
                changes.append('icao24')
            if changes:
                # Do not replace a user's existing provenance field.
                if 'airframe' in attribution:
                    report['review'].append({'registration': tail, 'reason': 'existing-airframe-attribution-preserved'})
                    for field in changes:
                        del entry[field]
                    changes = []
                else:
                    entry.setdefault('attribution', {})['airframe'] = {
                        'source_id': source_id, 'fields': list(changes),
                        'registration': item['registration'], 'icao24': item['icao24'],
                        'match': match, 'confidence': 'source-registration-association'}
                    used_sources.add(source_id)
        elif match == 'ambiguous':
            report['review'].append({'registration': tail, 'reason': 'ambiguous-source-registration'})
        else:
            report['no_mictronics_match'].append(tail)

        if bts:
            operator, operator_match = source_match(tail, bts['exact'], bts['aliases'])
            if (operator and original_key and not compatible_registration(original_key, operator['registration'])):
                report['review'].append({'registration': tail, 'reason': 'different-source-registration-spellings',
                                         'airframe_registration': original_key,
                                         'operator_registration': operator['registration']})
                operator = None
            if operator and len(operator['carrier_ids']) == 1:
                carrier_id = operator['carrier_ids'][0]
                airline = bts['carriers'].get(carrier_id)
                if airline and entry is None:
                    original_key = operator['registration']
                    entry = {'source': bts['source']['url'], 'as_of': bts['source']['checked_on']}
                if airline and entry is not None:
                    if entry.get('airline') and entry['airline'] != airline:
                        report['review'].append({'registration': tail, 'reason': 'operator-name-discrepancy-pending-review',
                                                 'retained': entry['airline'], 'source_value': airline,
                                                 'observed_on': operator['observed_on'], 'source_id': bts['id']})
                    elif not entry.get('airline'):
                        attribution = entry.get('attribution', {})
                        if isinstance(attribution, dict) and 'operator' not in attribution:
                            entry['airline'] = airline
                            entry.setdefault('attribution', {})['operator'] = {
                                'source_id': bts['id'], 'carrier_names_source_id': bts['carriers_id'],
                                'operating_carrier_id': carrier_id, 'observed_on': operator['observed_on'],
                                'registration': operator['registration'], 'match': operator_match,
                                'confidence': 'dated-operating-carrier-observation'}
                            changes.append('airline')
                            used_sources.update((bts['id'], bts['carriers_id']))
                        else:
                            report['review'].append({'registration': tail, 'reason': 'existing-operator-attribution-preserved'})
                elif not airline:
                    report['review'].append({'registration': tail, 'reason': 'unknown-BTS-carrier-id', 'carrier_id': carrier_id})
            elif operator or operator_match == 'ambiguous':
                report['review'].append({'registration': tail, 'reason': 'ambiguous-BTS-operating-carrier'})

        if changes:
            added = original_key not in aircraft
            aircraft[original_key] = entry
            keys[original_key.upper()] = original_key
            report['added' if added else 'enriched'].append({'registration': original_key, 'fields': changes})
        if item is None and not (entry and any(entry.get(field) for field in ('type', 'model', 'airline'))):
            report['unmatched'].append(tail)
    return updated, report, used_sources


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('--input', type=Path, action='append', help='saved JSONL or directory of daily logs; repeatable')
    result.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    result.add_argument('--source', type=Path, help='local Mictronics indexedDB.zip; no network needed')
    result.add_argument('--source-sha256', help='require these exact Mictronics archive bytes')
    result.add_argument('--checked-on', default=str(datetime.now(timezone.utc).date()))
    result.add_argument('--cache-dir', type=Path, default=ROOT / 'build/aircraft-cache')
    result.add_argument('--report', type=Path, default=ROOT / 'build/aircraft-cache/review.json')
    result.add_argument('--offline', action='store_true', help='use local overrides or previously downloaded sources')
    result.add_argument('--bts-period', help='optional YYYY-MM operating-carrier observations')
    result.add_argument('--bts-source', type=Path, help='local BTS monthly flight CSV or ZIP (requires period)')
    result.add_argument('--bts-carriers', type=Path, help='local BTS Code,Description carrier lookup CSV')
    return result


def run(opts):
    date.fromisoformat(opts.checked_on)
    if opts.bts_source and not opts.bts_period or opts.bts_carriers and not opts.bts_period:
        raise ValueError('BTS source/carrier lookup requires --bts-period YYYY-MM')
    if opts.bts_period and not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', opts.bts_period):
        raise ValueError('BTS period must be YYYY-MM')
    if opts.catalog.resolve() == opts.report.resolve():
        raise ValueError('Catalog and review report must be different files')
    protected = [path.resolve() for path in (opts.source, opts.bts_source, opts.bts_carriers,
                 opts.cache_dir / 'indexedDB.zip', opts.cache_dir / 'bts-carriers.csv') if path]
    if opts.bts_period:
        protected.append((opts.cache_dir / ('bts-' + opts.bts_period + '.zip')).resolve())
    for item in opts.input or [ROOT / 'outputs/acars-macos-arm64/data']:
        if item.is_dir():
            protected.extend(path.resolve() for path in item.iterdir() if path.is_file() and path.suffix.lower() == '.jsonl')
        else:
            protected.append(item.resolve())
    if opts.catalog.resolve() in protected or opts.report.resolve() in protected:
        raise ValueError('Catalog/report cannot overwrite a source archive, carrier lookup or message input')
    baseline = opts.catalog.read_bytes()
    document = strict_json(baseline)
    load_catalog(opts.catalog)
    if not isinstance(document.get('sources', {}), dict):
        raise ValueError('Catalog sources must be an object')
    tails, files, frames, unusable, vdl2_pairs, ignored = read_registrations(
        opts.input or [ROOT / 'outputs/acars-macos-arm64/data'], include_vdl2=bool(opts.input))
    heard_tails = sorted(set(tails) | vdl2_pairs.keys())
    local = opts.source or opts.cache_dir / 'indexedDB.zip'
    if not opts.source and not opts.offline:
        local = download(MIC_SOURCE, local, 50 * 1024 ** 2)
    if opts.source_sha256 and sha256(local).lower() != opts.source_sha256.lower():
        raise ValueError('Mictronics archive SHA-256 does not match --source-sha256')
    version, exact, aliases = read_mictronics(local, heard_tails)
    verified_tails, vdl2_review, verified_pairs = verified_vdl2_registrations(document, vdl2_pairs, exact, aliases)
    rejected = {compact_registration(tail) for tail in vdl2_pairs if tail not in verified_tails}
    tails = sorted({tail for tail in tails if compact_registration(tail) not in rejected} | set(verified_tails))
    definitions = dict(document.get('sources', {}))
    source_id, source = source_record(definitions, 'mictronics', local, opts.checked_on,
        version=version, url=MIC_SOURCE, project=MIC_PROJECT,
        license='ODC-By-1.0', license_url=LICENSE_URL,
        attribution='Contains aircraft/type data derived from Mictronics aircraft-database; additions are registration associations, not verified current aircraft status.')
    definitions[source_id] = source
    bts = None
    if opts.bts_period:
        year, month = map(int, opts.bts_period.split('-'))
        url = '%s%s%d_%d.zip' % (BTS_BASE, BTS_PREFIX, year, month)
        flight_path = opts.bts_source or opts.cache_dir / ('bts-' + opts.bts_period + '.zip')
        carriers_path = opts.bts_carriers or opts.cache_dir / 'bts-carriers.csv'
        if not opts.offline:
            if not opts.bts_source:
                download(url, flight_path, 512 * 1024 ** 2)
            if not opts.bts_carriers:
                download(BTS_LOOKUP, carriers_path, 10 * 1024 ** 2)
        carriers = read_carriers(carriers_path)
        bts_exact, bts_aliases = read_bts(flight_path, opts.bts_period, tails)
        bts_id, bts_source = source_record(definitions, 'bts-operating-carriers', flight_path, opts.checked_on,
            period=opts.bts_period, url=url, attribution='U.S. DOT Bureau of Transportation Statistics, Marketing Carrier On-Time Performance (Beginning January 2018); DOT_ID_Operating_Airline observations from noncancelled flights, not marketing carrier or ownership.')
        carrier_id, carrier_source = source_record(definitions, 'bts-carrier-names', carriers_path, opts.checked_on,
            url=BTS_LOOKUP, attribution='U.S. DOT Bureau of Transportation Statistics, Airline ID lookup (Code/Description).')
        definitions.update({bts_id: bts_source, carrier_id: carrier_source})
        bts = {'id': bts_id, 'source': bts_source, 'carriers_id': carrier_id,
               'carriers': carriers, 'exact': bts_exact, 'aliases': bts_aliases}
    updated, report, used_sources = merge_catalog(document, tails, exact, aliases, source_id, source, bts,
                                                vdl2_tails=set(verified_tails))
    report['review'].extend(vdl2_review)
    for item in vdl2_review:
        if item['reason'] == 'vdl2-source-registration-not-found':
            tail = item['registration']
            report['no_mictronics_match'].append(tail)
            key = catalog_registration({key.upper(): key for key in document['aircraft']}, tail)
            if key is None:
                report['unmatched'].append(tail)
    if used_sources:
        updated.setdefault('sources', {}).update({key: definitions[key] for key in sorted(used_sources)})
    report.update(log_files=files, frames=frames, registrations=len(heard_tails), unusable_received_tails=unusable,
                  vdl2_verified_associations=verified_pairs, ignored_vdl2_frames=ignored, source_id=source_id,
                  policy='Existing values are retained. Disagreements, absence and old dates do not establish retirement or reassignment.')
    # Validate the entire proposed document through the actual display reader before publication.
    if updated != document:
        opts.cache_dir.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix='.catalog-', suffix='.json', dir=opts.cache_dir)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(json_bytes(updated))
            load_catalog(temporary)
        finally:
            os.unlink(temporary)
    with publication_lock(opts.catalog, opts.cache_dir):
        if updated != document:
            changed = atomic_bytes(opts.catalog, json_bytes(updated), expected=baseline)
        else:
            if opts.catalog.read_bytes() != baseline:
                raise ValueError('Catalog changed during refresh; retry after reviewing concurrent edits')
            changed = False
        atomic_bytes(opts.report, json_bytes(report))
    print('%s catalog: %d added, %d enriched; %d review items, %d unmatched registrations.' % (
        'Updated' if changed else 'Unchanged', len(report['added']), len(report['enriched']),
        len(report['review']), len(report['unmatched'])))
    print('Review: ' + str(opts.report))
    return 0


def main(argv=None):
    opts = parser().parse_args(argv)
    try:
        return run(opts)
    except (OSError, ValueError, zipfile.BadZipFile, csv.Error) as error:
        print('Aircraft cache error: ' + ascii_text(str(error)), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
