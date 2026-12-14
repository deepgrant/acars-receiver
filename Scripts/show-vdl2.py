#!/usr/bin/env python3
"""Display native dumpvdl2 JSON with the shared ASCII ACARS formatter."""
import argparse
from decimal import Decimal, InvalidOperation
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

from acars_console import DisplayArgumentParser, requested_color, show_live
from acars_messages import DEFAULT_CATALOG, ROOT, ascii_text, load_catalog, parse_line
from acars_reports import AircraftReportSession
from vdl2_messages import RawLog, Vdl2Table, decode_vdl2, timestamp, xid_lines
from vdl2_session import AircraftSession


class Consumer:
    def __init__(self, all_frames=False, log=None):
        self.all_frames, self.log = all_frames, log
        self.received, self.hidden, self.acars = 0, 0, 0
        self.aircraft = AircraftSession()

    def __call__(self, line, location, table, catalog, session=None):
        if self.log is not None:
            self.log.write(line)
        if not line.strip():
            return True
        try:
            record = parse_line(line)
            instant = timestamp(record.get('vdl2', {})) if isinstance(record, dict) else None
            decoded = decode_vdl2(record, catalog, self.all_frames, instant=instant, defer_xid=True)
            observation = self.aircraft.observe(record, instant, catalog)
            self.received += 1
            if decoded is None:
                self.hidden += 1
                return True
            if decoded['kind'] == 'acars':
                self.acars += 1
                # Native completed/in-progress messages already belong to the
                # decoder's assembly context. Only original blocks may join the
                # existing independent #DFB application report session.
                if (session is not None and decoded['payload_interpretation_allowed']
                        and decoded['native_reassembly'] in ('', 'unknown', 'skipped')):
                    vdl2_fields = decoded['fields']['vdl2']
                    decoded = session.process(decoded, location)
                    decoded['fields']['vdl2'] = vdl2_fields
            decoded = self.aircraft.enrich(decoded, observation, catalog)
            if decoded['kind'] == 'xid':
                decoded['display_lines'] = xid_lines(record['vdl2'], decoded['xid_node'],
                                                     decoded['fields'], observation)
            decoded['source_location'] = location
            table.write(decoded)
            return True
        except (ValueError, UnicodeError) as error:
            self.aircraft.reset()
            if session is not None:
                session.reset()
            table.error('Input error: %s: %s' % (location, error))
            return False

    def summary(self, table):
        table.line('VDL2: %d valid native frames; %d ACARS displayed; %d link-only frames hidden.' % (
            self.received, self.acars, self.hidden))


def decoder_command(opts, parser):
    if opts.decoder is None or opts.probe is None:
        parser.error('live reception requires --decoder and --probe')
    if not math.isfinite(opts.gain):
        parser.error('--gain must be finite')
    frequencies = []
    try:
        for value in opts.frequencies or ['136.975']:
            number = Decimal(value)
            if not number.is_finite() or number <= 0:
                raise InvalidOperation()
            frequencies.append(format(number, 'f') + 'M')
    except InvalidOperation:
        parser.error('frequencies must be positive decimal MHz values')
    count = int(subprocess.check_output([str(opts.probe), '--count'], text=True).strip())
    if count == 0:
        parser.error('No RTL-SDR detected.')
    if count > 1 and opts.device is None:
        parser.error('Multiple receivers detected. Select the spare receiver with -Pdevice or SDR_DEVICE.')
    return [str(opts.decoder), '--rtlsdr', opts.device or '0', '--gain', str(opts.gain),
            '--correction', str(opts.ppm), '--bias', '0', '--station-id', opts.station,
            '--output', 'decoded:json:file:path=-', '--utc', *frequencies]


def main():
    parser = DisplayArgumentParser(description=__doc__)
    parser.error_mode = requested_color(sys.argv[1:])
    parser.add_argument('frequencies', nargs='*', help='live receiver channels in decimal MHz')
    parser.add_argument('--input', action='append', type=Path, help='saved native JSONL file/directory; repeatable, no SDR')
    parser.add_argument('--decoder', type=Path)
    parser.add_argument('--probe', type=Path)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'outputs/acars-macos-arm64/data/vdl2')
    parser.add_argument('--device')
    parser.add_argument('--station', default='MA-ACARS')
    parser.add_argument('--ppm', type=int, default=0)
    parser.add_argument('--gain', type=float, default=49.6)
    parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--width', type=int, default=max(60, shutil.get_terminal_size((80, 24)).columns))
    parser.add_argument('--details', action='store_true')
    parser.add_argument('--color', choices=('auto', 'always', 'never'), default='auto')
    parser.add_argument('--all-frames', action='store_true', help='also display empty ACARS ACKs and link-only frames')
    parser.add_argument('--command', nargs=argparse.REMAINDER, help='owned JSON producer for replay/testing; no SDR probe')
    opts = parser.parse_args()
    parser.error_mode = opts.color
    if opts.width < 60:
        parser.error('--width must be at least 60')
    if opts.input and (opts.command is not None or opts.frequencies or opts.decoder or opts.probe):
        parser.error('--input cannot be combined with a live decoder, command or frequencies')
    if opts.command is not None and (not opts.command or opts.frequencies or opts.decoder or opts.probe):
        parser.error('--command requires a program and cannot be combined with a decoder, probe or frequencies')
    try:
        catalog = load_catalog(opts.catalog)
        table = Vdl2Table(sys.stdout, opts.width, opts.details, color=opts.color, all_frames=opts.all_frames)
        if opts.input:
            consumer = Consumer(opts.all_frames)
            table.header('saved native input (not live reception)')
            invalid = 0
            for path in opts.input:
                members = sorted(path.glob('*.jsonl')) if path.is_dir() else [path]
                if not members:
                    raise ValueError('No JSONL files in ' + str(path))
                for member in members:
                    consumer.aircraft.reset()
                    session = AircraftReportSession()
                    table.line('Source: ' + str(member))
                    with member.open('rb') as stream:
                        for number, line in enumerate(stream, 1):
                            invalid += not consumer(line, '%s:%d' % (member, number), table, catalog, session)
            consumer.summary(table)
            return 1 if invalid else 0
        command = opts.command or decoder_command(opts, parser)
        log = RawLog(opts.data_dir)
        consumer = Consumer(opts.all_frames, log)
        try:
            table.line('Native VDL2 JSON: %s (daily UTC)' % opts.data_dir)
            result = show_live(command, table, catalog, line_handler=consumer)
            consumer.summary(table)
            return result
        finally:
            log.close()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(ascii_text(error))


if __name__ == '__main__':
    sys.exit(main())
