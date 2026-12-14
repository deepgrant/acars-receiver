"""Bounded, chronological display associations; never alter received frames."""
from collections import OrderedDict
import re

from acars_messages import compact_registration, compatible_registration


def icao24(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9A-Fa-f]{6}', value):
        value = value.upper()
        if value not in ('000000', 'FFFFFF'):
            return value
    return ''


def registration(value):
    value = value.lstrip('. ').rstrip().upper() if isinstance(value, str) else ''
    if (re.fullmatch(r'(?:[A-Z0-9]{1,3}-[A-Z0-9]{1,6}|[A-Z0-9]{2,9})', value)
            and any('A' <= character <= 'Z' for character in value)
            and value not in ('UNKNOWN', 'UNKNWN', 'NONE', 'NULL', 'TEST', 'INVALID', 'UNDEF', 'ZZZZZZ')):
        return value
    return ''


def flight_id(value):
    value = value.strip().upper() if isinstance(value, str) else ''
    return value if re.fullmatch(r'[A-Z0-9]{2,8}', value) and value not in ('UNKNOWN', 'NONE', 'NULL', '000000') else ''


def catalog_addresses(catalog):
    """Index sourced ICAO claims once; all ambiguous claims remain unusable."""
    candidates, known, by_registration, aliases = {}, set(), {}, {}
    for tail, entry in catalog.items():
        if (not registration(tail) or not isinstance(entry, dict) or
                not isinstance(entry.get('source'), str) or not entry['source'].strip()):
            continue
        compact = compact_registration(tail)
        aliases.setdefault(compact, []).append(tail)
        claims = []
        if entry.get('icao24'):
            claims.append(icao24(entry['icao24']))
        attribution = entry.get('attribution', {})
        airframe = attribution.get('airframe', {}) if isinstance(attribution, dict) else {}
        if isinstance(airframe, dict) and airframe.get('icao24'):
            claims.append(icao24(airframe['icao24']))
            attributed_tail = airframe.get('registration', tail)
            if not isinstance(attributed_tail, str) or not compatible_registration(tail, attributed_tail):
                known.update(address for address in claims if address)
                continue
        known.update(address for address in claims if address)
        if not claims or '' in claims or len(set(claims)) != 1:
            continue
        address = claims[0]
        candidates.setdefault(address, []).append(tail)
        by_registration.setdefault(compact, set()).add(address)
    result = {address: tails[0] for address, tails in candidates.items()
              if all(compatible_registration(tails[0], tail) for tail in tails)
              and len(by_registration[compact_registration(tails[0])]) == 1}
    aliases = {compact: tails[0] for compact, tails in aliases.items()
               if all(compatible_registration(tails[0], tail) for tail in tails)}
    return result, known - set(result), by_registration, aliases


