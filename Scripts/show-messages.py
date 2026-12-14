#!/usr/bin/env python3
"""Display saved ACARS JSONL or an owned decoder's JSON stdout as ASCII."""
import argparse
import os
from pathlib import Path
import shutil
import sys

from acars_messages import DEFAULT_CATALOG, ROOT, TextTable, ascii_text, load_catalog
from acars_console import DisplayArgumentParser, requested_color, show_line, show_live
from acars_reports import AircraftReportSession


def show_files(paths, table, catalog):
    files = []
    for path in paths:
        if path.is_dir():
            members = sorted(path.glob('*.jsonl'))
            if not members:
                raise ValueError('No JSONL files in ' + str(path))
            files.extend(members)
        else:
            files.append(path)
    table.header('saved input (not live reception)')
    invalid = 0
    for path in files:
        # A new file is a provenance boundary, even when adjacent files contain
        # similarly numbered fragments. Never silently splice across inputs.
        session = AircraftReportSession()
        table.line('Source: ' + str(path))
        with path.open('rb') as stream:
            for number, line in enumerate(stream, 1):
                if not show_line(line, '%s:%d' % (path, number), table, catalog, session):
                    invalid += 1
    table.line('%d received blocks displayed; %d invalid input lines.' % (table.count, invalid))
    return 1 if invalid else 0


def main():
    parser = DisplayArgumentParser(description=__doc__)
    parser.error_mode = requested_color(sys.argv[1:])
    parser.add_argument('inputs', nargs='*', type=Path, help='JSONL files or directories; defaults to the fixed reference')
    parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--width', type=int, default=max(60, shutil.get_terminal_size((80, 24)).columns))
    parser.add_argument('--details', action='store_true', help='show profile, parsed fields, catalog attribution and raw JSON')
    parser.add_argument('--color', choices=('auto', 'always', 'never'), default='auto',
                        help='red aircraft alerts/input errors; auto detects the original terminal')
    parser.add_argument('--command', nargs=argparse.REMAINDER, help='owned JSON-producing launcher (used by Gradle receive)')
    opts = parser.parse_args()
    parser.error_mode = opts.color
    if opts.width < 60:
        parser.error('--width must be at least 60')
    if opts.command is not None and (not opts.command or opts.inputs):
        parser.error('--command requires a program and cannot be combined with saved input')
    try:
        catalog = load_catalog(opts.catalog)
        table = TextTable(sys.stdout, opts.width, opts.details, color=opts.color)
        if opts.command:
            return show_live(opts.command, table, catalog)
        return show_files(opts.inputs or [ROOT / 'docs/acars_20261012.reference.jsonl'], table, catalog)
    except BrokenPipeError:
        # Avoid another exception from Python's stdout flush during shutdown.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
    except (OSError, ValueError) as error:
        parser.error(ascii_text(error))


if __name__ == '__main__':
    sys.exit(main())
