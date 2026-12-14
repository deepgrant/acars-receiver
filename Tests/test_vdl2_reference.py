"""Offline VDL2 names; authored identifiers only, no receiver access."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Scripts'))
from vdl2_reference import airport_name, station_name


class Vdl2ReferenceTests(unittest.TestCase):
    def test_destination_airports_have_short_readable_names(self):
        expected = {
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
        for code, name in expected.items():
            with self.subTest(code=code):
                self.assertEqual(airport_name(code), name)
                self.assertTrue(name.isascii())
                self.assertNotIn(code, name)
                self.assertNotIn('(', name)
                self.assertNotIn(')', name)

    def test_only_verified_ground_station_associations_are_named(self):
        expected = {'1134DA': 'KBOS', '213E65': 'KBOS', '213E78': 'KBOS',
                    '213E79': 'KBOS', '211197': 'KBDL', '211E45': 'KBGR'}
        for address, airport in expected.items():
            with self.subTest(address=address):
                self.assertEqual(station_name(address), airport_name(airport))
                self.assertNotIn(address, station_name(address))

    def test_names_accept_case_and_surrounding_whitespace(self):
        self.assertEqual(airport_name(' ktpa\t'), 'Tampa International')
        self.assertEqual(station_name(' 213e65\n'), 'Boston Logan International')

    def test_unknown_and_partial_identifiers_are_not_guessed(self):
        for code in ('', 'KZZZ', 'TPA', 'KBOS KTPA', 'KBOS-extra'):
            with self.subTest(code=code):
                self.assertEqual(airport_name(code), '')
        for address in ('', '1129FA', 'FFFFFF', '213E', '213E66', '0x213E65'):
            with self.subTest(address=address):
                self.assertEqual(station_name(address), '')


if __name__ == '__main__':
    unittest.main()