class AircraftSession:
    """Observations from one file/live stream, with independent identity clocks."""
    def __init__(self, identity_age=21600, flight_age=1800, link_age=900, max_aircraft=1024):
        if min(identity_age, flight_age, link_age, max_aircraft) <= 0:
            raise ValueError('VDL2 association limits must be positive')
        self.identity_age, self.flight_age, self.link_age = identity_age, flight_age, link_age
        self.max_aircraft = max_aircraft
        self._catalog = None
        self.addresses, self.ambiguous, self.by_registration, self.aliases = {}, set(), {}, {}
        self.reset()

    def reset(self):
        self.states = OrderedDict()
        self.source = None

    def observe(self, record, instant, catalog):
        if catalog is not self._catalog:
            self._catalog = catalog
            self.addresses, self.ambiguous, self.by_registration, self.aliases = catalog_addresses(catalog or {})
        vdl2, avlc = record['vdl2'], record['vdl2']['avlc']
        source = vdl2.get('station', '')
        result = {'notes': [], 'allow_fill': False}
        if not isinstance(source, str):
            return result
        if self.source is not None and source != self.source:
            self.reset()
        self.source = source
        endpoints = [avlc.get(key, {}) for key in ('src', 'dst')]
        aircraft = [endpoint for endpoint in endpoints if endpoint.get('type') == 'Aircraft']
        if len(aircraft) != 1:
            return result
        address = icao24(aircraft[0].get('addr'))
        if not address:
            return result
        result['icao24'] = address
        state = self.states.get(address, {})
        catalog_tail = self.addresses.get(address, '')
        acars = avlc.get('acars')
        trusted = isinstance(acars, dict) and acars.get('err') is False and acars.get('crc_ok') is True
        if trusted:
            for key in ('reg', 'flight', 'mode', 'label', 'blk_id', 'ack', 'msg_num', 'msg_num_seq',
                        'msg_text', 'sublabel', 'mfi', 'reassembly'):
                if key in acars and not isinstance(acars[key], str):
                    trusted = False
            if any(key in acars and type(acars[key]) is not bool for key in ('err', 'crc_ok', 'more')):
                trusted = False
        # A late frame cannot use an identity or link observed in its future.
        # Other aircraft's clocks are independent, so inter-channel jitter does
        # not erase their associations or manufacture a stream-wide rollback.
        if instant < state.get('last_event', instant):
            result['notes'].append('Out-of-order aircraft timestamp; recent identity/link associations not applied.')
            if catalog_tail and (acars is None or trusted):
                result.update(tail=catalog_tail, flight='', tail_source='offline aircraft catalog',
                              flight_source='', allow_fill=True)
            return result
        if state and instant - state.get('identified_at', instant) > self.identity_age:
            state = dict(state, tail='', flight='', flight_at=None)
        if state and state.get('flight_at') is not None and instant - state['flight_at'] > self.flight_age:
            state = dict(state, flight='', flight_at=None)
        previous = state.get('link')
        if previous and 0 <= instant - previous['timestamp'] <= self.link_age:
            result['previous_link'] = dict(previous)
        native_tail = registration(acars.get('reg')) if trusted else ''
        native_flight = flight_id(acars.get('flight')) if trusted else ''
        if native_tail == address:
            native_tail = ''
        if native_tail:
            canonical = self.aliases.get(compact_registration(native_tail))
            if canonical and compatible_registration(canonical, native_tail):
                native_tail = canonical
        ambiguous = address in self.ambiguous
        blocked = instant < state.get('blocked_until', -1)
        conflicts = []
        if native_tail:
            if catalog_tail:
                # Database identity wins for derived rows; a contradictory radio
                # frame stays visible as sent and cannot lend it a flight.
                if not compatible_registration(catalog_tail, native_tail):
                    state = dict(state, flight='', flight_at=None, flight_tail='', conflict=True)
                    result['notes'].append('On-air registration conflicts with the offline aircraft catalog; catalog identity retained for derived rows.')
                    result['current_conflict'] = True
                elif state.get('tail') and not compatible_registration(state['tail'], catalog_tail):
                    state = dict(state, tail='', flight='', flight_at=None, flight_tail='')
            elif not blocked and not ambiguous:
                if state.get('tail') and not compatible_registration(state['tail'], native_tail):
                    conflicts.append(address)
                for other, entry in self.states.items():
                    if other != address and entry.get('tail') and 0 <= instant - entry.get('identified_at', instant) <= self.identity_age and compatible_registration(entry['tail'], native_tail):
                        conflicts.extend((address, other))
                if self.by_registration.get(compact_registration(native_tail), set()) - {address}:
                    conflicts.append(address)
        if conflicts:
            for conflict in set(conflicts):
                self.states[conflict] = {'blocked_until': instant + self.identity_age, 'last_event': instant}
            state = self.states[address]
            blocked = True
        # A catalog match remains available even when stale/conflicting radio
        # observations were quarantined. Ambiguity is different from absence.
        if ambiguous:
            result['notes'].append('Ambiguous offline aircraft address association; inferred identity withheld.')
        elif blocked and not catalog_tail:
            result['notes'].append('Aircraft identity conflict; radio fallback registration/flight withheld for this address.')
        elif native_tail and not result.get('current_conflict'):
            state = dict(state, tail=native_tail, identified_at=instant)
        tail = catalog_tail or (state.get('tail', '') if not blocked and not ambiguous else '')
        if trusted and native_tail and native_flight and tail and compatible_registration(native_tail, tail) and not ambiguous and not result.get('current_conflict'):
            state = dict(state, flight=native_flight, flight_at=instant, flight_tail=tail)
        if state.get('flight') and (not tail or not compatible_registration(state.get('flight_tail', ''), tail)):
            state = dict(state, flight='', flight_at=None, flight_tail='')
        result['allow_fill'] = bool(not ambiguous and not result.get('current_conflict') and
                                    (catalog_tail or not blocked) and (acars is None or trusted))
        if result['allow_fill']:
            result.update(tail=tail, flight=state.get('flight', ''),
                          tail_source='offline aircraft catalog' if catalog_tail else 'recent valid ACARS fallback',
                          flight_source='recent compatible valid ACARS' if state.get('flight') else '')
            if state.get('identified_at') is not None:
                result['identity_age_seconds'] = instant - state['identified_at']
            if state.get('flight_at') is not None:
                result['flight_age_seconds'] = instant - state['flight_at']
        if state.get('conflict') and not result.get('current_conflict'):
            result['notes'].append('Earlier on-air identity conflicted with the catalog; no flight reused from that conflicting frame.')
        ground = next((endpoint for endpoint in endpoints if endpoint.get('type') == 'Ground station'), {})
        ground_address = icao24(ground.get('addr'))
        frequency = vdl2.get('freq')
        if type(frequency) is int and frequency > 0 and ground_address:
            state = dict(state, link={'timestamp': instant, 'frequency_hz': frequency, 'ground': ground_address})
        state['last_event'] = instant
        self.states[address] = state
        self.states.move_to_end(address)
        while len(self.states) > self.max_aircraft:
            self.states.popitem(last=False)
        return result

    def enrich(self, decoded, observation, catalog):
        """Apply only after assembly, copying its raw view to preserve its keys."""
        view = dict(decoded['raw'])
        inferred = []
        if observation.get('allow_fill'):
            tail_missing = decoded['kind'] != 'acars' or not view.get('tail', '').strip('. \x00')
            if tail_missing and observation.get('tail'):
                view['tail'] = observation['tail']
                inferred.append('registration from ' + observation['tail_source'])
            if not view.get('flight', '').strip(' \x00') and observation.get('flight'):
                view['flight'] = observation['flight']
                inferred.append('flight from ' + observation['flight_source'])
        decoded['raw'] = view
        tail = view.get('tail', '')
        key = tail if tail in (catalog or {}) else self.aliases.get(compact_registration(tail))
        link = decoded['fields'].get('vdl2', {}) if decoded['kind'] == 'acars' else decoded['fields']
        address_tail = any(isinstance(link.get(name), dict) and
                           str(link[name].get('addr', '')).upper() == tail.upper()
                           for name in ('src', 'dst'))
        named_tail = observation.get('allow_fill') and tail == observation.get('tail')
        decoded['metadata'] = ((catalog or {}).get(key, {})
                               if (not address_tail or named_tail) and
                               (not key or compatible_registration(key, tail)) else {})
        decoded['notes'].extend(observation.get('notes', []))
        if inferred:
            decoded['notes'].append('Display association for ICAO %s: %s; received fields unchanged.' % (
                observation['icao24'], '; '.join(inferred)))
        fields = decoded['fields'].setdefault('vdl2', {}) if decoded['kind'] == 'acars' else decoded['fields']
        fields['association'] = {key: value for key, value in observation.items()
                                 if key not in ('notes', 'previous_link', 'allow_fill')}
        return decoded
