#!/usr/bin/env python3
"""Display saved ACARS JSONL or an owned decoder's JSON stdout as ASCII."""
import argparse
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import time

from acars_messages import (DEFAULT_CATALOG, ROOT, RED, RESET, TextTable, ascii_text, color_enabled,
                            decode_frame, load_catalog, parse_line)
from acars_reports import AircraftReportSession


class DisplayArgumentParser(argparse.ArgumentParser):
    error_mode = 'auto'

    def error(self, message):
        self.print_usage(sys.stderr)
        text = '%s: error: %s' % (self.prog, ascii_text(message))
        if color_enabled(self.error_mode, sys.stderr, 'stderr'):
            text = RED + text + RESET
        self.exit(2, text + '\n')


def requested_color(arguments):
    """Read only formatter options so early argument errors honor forced color."""
    mode = 'auto'
    for index, argument in enumerate(arguments):
        if argument == '--command':
            break
        if argument.startswith('--color='):
            candidate = argument.partition('=')[2]
        elif argument == '--color' and index + 1 < len(arguments):
            candidate = arguments[index + 1]
        else:
            continue
        if candidate in ('auto', 'always', 'never'):
            mode = candidate
    return mode


def show_line(line, location, table, catalog, session=None):
    if not line.strip():
        return True
    try:
        decoded = decode_frame(parse_line(line), catalog)
        if session is not None:
            decoded = session.process(decoded, location)
        table.write(decoded)
        return True
    except (ValueError, UnicodeError) as error:
        if session is not None:
            session.reset()
        table.error('Input error: %s: %s' % (location, error))
        return False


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


def show_live(command, table, catalog):
    """Own and reap just this launcher/decoder group, including on pipe failure."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE,
                               env=dict(os.environ, ACARS_STDOUT_FORMAT='json'),
                               start_new_session=True)
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    stopping = None
    requested_stop = False
    escalated = False
    old_handlers = {}
    invalid = 0
    buffer = b''
    output_closed = None
    output_failed = False
    session = AircraftReportSession()

    def send_owned(signum):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signum)
            except ProcessLookupError:
                pass

    def stop(signum, unused_frame=None):
        nonlocal stopping, requested_stop
        requested_stop = True
        if stopping is None:
            stopping = time.monotonic()
        send_owned(signum)

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            old_handlers[signum] = signal.signal(signum, stop)
        table.header('live reception; stop with Control-C')
        while selector.get_map() or process.poll() is None:
            # Allow normal exit/reaping after EOF before treating closed output
            # as a failure. This must not turn a decoder failure into success.
            if output_closed is not None and stopping is None and process.poll() is None and time.monotonic() - output_closed >= 0.3:
                output_failed = True
                table.error('Receiver error: decoder closed JSON output while still running; stopping owned process.')
                stopping = time.monotonic()
                send_owned(signal.SIGTERM)
            if stopping is not None:
                elapsed = time.monotonic() - stopping
                if elapsed >= 10:
                    send_owned(signal.SIGKILL)
                elif elapsed >= 5 and not escalated:
                    send_owned(signal.SIGTERM)
                    escalated = True
            for key, _ in selector.select(timeout=0.2):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    if buffer:
                        invalid += not show_line(buffer, 'decoder stdout (final line)', table, catalog, session)
                        buffer = b''
                    # A decoder with closed output cannot provide the display.
                    # Reap it rather than leaving an invisible receiver behind.
                    output_closed = time.monotonic()
                    continue
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    invalid += not show_line(line, 'decoder stdout', table, catalog, session)
        code = process.wait()
        table.line('%d received blocks displayed; %d invalid output lines.' % (table.count, invalid))
        if code != 0 and not requested_stop:
            table.error('Receiver error: process exited with code %d.' % code)
        if output_failed and code == 0:
            return 1
        if requested_stop and code in (0, -signal.SIGINT, -signal.SIGTERM):
            return 1 if invalid else 0
        return (code if code >= 0 else 128 - code) or (1 if invalid else 0)
    finally:
        # Also runs when writing to a closed stdout pipe or parsing fails.
        if process.poll() is None:
            send_owned(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                send_owned(signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    send_owned(signal.SIGKILL)
                    process.wait()
        process.stdout.close()
        selector.close()
        for signum, handler in old_handlers.items():
            signal.signal(signum, handler)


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
