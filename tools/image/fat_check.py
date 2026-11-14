"""Read-only filesystem checks of the partitions embedded in the final image."""
from pathlib import Path
import subprocess
import tempfile


def check_partitions(disk, partitions, fsck):
    with tempfile.TemporaryDirectory(prefix='pi-dos-final-fat.') as temporary:
        with Path(disk).open('rb') as source:
            for index, partition in enumerate(partitions, 1):
                volume = Path(temporary) / f'partition-{index}.vfat'
                source.seek(partition['start_sector'] * 512)
                remaining = partition['sectors'] * 512
                with volume.open('wb') as target:
                    while remaining:
                        data = source.read(min(1024 * 1024, remaining))
                        if not data:
                            raise RuntimeError(f'Truncated image partition {index}')
                        target.write(data)
                        remaining -= len(data)
                result = subprocess.run([str(fsck), '-n', str(volume)],
                                        capture_output=True, text=True, timeout=300)
                if result.returncode:
                    raise RuntimeError(f'Final image partition {index} failed FAT check '
                                       f'({result.returncode}):\n{result.stdout}{result.stderr}')
                volume.unlink()
