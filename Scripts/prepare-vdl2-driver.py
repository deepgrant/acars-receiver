"""Copy the installed V4 driver into a private VDL2 prefix; never open the SDR."""
import argparse
from pathlib import Path
import shutil
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--bundle', type=Path, required=True)
parser.add_argument('--prefix', type=Path, required=True)
args = parser.parse_args()
destination = args.prefix / 'lib'
destination.mkdir(parents=True, exist_ok=True)
for name in ('librtlsdr.0.dylib', 'libusb-1.0.0.dylib'):
    source = args.bundle / 'lib' / name
    if not source.is_file():
        raise SystemExit(f'Missing installed receiver library: {source}. Run ./gradlew buildReceiver first.')
    shutil.copy2(source, destination / name)
driver = destination / 'librtlsdr.0.dylib'
# The standalone driver uses @loader_path for its install ID. A private absolute
# ID allows a decoder in a separate build directory to link it without changing
# any installed receiver files. Its libusb reference remains relative.
subprocess.run(['/usr/bin/install_name_tool', '-id', str(driver.resolve()), str(driver)], check=True)
subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(driver)], check=True)
