"""Shared ASCII console arguments and owned decoder process lifecycle."""
import argparse
import os
import selectors
import signal
import subprocess
import sys
import time

from acars_messages import RED, RESET, ascii_text, color_enabled, decode_frame, parse_line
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


def show_live(command, table, catalog, line_handler=show_line):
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
                        invalid += not line_handler(buffer, 'decoder stdout (final line)', table, catalog, session)
                        buffer = b''
                    # A decoder with closed output cannot provide the display.
                    # Reap it rather than leaving an invisible receiver behind.
                    output_closed = time.monotonic()
                    continue
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    invalid += not line_handler(line + b'\n', 'decoder stdout', table, catalog, session)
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


