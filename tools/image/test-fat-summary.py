#!/usr/bin/env python3
"""Exercise the production counter repair against real, disposable FAT32 images."""
from pathlib import Path
import struct
import subprocess
import tempfile

from fat_check import check_partitions

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / 'output/buildroot-arm64/host'
FSCK = HOST / 'sbin/fsck.fat'


def check(volume):
    return subprocess.run([str(FSCK), '-n', str(volume)], capture_output=True, text=True,
                          timeout=20)


with tempfile.TemporaryDirectory(prefix='pi-dos-fat-summary.') as temporary:
    work = Path(temporary)
    wrapper = work / 'repair.c'
    wrapper.write_text('''#include "fat_summary.h"
#include <stdio.h>
int main(int argc, char **argv) {
    char report[4096];
    if (argc == 3) return pi_dos_check_fat(argv[1]) == 0 ? 0 : 1;
    if (argc != 2) return 2;
    size_t n = fread(report, 1, sizeof(report)-1, stdin);
    report[n] = 0;
    return pi_dos_repair_fat_summary(argv[1], report) ? 0 : 1;
}
''')
    binary = work / 'repair'
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-I' + str(ROOT / 'src/init'), str(wrapper),
                    '-DPI_DOS_FSCK_FAT="' + str(FSCK) + '"',
                    '-DPI_DOS_STORAGE_TTY="' + str(work / 'no-tty') + '"',
                    str(ROOT / 'src/init/fat_summary.c'),
                    str(ROOT / 'src/init/storage_log.c'), '-o', str(binary)], check=True)
    volume = work / 'data.vfat'
    with volume.open('wb') as stream:
        stream.truncate(64 * 1024**2)
    subprocess.run([str(HOST / 'sbin/mkfs.fat'), '-F', '32', '-n', 'PI-DOS', str(volume)],
                   check=True, capture_output=True)
    assert check(volume).returncode == 0
    with volume.open('rb') as stream:
        boot = stream.read(512)
    info_offset = struct.unpack_from('<H', boot, 48)[0] * 512
    with volume.open('r+b') as stream:
        stream.seek(info_offset + 488)
        free = struct.unpack('<I', stream.read(4))[0]
        stream.seek(info_offset + 488)
        stream.write(struct.pack('<I', free + 2))
    before = volume.read_bytes()
    result = check(volume)
    assert result.returncode == 1 and 'Free cluster summary wrong' in result.stdout

    def repair(report):
        return subprocess.run([str(binary), str(volume)], input=report,
                              text=True, timeout=5).returncode

    # A damaged/truncated/foreign diagnostic must never authorize a write.
    for report in (result.stdout + 'Other error\n', result.stdout[:100],
                   result.stdout.replace('4.2', '9.9'),
                   result.stdout.replace(str(volume), '/dev/another-device'),
                   result.stdout.replace('Leaving filesystem unchanged.',
                                         'FATs differ.\nLeaving filesystem unchanged.')):
        assert repair(report) == 1
        assert volume.read_bytes() == before
    with volume.open('r+b') as stream:
        stream.seek(info_offset)
        stream.write(b'BAD!')
    invalid = volume.read_bytes()
    assert repair(result.stdout) == 1 and volume.read_bytes() == invalid
    volume.write_bytes(before)
    assert repair(result.stdout) == 0
    after = volume.read_bytes()
    assert after[:info_offset + 488] == before[:info_offset + 488]
    assert after[info_offset + 492:] == before[info_offset + 492:]
    assert struct.unpack_from('<I', after, info_offset + 488)[0] == free
    assert check(volume).returncode == 0
    assert repair(result.stdout) == 1, 'Stale diagnostic reused after repair'
    volume.write_bytes(before)
    pipeline = subprocess.run([str(binary), str(volume), 'check'],
                              capture_output=True, text=True, timeout=10)
    assert pipeline.returncode == 0, pipeline.stderr
    assert 'Corrected stale FAT32' in pipeline.stderr
    assert volume.read_bytes() == after and check(volume).returncode == 0

    # A real orphan chain plus a stale count must keep recovery handling.
    volume.write_bytes(before)
    reserved = struct.unpack_from('<H', boot, 14)[0]
    fat_sectors = struct.unpack_from('<I', boot, 36)[0]
    with volume.open('r+b') as stream:
        for index in range(2):
            stream.seek((reserved + index * fat_sectors) * 512 + 100 * 4)
            stream.write(struct.pack('<I', 0x0fffffff))
    damaged = volume.read_bytes()
    damaged_check = check(volume)
    assert damaged_check.returncode != 0
    assert repair(damaged_check.stdout) == 1 and volume.read_bytes() == damaged
    pipeline = subprocess.run([str(binary), str(volume), 'check'],
                              capture_output=True, text=True, timeout=10)
    assert pipeline.returncode == 1 and volume.read_bytes() == damaged

    # Final-image checking must inspect the embedded bytes, rejecting stale
    # counters even when other staging files might be clean.
    disk = work / 'sdcard.img'
    disk.write_bytes(bytes(512) + after)
    partitions = [{'start_sector': 1, 'sectors': len(after) // 512}]
    check_partitions(disk, partitions, FSCK)
    with disk.open('r+b') as stream:
        stream.seek(512 + info_offset + 488)
        stream.write(struct.pack('<I', free + 2))
    try:
        check_partitions(disk, partitions, FSCK)
    except RuntimeError as error:
        assert 'Free cluster summary wrong' in str(error)
    else:
        raise AssertionError('Final-image check accepted a stale counter')
    print('PASS: counter-only correction, clean recheck, byte preservation, invalid '
          'metadata/extra errors rejected, and final-image filesystem gate.')
