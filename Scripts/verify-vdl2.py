"""Verify the private VDL2 build with upstream recorded IQ; never enumerate USB."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import wave

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--decoder', type=Path, required=True)
parser.add_argument('--recording', type=Path, required=True)
parser.add_argument('--driver', type=Path, required=True)
parser.add_argument('--report', type=Path, required=True)
args = parser.parse_args()
version = subprocess.run([str(args.decoder), '--version'], capture_output=True, text=True, check=True)
help_result = subprocess.run([str(args.decoder), '--help'], capture_output=True, text=True, check=True)
if '--rtlsdr' not in help_result.stderr:
    raise SystemExit('dumpvdl2 was compiled without RTL-SDR support.')
libraries = subprocess.check_output(['/usr/bin/otool', '-L', str(args.decoder)], text=True)
if str(args.driver.resolve()) not in libraries:
    raise SystemExit('dumpvdl2 is not linked to the private copy of the installed V4 driver.')
subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(args.driver)], check=True)
with wave.open(str(args.recording), 'rb') as source:
    # Upstream's model IQ has a nominal audio WAV header (44100 Hz); its actual
    # IQ sample rate is 1050000 Hz, as the filename and upstream CI specify.
    if (source.getnchannels(), source.getsampwidth()) != (2, 2):
        raise SystemExit('Unexpected upstream IQ recording format.')
    samples = source.readframes(source.getnframes())
with tempfile.TemporaryDirectory(prefix='vdl2-verification-') as directory:
    iq_path = Path(directory) / 'recorded-iq.s16le'
    iq_path.write_bytes(samples)
    result = subprocess.run([str(args.decoder), '--iq-file', str(iq_path),
                             '--sample-format', 'S16_LE', '--oversample', '10',
                             '--output', 'decoded:json:file:path=-', '--utc'],
                            capture_output=True, text=True, check=True, timeout=30)
frames = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
if not frames:
    raise SystemExit('Upstream recorded IQ produced no decoded VDL2 frames: ' + result.stderr)
for frame in frames:
    raw_hex = frame['vdl2']['avlc']['raw_frame']
    raw_frame = bytes.fromhex(raw_hex)
    if len(raw_frame) < 11 or raw_hex != raw_frame.hex():
        raise SystemExit('Missing or invalid original AVLC frame in decoder JSON.')
    # Validate the bytes independently of the decoder's JSON encoding: AVLC
    # frames include their original CRC-16/X-25 FCS and must have this residue.
    crc = 0xffff
    for octet in raw_frame:
        crc ^= octet
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    if crc != 0xf0b8:
        raise SystemExit('Original AVLC frame bytes failed the FCS check.')
report = {'source': 'upstream recorded IQ (not live reception)',
          'version': version.stderr.strip(), 'decoded_frames': len(frames),
          'verified': ['RTL-SDR support', 'private V4 driver linkage', 'driver signature',
                       'recorded IQ decoding', 'JSON raw AVLC frame bytes and FCS']}
args.report.parent.mkdir(parents=True, exist_ok=True)
args.report.with_name('vdl2-upstream.jsonl').write_text(result.stdout)
args.report.write_text(json.dumps(report, indent=2) + '\n')
print(f'Verified VDL2 build: {len(frames)} recorded frames; no SDR opened.')
