#!/usr/bin/env python3
"""Check the shared Raspberry Pi ARM64 image; this is not a hardware boot test."""
import hashlib
import argparse
import configparser
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from vga666 import analog_edid, boot_arguments
from fat_check import check_partitions

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/buildroot-arm64'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--diagnostic', action='store_true')
    diagnostic = parser.parse_args().diagnostic
    images = OUT / 'images'
    target = OUT / 'target'
    buildroot = (OUT / '.config').read_text()
    locales = re.search(r'^BR2_GENERATE_LOCALE="(.*)"$', buildroot, re.M)
    require(locales and 'C.UTF-8' in locales.group(1).split(),
            'USB label tools require the C.UTF-8 locale')
    require('BR2_cortex_a53=y\n' in buildroot and 'BR2_cortex_a76=y\n' not in buildroot,
            'Userspace must use the common Cortex-A53 instruction baseline')
    for name in ('init', 'pi-dos/pi-dos'):
        data = (target / name).read_bytes()[:20]
        require(data[:5] == b'\x7fELF\x02' and struct.unpack_from('<H', data, 18)[0] == 183,
                f'{name} is not ELF64 AArch64')
    with (images / 'rootfs.cpio').open('rb') as stream:
        names = subprocess.check_output(['cpio', '-it', '--quiet'], stdin=stream, text=True).splitlines()
    names = {name.removeprefix('./') for name in names}
    for name in ('init', 'pi-dos/pi-dos', 'pi-dos/pi-dos.conf', 'pi-dos/PIDOS.CFG',
                 'pi-dos/AUTOEXEC.BAT', 'pi-dos/CONFIG.SYS',
                 'pi-dos/network-dns', 'sbin/dhcpcd', 'usr/sbin/chronyd',
                 'etc/dhcpcd.conf', 'etc/chrony.conf', 'etc/resolv.conf', 'var/run',
                 'pi-dos/drivez/BIN/ARJ.EXE', 'pi-dos/drivez/BIN/PIDOSCFG.EXE', 'dev/console',
                 'sbin/fsck.fat', 'sbin/fatlabel', 'usr/sbin/exfatlabel', 'usr/lib/locale/locale-archive',
                 'usr/lib/gconv/IBM437.so',
                 'lib/firmware/edid/dac-crt.bin', 'lib/firmware/edid/vga666.bin'):
        require(name in names, f'Missing initramfs file: {name}')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_init = subprocess.check_output(['cpio', '-i', '--to-stdout', '--quiet', 'init'], stdin=stream)
    require(packed_init == (target / 'init').read_bytes(), 'Stale PID 1 in initramfs')
    require(b'MORE Z:\\SYSTEM\\STORAGE.TXT' in packed_init and
            b'Pi-DOS storage expansion - do not remove power.' in packed_init,
            'PID 1 lacks expansion progress or the RAM-only storage recovery report')
    require(b'DOS CPU' in packed_init and b'DOS cycles' not in packed_init,
            'PID 1 must show the DOS CPU model without a cycles row')
    require(b'DOS Voodoo' in packed_init and b'Regional   : Keyboard' in packed_init,
            'PID 1 lacks the Voodoo status or regional footer')
    require(b'DOS sound' in packed_init and b'DOS MIDI' in packed_init and b'DOS audio' not in packed_init,
            'PID 1 lacks the updated sound/MIDI boot rows')
    setup_name = 'pi-dos/drivez/BIN/PIDOSCFG.EXE'
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_setup = subprocess.check_output([
            'cpio', '-i', '--to-stdout', '--quiet', setup_name], stdin=stream)
    require(packed_setup.startswith(b'MZ') and packed_setup ==
            (ROOT / 'br2-external/board/raspberrypi/dos/PIDOSCFG.EXE').read_bytes(),
            'Bundled PIDOSCFG.EXE missing/stale in initramfs')
    for profile in (b'386-33', b'486-66', b'pentium-75', b'pentium-120'):
        require(profile in packed_setup and profile in packed_init,
                'Setup or PID 1 lacks CPU profile: ' + profile.decode())
    for profile in (b'pentium-133', b'mmx-166', b'mmx-200'):
        require(profile not in packed_setup and profile not in packed_init,
                'Setup or PID 1 still contains removed CPU profile: ' + profile.decode())
    require(b'Accept (F2)' in packed_setup and b'Cancel (Esc)' in packed_setup
            and b'Apply (F4)' not in packed_setup,
            'PIDOSCFG must use Accept/Cancel without a hardware Apply button')
    require(b'F3: page defaults.' in packed_setup,
            'PIDOSCFG lacks the F3 defaults shortcut hint')
    welcome_title = ('Welcome to Pi-DOS ' + (ROOT / 'VERSION').read_text().strip()).encode('ascii')
    require(welcome_title + b'\0' in packed_setup and welcome_title + b' - keyboard and clock\0' in packed_setup
            and b'Save and reboot (F2)' in packed_setup
            and b'Keyboard typing test' in packed_setup and b'/FIRSTBOOT' in packed_setup,
            'PIDOSCFG lacks first-boot welcome and keyboard/clock review')
    require(b'Z:\\BIN\\PIDOSCFG.EXE /FIRSTBOOT\n' in packed_init and b'first_boot' in packed_init
            and b'IF ERRORLEVEL 10 CALL C:\\SYSTEM\\REBOOT.BAT\n' in packed_init,
            'PID 1 lacks first-boot setup and supervised reboot handling')
    require(b'first_boot=pending\r\n' in (target / 'pi-dos/PIDOS.CFG').read_bytes(),
            'Fresh installations must start with first-boot setup pending')
    require(b'cpu_default=pending\r\n' in (target / 'pi-dos/PIDOS.CFG').read_bytes()
            and b'SET PIDOS_CPU_DEFAULT=%s\n' in packed_init
            and all(label in packed_setup for label in
                    (b'(Pi 2/3 default)', b'(Pi 4 default)', b'(Pi 5 default)')),
            'Fresh installations must resolve and display board CPU defaults')
    require(b'Diagnostic logs' in packed_setup and b'Video card' in packed_setup,
            'PIDOSCFG lacks video/system configuration controls')
    require(b'MIDI output' in packed_setup and b'MIDI settings' in packed_setup,
            'PIDOSCFG lacks MIDI controls')
    require(b'DOS joystick type' in packed_setup and b'Poweroff shortcut' in packed_setup,
            'PIDOSCFG lacks Input controls')
    require(b'IPX tunnel' in packed_setup and b'Host Ethernet interface' in packed_setup
            and b'Windows for Workgroups drivers' in packed_setup,
            'PIDOSCFG lacks Network controls')
    for library in ('libSDL2_net-2.0.so', 'libslirp.so', 'libpcap.so'):
        require(any(library in name for name in names), 'Missing networking library: ' + library)
    for name in ('pi-dos/NETWORK.TXT', 'pi-dos/drivez/NETWORK/NETWORK.TXT',
                 'pi-dos/drivez/NETWORK/MTCP/DHCP.EXE', 'pi-dos/drivez/NETWORK/MTCP/FTP.EXE',
                 'pi-dos/drivez/NETWORK/MTCP/TELNET.EXE', 'pi-dos/drivez/NETWORK/MTCP/COPYING.TXT',
                 'pi-dos/drivez/NETWORK/MTCP/SOURCE.ZIP'):
        require(name in names, 'Missing networking tool/document: ' + name)
    require(b'WFWNET.BAT' in packed_init and b'NE2000.COM 0x60' in packed_init,
            'PID 1 lacks generated DOS/Windows networking launchers')
    setup_manifest = json.loads((ROOT /
        'br2-external/board/raspberrypi/dos/PIDOSCFG.build.json').read_text())
    require(hashlib.sha256(packed_setup).hexdigest() == setup_manifest['executable_sha256'],
            'PIDOSCFG.EXE does not match its build manifest')
    for source, expected in setup_manifest['source_sha256'].items():
        require(digest(ROOT / source) == expected, 'PIDOSCFG sources changed; run make dos-config')
    for catalog in ('KEYBOARD.LST', 'COUNTRY.LST', 'TIMEZONE.LST'):
        name = 'pi-dos/drivez/BIN/' + catalog
        require(name in names, f'PIDOSCFG catalog missing: {catalog}')
        with (images / 'rootfs.cpio').open('rb') as stream:
            packed = subprocess.check_output([
                'cpio', '-i', '--to-stdout', '--quiet', name], stdin=stream)
        require(packed == (target / name).read_bytes() and b'\t' in packed,
                f'PIDOSCFG catalog empty/stale: {catalog}')
        if catalog == 'TIMEZONE.LST':
            require(b'Europe/Madrid\t' in packed and b'Asia/Tokyo\t' in packed,
                    'Missing installed timezone selections')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_edid = subprocess.check_output([
            'cpio', '-i', '--to-stdout', '--quiet', 'lib/firmware/edid/dac-crt.bin'], stdin=stream)
    require(packed_edid == (ROOT / 'dac-crt.bin').read_bytes(), 'Missing/stale CRT EDID in initramfs')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_vga_edid = subprocess.check_output(['cpio', '-i', '--to-stdout', '--quiet',
            'lib/firmware/edid/vga666.bin'], stdin=stream)
    require(packed_vga_edid == analog_edid(packed_edid), 'Missing/stale analog VGA666 mode list')
    require(len(packed_edid) >= 128 and len(packed_edid) == (packed_edid[126] + 1) * 128
            and packed_edid[:8] == bytes.fromhex('00 ff ff ff ff ff ff 00')
            and all(sum(packed_edid[i:i + 128]) % 256 == 0
                    for i in range(0, len(packed_edid), 128)), 'Invalid packed CRT EDID')
    require(packed_edid[18] == 1 and packed_edid[19] >= 3 and packed_edid[20] & 0x80,
            'CRT EDID must be digital EDID 1.3+ for Linux HDMI/audio capability parsing')
    default_path = r'C:\PROGRAMS\TOOLS;C:\SYSTEM;Z:\;Z:\SYSTEM;Z:\DOS;Z:\BIN;Z:\TEXTUTIL'
    require(('SET PATH=' + default_path).encode() in packed_init, 'Default DOS PATH is incomplete')
    require(len(default_path + r';Z:\NETWORK;Z:\NETWORK\MTCP;C:\WINDOWS') <= 127,
            'Default PATH leaves no room for Windows 3.1 Setup')
    require(b'SET TEMP=C:\\TEMP\nSET TMP=C:\\TEMP\n' in packed_init,
            'PID 1 lacks the default DOS temporary directory')
    require(b'/dosdata/SYSTEM/PIDOS.CFG' in packed_init,
            'PID 1 does not load the editable DOSBox configuration')
    require(b'[devices]\nRUN=Z:\\SYSTEM\\PISYSTEM.COM\n' in packed_init and
            b'/run/pidos-dos.conf' in packed_init,
            'PID 1 lacks early C: registration and writable CONFIG.SYS import')
    require(b'audio_output' in packed_init and b'bcm2835-audio' in packed_init,
            'PID 1 lacks the physical audio output selector; rebuild pi-dos-init')
    require(b'/dosdata/SYSTEM/DOSBOX.CFG' not in packed_init,
            'PID 1 still supports the obsolete DOSBOX.CFG path')
    for value in (b'PI_DOS_DIAGNOSTICS', b'/dev/kmsg',
                  b'/dosdata/SYSTEM/BOOT.LOG', b'/dosdata/SYSTEM/RUNTIME.LOG'):
        require(value in packed_init, 'PID 1 lacks diagnostic file logging support')
    require(b'Z:\\SYSTEM\\PISYSTEM.COM\n' in packed_init and b'PI_DOS_SYSTEM_STORAGE' in packed_init,
            'PID 1 lacks the managed root C: startup')
    require(b'/dosdata/c' not in packed_init and b'MOUNT C ' not in packed_init,
            'PID 1 still uses the old C: directory or editable mount command')
    require(b'/dosdata/d' not in packed_init,
            'PID 1 still creates or mounts the obsolete D: data directory')
    require(b'C:\\SYSTEM\\RUNTIME' not in (target / 'pi-dos/pi-dos').read_bytes(),
            'Reverted runtime-launcher patch is still present in the image')
    require(b'PI_DOS_DIAGNOSTICS' in (target / 'pi-dos/pi-dos').read_bytes(),
            'Runtime lacks unified video diagnostics; clean and rebuild pi-dos-runtime')
    require(b'/dosdata/SYSTEM/VIDEO.LOG' in (target / 'pi-dos/pi-dos').read_bytes() and
            b'/dosdata/c/SYSTEM/VIDEO.LOG' not in (target / 'pi-dos/pi-dos').read_bytes(),
            'Runtime video log must use SYSTEM at the PI-DOS volume root')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_runtime = subprocess.check_output(
            ['cpio', '-i', '--to-stdout', '--quiet', 'pi-dos/pi-dos'], stdin=stream)
    require(packed_runtime == (target / 'pi-dos/pi-dos').read_bytes(), 'Stale runtime in initramfs')
    for obsolete in (b'/dosdata/c/', b'/dosdata/d/'):
        require(obsolete not in packed_runtime,
                'Runtime still references an obsolete data directory: ' + obsolete.decode())
    for value in (b'PI_DOS_CONTROLLER_LAYOUT', b'PI_DOS_CONTROLLER_DIRECTION',
                  b'PI_DOS_CONTROLLER_SWAP_BUTTONS', b'PI_DOS_SHORTCUT_POWEROFF',
                  b'PI_DOS_SHORTCUT_PAUSE'):
        require(value in packed_runtime and value in packed_init,
                'Image lacks controller/shortcut configuration integration')
    for value in (b'trace_version=2', b'queue_us=', b'ioctl_us=', b'resume_us=', b'bInterval_hex='):
        require(value in packed_runtime, 'Runtime lacks detailed USB floppy diagnostics; rebuild pi-dos-runtime')
    require(b'reason=request_rejected' in packed_runtime and b'max_sectors=' in packed_runtime,
            'Runtime lacks bounded multi-track floppy I/O and fallback; rebuild pi-dos-runtime')
    require(b'unchanged_metadata=' in packed_runtime,
            'Runtime lacks USB floppy metadata write suppression; rebuild pi-dos-runtime')
    require(b'Pi-DOS USB floppy COPY: chunk_bytes=' in packed_runtime,
            'Runtime lacks the USB floppy COPY buffer policy; rebuild pi-dos-runtime')
    require(b'Pi-DOS USB floppy DPB: drive=' in packed_runtime,
            'Runtime lacks USB floppy DPB support for FORMAT; rebuild pi-dos-runtime')
    require(b'Z:\\SYSTEM\\PICDROM.COM\n' in packed_init and b'PI_DOS_USB_CDROM' in packed_init,
            'PID 1 lacks automatic USB CD-ROM startup; rebuild pi-dos-init')
    for value in (b'PICDROM.COM', b'USB CD-ROM D: automatic discovery enabled (digital audio)',
                  b'Pi-DOS USB CD-ROM: media=', b'USBCD'):
        require(value in packed_runtime, 'Runtime lacks USB CD-ROM/digital audio support; rebuild pi-dos-runtime')
    require(b'Z:\\SYSTEM\\PIUSB.COM\n' in packed_init and b'PI_DOS_USB_STORAGE' in packed_init and
            b'PI_DOS_DATA_DEVICE' in packed_init,
            'PID 1 lacks automatic USB storage startup/system-disk exclusion; rebuild pi-dos-init')
    for value in (b'PIUSB.COM', b'Pi-DOS USB storage:', b'/run/pi-dos-usb'):
        require(value in packed_runtime, 'Runtime lacks automatic USB filesystem drives; rebuild pi-dos-runtime')
    for value in (b'PISYSTEM.COM', b'PI_DOS_SYSTEM_STORAGE', b'Pi-DOS manages drive mappings.',
                  b'Type MOUNT to list available drives.', b'Not ready reading drive %c\n',
                  b'Unable to update volume label on drive %c:'):
        require(value in packed_runtime, 'Runtime lacks managed system drives; rebuild pi-dos-runtime')
    for value in (b'ZIPMOUNT.COM', b'ZIPMOUNT drive archive.zip [-ro]',
                  b'persistent .PFS overlay', b'PFSINFO/DELETE.DAT'):
        require(value in packed_runtime, 'Runtime lacks ZIP drives with persistent .PFS overlays; rebuild pi-dos-runtime')
    require(b'PI_DOS_SUPERVISED' in packed_init and
            b'system shortcut requested supervised' in packed_runtime,
            'Image lacks supervised system shortcuts')
    require(b'power button requested a clean poweroff' in packed_init and
            b'/run/pi-dos-stop' in (target / 'pi-dos/pi-dos').read_bytes(),
            'Image lacks the power-button listener or supervised quit-dialog bypass')
    for name in ('bin/sh', 'bin/busybox', 'sbin/init', 'usr/bin/bash', 'usr/sbin/sshd',
                 'usr/sbin/dropbear', 'sbin/e2fsck', 'sbin/resize2fs'):
        require(name not in names, f'Unexpected general-purpose runtime: {name}')
    basenames = {Path(name).name for name in names}
    # Catch host contamination and missing linked libraries before hardware boot.
    readelf = OUT / 'host/bin/aarch64-linux-readelf'
    for path in target.rglob('*'):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as stream:
            header = stream.read(20)
        if header[:4] != b'\x7fELF':
            continue
        require(header[4] == 2 and struct.unpack_from('<H', header, 18)[0] == 183,
                f'Non-AArch64 ELF in target: {path.relative_to(target)}')
        dynamic = subprocess.check_output([str(readelf), '-d', str(path)], text=True)
        if path == target / 'init':
            require('libfdisk.so' in dynamic, 'PID 1 lacks PI-DOS growth support')
            require('libparted-fs-resize.so' in dynamic, 'PID 1 lacks FAT32 growth support')
        for library in re.findall(r'\(NEEDED\).*\[(.*?)\]', dynamic):
            require(library in basenames, f'{path.name} requires missing library {library}')
        require(not re.search(r'\((?:RUNPATH|RPATH)\).*\[.*(?:/home/|/output/)', dynamic),
                f'Host build path in {path.name} library search path')
    require(any('libSDL2-2.0.so' in name for name in names), 'SDL2 library missing')
    require(any(name.endswith('/ld-linux-aarch64.so.1') for name in names), 'AArch64 dynamic loader missing')
    require(not any('libSDL3' in name for name in names), 'Unexpected SDL3 library')
    # Mesa 26 installs a combined libgallium instead of per-driver DRI symlinks.
    require(any('/libgallium-' in name and name.endswith('.so') for name in names), 'Mesa Gallium library missing')
    mesa_options = next((OUT / 'build').glob('mesa3d-*/buildroot-build/meson-info/intro-buildoptions.json'))
    drivers = next(option['value'] for option in json.loads(mesa_options.read_text())
                   if option['name'] == 'gallium-drivers')
    require('v3d' in drivers and 'vc4' in drivers, 'Mesa lacks Pi VC4/V3D drivers')
    require(any('libudev.so' in name for name in names), 'Daemon-free libudev missing')
    require(any('libfdisk.so' in name for name in names), 'PI-DOS expansion library missing')
    require(any('libblkid.so' in name for name in names), 'USB filesystem probing library missing')
    require(any('libparted-fs-resize.so' in name for name in names), 'FAT32 resizer missing')
    linux_dirs = list((OUT / 'build').glob('linux-*/.config'))
    require(len(linux_dirs) == 1, 'Cannot identify kernel build configuration')
    kernel = linux_dirs[0].read_text()
    require(b'Pi-DOS: USB floppy status polling endpoint' in (images / 'Image').read_bytes(),
            'Kernel lacks the shared UFI/CBI USB floppy polling cap; rebuild linux')
    for setting in ('ARM64_4K_PAGES', 'DEVTMPFS', 'VFAT_FS', 'EXFAT_FS', 'NLS_UTF8',
                    'MSDOS_PARTITION', 'EFI_PARTITION', 'USB_UAS', 'INPUT_EVDEV', 'KEYBOARD_GPIO',
                    'SIGNALFD', 'BINFMT_ELF', 'FUTEX', 'PROC_FS', 'SYSFS', 'TMPFS', 'UNIX98_PTYS', 'PRINTK',
                    'USB_HID', 'SCSI', 'BLK_DEV_SD', 'BLK_DEV_SR', 'USB_STORAGE',
                    'USB_DWCOTG', 'USB_DWC2', 'USB_DWC3', 'MMC_BCM2835',
                    'MMC_BCM2835_MMC', 'MMC_SDHCI_IPROC', 'MMC_SDHCI_BRCMSTB', 'PCIE_BRCMSTB',
                    'MFD_RP1', 'PINCTRL_RP1', 'DRM_VC4', 'DRM_V3D', 'DRM_RP1_DPI',
                    'DRM_SIMPLE_BRIDGE', 'DRM_DISPLAY_CONNECTOR', 'DRM_LOAD_EDID_FIRMWARE', 'SND_SOC',
                    'SND_USB_AUDIO', 'SND_RAWMIDI', 'SND_SEQUENCER', 'SND_SEQ_MIDI',
                    'SND_PROC_FS', 'BCM_VIDEOCORE', 'BCM2835_VCHIQ', 'SND_BCM2835',
                    'INET', 'PACKET', 'NETDEVICES', 'BCMGENET', 'MACB',
                    'USB_LAN78XX', 'USB_NET_SMSC95XX', 'RTC_HCTOSYS', 'RTC_DRV_RPI'):
        require(f'CONFIG_{setting}=y\n' in kernel, f'Required kernel option not built in: {setting}')
    for setting in ('IPV6', 'WLAN', 'WIRELESS', 'BT', 'MODULES', 'MEDIA_SUPPORT', 'FB_TFT', 'BTRFS_FS', 'BCACHEFS_FS'):
        require(f'CONFIG_{setting}=y\n' not in kernel, f'Unexpected kernel option: {setting}')
    for name, source in (('etc/dhcpcd.conf', 'configs/dhcpcd.conf'),
                         ('etc/chrony.conf', 'configs/chrony.conf')):
        require((target / name).read_bytes() == (ROOT / source).read_bytes(),
                f'Stale network configuration: {name}')
    require((target / 'etc/resolv.conf').is_symlink()
            and (target / 'etc/resolv.conf').readlink() == Path('/run/resolv.conf'),
            'DHCP DNS must use writable /run state')
    require((target / 'var/run').is_symlink()
            and (target / 'var/run').readlink() == Path('/run'),
            'dhcpcd requires /var/run -> /run for its PID file and control sockets')
    require('synchronize time=true\n' in (target / 'pi-dos/pi-dos.conf').read_text(),
            'DOSBox host clock synchronization is disabled')
    for zone in ('Etc/UTC', 'Europe/Madrid', 'Atlantic/Canary', 'America/New_York', 'Asia/Tokyo'):
        require((target / 'usr/share/zoneinfo' / zone).read_bytes().startswith(b'TZif'),
                f'Missing timezone data: {zone}')
    config = next((OUT / 'build').glob('pi-dos-runtime-*/config.h')).read_text()
    for setting in ('C_SDL2', 'C_DYNREC', 'C_FLUIDSYNTH', 'C_MT32',
                    'C_SDL2_NET', 'C_IPX', 'C_MODEM', 'C_SLIRP', 'C_PCAP'):
        require(f'#define {setting} 1' in config, f'Runtime missing {setting}')
    require('#define C_SDL3 1' not in config, 'Runtime unexpectedly uses SDL3')
    require('#define C_TARGETCPU ARMV8LE' in config, 'Runtime lacks ARM64 CPU backend')
    sdl = next((OUT / 'build').glob('sdl2-*/include/SDL_config.h')).read_text()
    for setting in ('HAVE_LIBUDEV_H', 'SDL_INPUT_LINUXEV', 'SDL_VIDEO_DRIVER_KMSDRM',
                    'SDL_VIDEO_OPENGL_ES2', 'SDL_AUDIO_DRIVER_ALSA'):
        require(f'#define {setting} 1' in sdl, f'SDL2 missing required backend: {setting}')
    with (images / 'Image').open('rb') as stream:
        header = stream.read(64)
    require(header[56:60] == b'ARMd', 'Missing ARM64 kernel Image header')
    require('rootfs.cpio' in kernel, 'Kernel is not configured for the embedded initramfs')
    trees = (ROOT / 'br2-external/board/raspberrypi/device-trees.txt').read_text().splitlines()
    for name in trees:
        require((images / Path(name).name).read_bytes()[:4] == b'\xd0\x0d\xfe\xed', f'Invalid device tree: {name}')
    # Firmware applies a different KMS overlay for each SoC family. Check that
    # every shipped base tree exports the symbols its selected overlay needs.
    with tempfile.TemporaryDirectory(prefix='pi-dos-dtb-check.') as temporary:
        for name in trees:
            if not name.endswith('.dtb'):
                continue
            family = 'pi5' if name.startswith('bcm2712') else 'pi4' if name.startswith('bcm2711') else None
            overlay = f'vc4-kms-v3d-{family}.dtbo' if family else 'vc4-kms-v3d.dtbo'
            subprocess.check_call([
                str(linux_dirs[0].parent / 'scripts/dtc/fdtoverlay'),
                '-i', str(images / name), '-o', str(Path(temporary) / name), str(images / overlay)])
            subprocess.check_call([
                str(linux_dirs[0].parent / 'scripts/dtc/fdtoverlay'),
                '-i', str(images / name), '-o', str(Path(temporary) / ('vga-' + name)),
                str(images / overlay), str(images / 'vc4-kms-vga666.dtbo')])
    disk = images / ('pi-dos-arm64-diagnostic-sdcard.img' if diagnostic else 'pi-dos-arm64-sdcard.img')
    with disk.open('rb') as stream:
        mbr = stream.read(512)
        require(mbr[510:] == b'\x55\xaa', 'Invalid MBR signature')
        require(struct.unpack_from('<I', mbr, 440)[0] == 0xa4d05001, 'Unexpected MBR disk identifier')
        partitions = []
        for index, expected_type in enumerate((0x0c, 0x0c)):
            entry = mbr[446 + index*16:462 + index*16]
            start, sectors = struct.unpack_from('<II', entry, 8)
            require(entry[4] == expected_type and start > 0 and sectors > 0, 'Invalid partition entry')
            require((start + sectors) * 512 <= disk.stat().st_size, 'Partition exceeds image')
            partitions.append({'type': expected_type, 'start_sector': start, 'sectors': sectors})
        stream.seek(partitions[0]['start_sector'] * 512)
        boot = stream.read(512)
        require(boot[82:90] == b'FAT32   ' and boot[71:82] == b'BOOT       ',
                'BOOT partition is not labelled FAT32')
        stream.seek(partitions[1]['start_sector'] * 512)
        data_boot = stream.read(512)
        require(data_boot[82:90] == b'FAT32   ' and data_boot[71:82] == b'PI-DOS     ',
                'PI-DOS is not labelled FAT32')
        require(struct.unpack_from('<I', data_boot, 28)[0] == partitions[1]['start_sector'],
                'PI-DOS hidden-sector offset is incorrect')
    # Inspect the embedded filesystems, not just their labels or staging files.
    # In particular, a stale FSInfo free count must block release packaging.
    check_partitions(disk, partitions, OUT / 'host/sbin/fsck.fat')
    mcopy = OUT / 'host/bin/mcopy'
    data_volume = f'{disk}@@{partitions[1]["start_sector"] * 512}'
    for name in ('README.TXT', 'SYSTEM/REBOOT.BAT', 'SYSTEM/POWEROFF.BAT'):
        require(subprocess.check_output([str(mcopy), '-i', data_volume, f'::{name}', '-']),
                f'PI-DOS missing {name}')
    setup_manual = subprocess.check_output([
        str(mcopy), '-i', data_volume, '::DOCS/PIDOSCFG.TXT', '-'])
    require(setup_manual == (ROOT / 'src/doscfg/README.DOS').read_text().replace(
        '\n', '\r\n').encode('ascii'), 'PIDOSCFG manual missing/stale in PI-DOS')
    watcom_notice = subprocess.check_output([
        str(mcopy), '-i', data_volume, '::DOCS/WATCOM.TXT', '-'])
    require(b'https://github.com/open-watcom/open-watcom-v2/tree/2026-10-01-Build'
            in watcom_notice and (ROOT / 'LICENSES/OpenWatcom.txt').read_text().replace(
                '\n', '\r\n').encode('ascii') in watcom_notice,
            'Open Watcom runtime source/license notice missing in PI-DOS')
    # Existing user startup files are preserved, including intentionally empty ones.
    subprocess.check_call([str(mcopy), '-i', data_volume, '::AUTOEXEC.BAT', '-'],
                          stdout=subprocess.DEVNULL)
    config_sys = (ROOT / 'br2-external/board/raspberrypi/dos/CONFIG.SYS').read_text().replace(
        '\n', '\r\n').encode('ascii')
    require(subprocess.check_output([str(mcopy), '-i', data_volume, '::CONFIG.SYS', '-']) == config_sys,
            'Writable CONFIG.SYS template missing/stale in PI-DOS')
    editor = ROOT / 'br2-external/board/raspberrypi/dos/EDIT.COM'
    packed_editor = subprocess.check_output([
        str(mcopy), '-i', data_volume, '::PROGRAMS/TOOLS/EDIT.COM', '-'])
    require(packed_editor == editor.read_bytes(), 'Personalized EDIT.COM missing/stale in PI-DOS')
    mdir = OUT / 'host/bin/mdir'
    root_files = subprocess.check_output([
        str(mdir), '-b', '-i', data_volume, '::*'], text=True).upper().splitlines()
    require(not any(name.rstrip('/').endswith('/C') for name in root_files),
            'PI-DOS still contains the obsolete C: wrapper directory')
    for directory in ('SYSTEM', 'PROGRAMS', 'PROGRAMS/TOOLS', 'GAMES', 'DEMOS', 'DOCS', 'TEMP'):
        require(subprocess.check_output([str(mdir), '-i', data_volume, f'::{directory}']),
                f'PI-DOS missing standard directory C:/{directory}')
    system_files = subprocess.check_output([
        str(mdir), '-b', '-i', data_volume, '::SYSTEM/*'], text=True).upper().splitlines()
    require(not any(name.rstrip('/').endswith('/EDIT.COM') for name in system_files),
            'Obsolete C:/SYSTEM/EDIT.COM would duplicate the tools copy')
    for obsolete in ('DOSBOX.CFG', 'TIMEZONE.CFG'):
        require(not any(name.rstrip('/').endswith('/' + obsolete) for name in system_files),
                f'Obsolete C:/SYSTEM/{obsolete} would duplicate PIDOS.CFG')
    require([Path(name).name for name in system_files if name.endswith('.CFG')] == ['PIDOS.CFG'],
            'C:/SYSTEM must contain only PIDOS.CFG for persistent settings')
    packed_config = subprocess.check_output([
        str(mcopy), '-i', data_volume, '::SYSTEM/PIDOS.CFG', '-'])
    default_config = (target / 'pi-dos/PIDOS.CFG').read_bytes()
    require(default_config.count(b'diagnostics=false\r\n') == 1,
            'Missing/ambiguous diagnostics default in PIDOS.CFG')
    if diagnostic:
        default_config = default_config.replace(b'diagnostics=false\r\n', b'diagnostics=true\r\n')
    require(packed_config == default_config, 'Editable PIDOS.CFG missing/stale in PI-DOS')
    parsed_config = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True)
    parsed_config.read_string(packed_config.decode('ascii'))
    require(tuple(parsed_config.get('cpu', key, fallback='') for key in ('cputype', 'core', 'cycles'))
            == ('pentium', 'dynamic_rec', 'fixed 64180'),
            'Fresh image must default to the Pentium 120 MHz CPU profile')
    require(parsed_config.getboolean('cpu', 'integration device', fallback=False),
            'Fresh image must enable the integration device for live Windows volume')
    require(b'machine=svga_s3\r\n' in packed_config,
            'Fresh image must default to S3 Trio64 video')
    require(b'[pidos]\r\n' in packed_config and b'timezone=Europe/Madrid\r\n' in packed_config,
            'Missing custom timezone defaults')
    require(b'audio_output=hdmi\r\n' in packed_config,
            'Missing default physical HDMI audio output')
    require(b'mixer_master=100:100\r\n' in packed_config and
            b'sbtype=sbpro2\r\n' in packed_config and b'memsize=16\r\n' in packed_config,
            'Missing default mixer, SB Pro 2 or RAM settings')
    require(b'midi_profile=sc55\r\n' in packed_config and b'mixer_midi=100:100\r\n' in packed_config
            and b'mpu401=intelligent\r\n' in packed_config and b'mididevice=synth\r\n' in packed_config
            and b'midiconfig=/dosdata/SYSTEM/MIDI/SC55.SF2\r\n' in packed_config,
            'Missing enabled SC-55 SoundFont profile/volume defaults')
    require(b'monitor=crt\r\nlcd_mode=1024x768\r\nlcd_aspect=4:3\r\n'
            in packed_config and b'lcd_linear=false\r\n' in packed_config and
            b'lcd_hud=false\r\n' in packed_config,
            'Missing fresh-install CRT monitor / disabled filtering defaults')
    assets = json.loads((ROOT / 'configs/midi-assets.json').read_text())['files']
    for asset in assets:
        relative = asset['destination']
        name = 'pi-dos/midi-assets/' + relative
        require(name in names, f'Missing initramfs MIDI asset: {relative}')
        with (images / 'rootfs.cpio').open('rb') as stream:
            packed = subprocess.check_output(['cpio', '-i', '--to-stdout', '--quiet', name], stdin=stream)
        require(len(packed) == asset['bytes'] and hashlib.sha256(packed).hexdigest() == asset['sha256'],
                f'Invalid initramfs MIDI asset: {relative}')
        data_asset = subprocess.check_output([
            str(mcopy), '-i', data_volume, '::SYSTEM/MIDI/' + relative, '-'])
        require(data_asset == packed, f'Missing/stale PI-DOS MIDI asset: {relative}')
    require(b'[voodoo]\r\nvoodoo_card=software\r\nvoodoo_maxmem=true\r\nglide=false\r\n'
            in packed_config, 'Missing Voodoo software defaults')
    require(b'[config]\r\n' in packed_config and b'country=34\r\n' in packed_config,
            'Missing default Spanish country setting')
    require(b'lfn=true\r\n' in packed_config and
            b'\n' not in packed_config.replace(b'\r\n', b''), 'Invalid PIDOS.CFG defaults/line endings')
    autoexec = (ROOT / 'br2-external/board/raspberrypi/dos/AUTOEXEC.BAT').read_text().replace('\n', '\r\n').encode('ascii')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_autoexec = subprocess.check_output([
            'cpio', '-i', '--to-stdout', '--quiet', 'pi-dos/AUTOEXEC.BAT'], stdin=stream)
    require(packed_autoexec == autoexec, 'AUTOEXEC.BAT template missing/stale in initramfs')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_config_sys = subprocess.check_output([
            'cpio', '-i', '--to-stdout', '--quiet', 'pi-dos/CONFIG.SYS'], stdin=stream)
    require(packed_config_sys == config_sys, 'CONFIG.SYS template missing/stale in initramfs')
    arj = ROOT / 'br2-external/board/raspberrypi/dos/ARJ.EXE'
    require((target / 'pi-dos/drivez/BIN/ARJ.EXE').read_bytes() == arj.read_bytes(),
            'ARJ missing/stale in the Z: extension')
    with (images / 'rootfs.cpio').open('rb') as stream:
        packed_arj = subprocess.check_output([
            'cpio', '-i', '--to-stdout', '--quiet', 'pi-dos/drivez/BIN/ARJ.EXE'], stdin=stream)
    require(packed_arj == arj.read_bytes(), 'ARJ missing/stale in initramfs')
    doszip = ROOT / 'br2-external/board/raspberrypi/dos/doszip'
    for path in sorted(doszip.iterdir()):
        require(path.is_file(), f'Unexpected Doszip payload entry: {path.name}')
        packed = subprocess.check_output([
            str(mcopy), '-i', data_volume, f'::PROGRAMS/DOSZIP/{path.name}', '-'])
        require(packed == path.read_bytes(), f'Doszip missing/stale in PI-DOS: {path.name}')
    packed_launcher = subprocess.check_output([
        str(mcopy), '-i', data_volume, '::SYSTEM/DZ.BAT', '-'])
    require(packed_launcher ==
            b'@ECHO OFF\r\nC:\\PROGRAMS\\DOSZIP\\DZ.EXE /CC:\\PROGRAMS\\DOSZIP %1 %2 %3 %4 %5 %6 %7 %8 %9\r\n',
            'Doszip launcher missing/stale in PI-DOS')
    demos = images / 'pi-dos-data/DEMOS'
    demo_manifest = json.loads((demos / 'FILES.JSN').read_text())
    demo_spec = json.loads((ROOT / 'configs/demo-assets.json').read_text())
    require(demo_manifest['version'] == demo_spec['version'], 'Stale demoscene pack version')
    for required in ('MENU.BAT', 'README.TXT', 'SOURCE.TXT', 'SECOND/REALITY.FC'):
        require(required in demo_manifest['files'], 'Demoscene pack missing ' + required)
    for demo in demo_spec['demos']:
        for command in demo['commands']:
            require(demo['id'] + '/' + command in demo_manifest['files'],
                    'Demoscene pack missing launch program: ' + demo['id'] + '/' + command)
        for disk_number, archive in enumerate(demo['archives'], 1):
            name = demo['id'] + f'/ORIG/DISK{disk_number}.ZIP'
            require(demo_manifest['files'].get(name) == archive['sha256'],
                    'Demoscene original archive missing/changed: ' + name)
    for name, expected in demo_manifest['files'].items():
        require(digest(demos / name) == expected, 'Demo staging changed: ' + name)
        packed = subprocess.check_output([
            str(mcopy), '-i', data_volume, '::DEMOS/' + name, '-'])
        require(hashlib.sha256(packed).hexdigest() == expected,
                'Demo missing/stale in PI-DOS: ' + name)
    require(subprocess.check_output([
        str(mcopy), '-i', data_volume, '::DEMOS/FILES.JSN', '-']) ==
        (demos / 'FILES.JSN').read_bytes(), 'Demoscene inventory missing/stale in PI-DOS')
    demo_launcher = (ROOT / 'br2-external/board/raspberrypi/dos/demos/DEMOS.BAT').read_text()
    require(subprocess.check_output([
        str(mcopy), '-i', data_volume, '::SYSTEM/DEMOS.BAT', '-']) ==
        demo_launcher.replace('\n', '\r\n').encode('ascii'),
        'Demoscene launcher missing/stale in PI-DOS')
    bench = images / 'pi-dos-data/SYSTEM/BENCH'
    bench_manifest = json.loads((bench / 'FILES.JSN').read_text())
    for required in ('MENU.BAT', 'README.TXT', 'SOURCE.TXT', 'CHOICE.EXE',
                     '3DBENCH/3DBENCH2.EXE', 'CHRIS/BENCH.EXE', 'CHRIS/SVGABNCH.EXE',
                     'PCPBENCH/PCPBENCH.EXE', 'DOOM/DOOM.EXE', 'DOOM/DOOM1.WAD',
                     'DOOM/DOOMFPS1.EXE', 'DOOM/ORIG.ZIP',
                     'QUAKE/QUAKE.EXE', 'QUAKE/ID1/PAK0.PAK',
                     'QUAKE/SLICNSE.TXT', 'QUAKE/ORIG.ZIP'):
        require(required in bench_manifest['files'], 'Benchmark pack missing ' + required)
    for name, expected in bench_manifest['files'].items():
        require(digest(bench / name) == expected, 'Benchmark staging changed: ' + name)
        packed = subprocess.check_output([
            str(mcopy), '-i', data_volume, '::SYSTEM/BENCH/' + name, '-'])
        require(hashlib.sha256(packed).hexdigest() == expected,
                'Benchmark file missing/stale in PI-DOS: ' + name)
    for source, installed in [('BENCH.BAT', 'SYSTEM/BENCH.BAT'),
                              ('MENU.BAT', 'SYSTEM/BENCH/MENU.BAT'),
                              ('README.TXT', 'SYSTEM/BENCH/README.TXT')]:
        expected = (ROOT / 'br2-external/board/raspberrypi/dos/bench' / source).read_text()
        packed = subprocess.check_output([str(mcopy), '-i', data_volume, '::' + installed, '-'])
        require(packed == expected.replace('\n', '\r\n').encode('ascii'),
                'Benchmark launcher/manual missing/stale in PI-DOS: ' + installed)
    require(subprocess.check_output([
        str(mcopy), '-i', data_volume, '::SYSTEM/BENCH/FILES.JSN', '-']) ==
        (bench / 'FILES.JSN').read_bytes(), 'Benchmark inventory missing/stale in PI-DOS')
    # Quake's PAK lookup and command-line switches are case-sensitive even in DOS.
    # Check the launch arguments against the actual archive, not DOS filenames.
    quake_pak = (bench / 'QUAKE/ID1/PAK0.PAK').read_bytes()
    magic, directory, length = struct.unpack_from('<4sII', quake_pak)
    require(magic == b'PACK' and length % 64 == 0 and directory + length <= len(quake_pak),
            'Invalid Quake benchmark PAK directory')
    quake_files = {quake_pak[offset:offset + 56].split(b'\0', 1)[0].decode('ascii')
                   for offset in range(directory, directory + length, 64)}
    quake_commands = [line.split() for line in (bench / 'MENU.BAT').read_text().splitlines()
                      if line.upper().startswith('QUAKE.EXE ')]
    require(len(quake_commands) == 3, 'Benchmark menu must offer three Quake modes')
    for command in quake_commands:
        require('+timedemo' in command and '-nosound' in command and '-nocdaudio' in command,
                'Quake benchmark switches must retain their original lowercase spelling')
        demo = command[command.index('+timedemo') + 1]
        require(demo + '.dem' in quake_files,
                'Quake timedemo name does not match case-sensitive PAK entry: ' + demo)
    root_entries = subprocess.check_output([
        str(mdir), '-b', '-i', data_volume, '::/'], text=True).upper().splitlines()
    require(not any(name.rstrip('/').endswith('/D') for name in root_entries),
            'PI-DOS still contains the obsolete d directory')
    # Check the actual SD image, not only loose build outputs: a missing D0
    # overlay can panic older EEPROM bootloaders during UART pinctrl setup.
    packed_kernel = subprocess.check_output([
        str(mcopy), '-i', f'{disk}@@{partitions[0]["start_sector"] * 512}', '::Image', '-'])
    require(packed_kernel == (images / 'Image').read_bytes(), 'BOOT kernel Image missing/stale')
    for name in trees:
        boot_path = name
        packed = subprocess.check_output([
            str(OUT / 'host/bin/mcopy'), '-i',
            f'{disk}@@{partitions[0]["start_sector"] * 512}', f'::{boot_path}', '-'])
        require(packed == (images / Path(name).name).read_bytes(), f'BOOT device tree missing/stale: {boot_path}')
    firmware_hashes = {}
    for line in (ROOT / 'br2-external/board/raspberrypi/rpi-firmware.hash').read_text().splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0] == 'sha256':
            firmware_hashes[fields[2]] = fields[1]
    for name in ('bootcode.bin', 'start.elf', 'fixup.dat', 'start4.elf', 'fixup4.dat', 'LICENCE.broadcom'):
        packed = subprocess.check_output([
            str(mcopy), '-i', f'{disk}@@{partitions[0]["start_sector"] * 512}', f'::{name}', '-'])
        require(packed == (images / 'rpi-firmware' / name).read_bytes(),
                f'BOOT firmware missing/stale: {name}')
        if name in ('start4.elf', 'fixup4.dat'):
            require(hashlib.sha256(packed).hexdigest() == firmware_hashes['boot/' + name],
                    f'BOOT {name} lacks the confirmed Pi 4 USB firmware fix')
    for name in ('cmdline.txt', 'config.txt'):
        packed = subprocess.check_output([
            str(mcopy), '-i', f'{disk}@@{partitions[0]["start_sector"] * 512}', f'::{name}', '-'])
        expected = (ROOT / 'br2-external/board/raspberrypi' / name).read_bytes()
        if name == 'cmdline.txt' and diagnostic:
            words = [word for word in expected.decode().split() if not word.startswith('loglevel=')]
            words += ['loglevel=7', 'ignore_loglevel', 'log_buf_len=1M']
            expected = (' '.join(words) + '\n').encode()
        require(packed == expected,
                f'BOOT configuration missing/stale: {name}')
        if name == 'cmdline.txt':
            require(len(packed.decode().splitlines()) == 1, 'BOOT cmdline.txt must be a single line')
            require('drm.edid_firmware=HDMI-A-1:edid/dac-crt.bin,HDMI-A-2:edid/dac-crt.bin'
                    in packed.decode().split(), 'BOOT command line lacks the CRT EDID override')
    default_cmdline = subprocess.check_output([
        str(mcopy), '-i', f'{disk}@@{partitions[0]["start_sector"] * 512}', '::cmdline.txt', '-']).decode()
    for name, expected in (
            ('pidos-video.txt', (ROOT/'br2-external/board/raspberrypi/pidos-video.txt').read_bytes()),
            ('pidos-vga666.txt', boot_arguments(default_cmdline).encode())):
        packed = subprocess.check_output([
            str(mcopy), '-i', f'{disk}@@{partitions[0]["start_sector"] * 512}', f'::{name}', '-'])
        require(packed == expected, f'BOOT VGA666 configuration missing/stale: {name}')
    evidence = {'scope': 'Static image validation only; this rebuilt image requires hardware validation',
                'diagnostic': diagnostic,
                'cpu_baseline': 'Cortex-A53 / ARMv8-A',
                'device_trees': trees,
                'firmware_file_sha256': {
                    name: digest(images / 'rpi-firmware' / name)
                    for name in ('bootcode.bin', 'start.elf', 'fixup.dat', 'start4.elf', 'fixup4.dat')},
                'image': str(disk.relative_to(ROOT)), 'image_bytes': disk.stat().st_size,
                'image_sha256': digest(disk), 'partitions': partitions,
                'initramfs_bytes': (images / 'rootfs.cpio').stat().st_size,
                'kernel_image_bytes': (images / 'Image').stat().st_size,
                'pidoscfg_bytes': len(packed_setup),
                'pidoscfg_sha256': hashlib.sha256(packed_setup).hexdigest(),
                'mesa_gallium_drivers': drivers,
                'kernel_config_sha256': digest(linux_dirs[0]),
                'usb_core_config_sha256': digest(linux_dirs[0].parent / 'drivers/usb/core/config.c'),
                'usb_floppy_status_polling_cap_ms': 8,
                'usb_floppy_transport_sha256': digest(ROOT / 'src/runtime/usb_floppy_linux.h'),
                'zip_overlay_source_sha256': {
                    name: digest(ROOT / 'src/runtime' / ('zip_' + name + '.h'))
                    for name in ('overlay', 'drive', 'mount_dos')},
                'kernel_release': (linux_dirs[0].parent / 'include/config/kernel.release').read_text().strip(),
                'buildroot_config_sha256': digest(OUT / '.config'),
                'source_lock': json.loads((ROOT / 'sources.lock.json').read_text()),
                'init_source_sha256': digest(ROOT / 'src/init/init.c'),
                'power_button_source_sha256': digest(ROOT / 'src/init/power_button.c'),
                'diagnostics_source_sha256': digest(ROOT / 'src/init/diagnostics.c'),
                'storage_source_sha256': digest(ROOT / 'src/init/storage.c'),
                'storage_log_source_sha256': digest(ROOT / 'src/init/storage_log.c'),
                'fat_summary_source_sha256': digest(ROOT / 'src/init/fat_summary.c'),
                'editor_sha256': digest(editor),
                'arj_sha256': digest(arj),
                'user_config_default_sha256': digest(target / 'pi-dos/PIDOS.CFG'),
                'doszip_sha256': {p.name: digest(p) for p in sorted(doszip.iterdir())},
                'benchmark_pack': bench_manifest,
                'demoscene_pack': demo_manifest,
                'demoscene_assets': demo_spec,
                'benchmark_assets': json.loads((ROOT / 'configs/benchmark-assets.json').read_text()),
                'crt_edid_sha256': digest(ROOT / 'dac-crt.bin'),
                'patch_sha256': {str(p.relative_to(ROOT)): digest(p)
                                 for p in sorted((ROOT / 'patches').rglob('*.patch'))},
                'deferred': ['audio teardown underrun', 'mouse validation']}
    evidence_name = 'pi-dos-diagnostic-validation.json' if diagnostic else 'pi-dos-image-validation.json'
    (images / evidence_name).write_text(json.dumps(evidence, indent=2) + '\n')
    print(f'PASS: AArch64 kernel/runtime, custom initramfs, FAT32 BOOT and PI-DOS: {disk}')
    print('Hardware boot of this image remains unverified; validation metadata saved beside the image.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, StopIteration) as error:
        sys.exit(str(error))
