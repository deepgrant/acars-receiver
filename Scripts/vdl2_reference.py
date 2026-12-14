"""Small offline reference for names in the derived VDL2 console view.

Verified 2026-12-14; this is deliberately not a complete airport/station
directory. Unknown identifiers remain unknown. A station's airport association
does not identify a particular antenna, operator, or current radio coverage.
Nothing here performs a network lookup or modifies the received identifiers.

Airport identifiers/names: FAA AIM, Table 7-1-24, TWIP-Equipped Airports:
https://www.faa.gov/Air_traffic/publications/atpubs/aim_html/chap7_section_1.html
Additional airport identifiers/names: FAA Domestic Notices, airport Table 1:
https://www.faa.gov/AIR_TRAFFIC/PUBLICATIONS/domesticnotices/dom23001_gen.html

Four Boston ground-station airport associations: Airframes VDL2 directory:
https://app.airframes.io/vdl
213E65/213E78 -> KBOS and 211197 -> KBDL in this received-station report:
https://acars-vdl2.groups.io/g/main/topic/kalb_area_logs_gs_only/33024404
1134DA and 213E79 advertise KBOS airport coverage in this GSIF archive:
https://acars-vdl2.groups.io/g/main/topics?after=1581890796376725226&page=58
211E45 -> KBGR in this received-station report:
https://acars-vdl2.groups.io/g/main/topic/136_800_active_in_ne_us/33002167
"""

_AIRPORTS = {
    'KATL': 'Atlanta Hartsfield-Jackson International',
    'KBDL': 'Bradley International',
    'KBED': 'Bedford Hanscom Field',
    'KBGR': 'Bangor International',
    'KBOS': 'Boston Logan International',
    'KBWI': 'Baltimore/Washington International',
    'KCLT': 'Charlotte Douglas International',
    'KCVG': 'Cincinnati/Northern Kentucky International',
    'KDCA': 'Ronald Reagan Washington National',
    'KDEN': 'Denver International',
    'KDFW': 'Dallas/Fort Worth International',
    'KEWR': 'Newark Liberty International',
    'KIAD': 'Washington Dulles International',
    'KJFK': 'John F. Kennedy International',
    'KLAS': 'Las Vegas Harry Reid International',
    'KLGA': 'LaGuardia',
    'KMSP': 'Minneapolis/St. Paul International',
    'KORD': "Chicago O'Hare International",
    'KPHL': 'Philadelphia International',
    'KPWM': 'Portland International Jetport',
    'KTEB': 'Teterboro',
    'KTPA': 'Tampa International',
}

_STATIONS = {
    '1134DA': 'KBOS',
    '211197': 'KBDL',
    '211E45': 'KBGR',
    '213E65': 'KBOS',
    '213E78': 'KBOS',
    '213E79': 'KBOS',
}


def airport_name(code: str) -> str:
    """Return a short ASCII airport name, or '' for an unlisted identifier."""
    return _AIRPORTS.get(code.strip().upper(), '')


def station_name(address: str) -> str:
    """Return a verified station airport name, or '' for an unlisted address."""
    return airport_name(_STATIONS.get(address.strip().upper(), ''))
