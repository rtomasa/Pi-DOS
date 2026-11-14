#define _GNU_SOURCE
#include "fat_summary.h"
#include "storage_log.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static uint32_t get32(const unsigned char *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
           (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static unsigned get16(const unsigned char *p)
{
    return p[0] | (unsigned)p[1] << 8;
}

bool pi_dos_repair_fat_summary(const char *device, const char *report)
{
    /* Fail closed on extra diagnostics, truncation or a changed tool format.
     * Do not run fsck -a/-y: those can repair unrelated filesystem damage. */
    unsigned old, corrected, files, used, total;
    int end = 0;
    if (sscanf(report, "fsck.fat 4.2 (2021-01-31)\n"
               "Free cluster summary wrong (%u vs. really %u)\n"
               "  Auto-correcting.\n\nLeaving filesystem unchanged.\n%n",
               &old, &corrected, &end) != 2 || !end) return false;
    const char *summary = report + end;
    size_t length = strlen(device);
    if (strncmp(summary, device, length)) return false;
    summary += length;
    end = 0;
    if (sscanf(summary, ": %u files, %u/%u clusters\n%n",
               &files, &used, &total, &end) != 3 || !end || summary[end] ||
        old == corrected || old == UINT32_MAX || used > total ||
        corrected != total - used) return false;

    unsigned char boot[512], info[512];
    int fd = open(device, O_RDWR | O_CLOEXEC);
    if (fd < 0) return false;
    bool ok = pread(fd, boot, sizeof(boot), 0) == sizeof(boot);
    unsigned reserved = ok ? get16(boot + 14) : 0;
    unsigned sector = ok ? get16(boot + 48) : 0;
    unsigned cluster = ok ? boot[13] : 0;
    uint64_t overhead = ok ? reserved + (uint64_t)boot[16] * get32(boot + 36) : 0;
    ok = ok && boot[510] == 0x55 && boot[511] == 0xaa &&
         get16(boot + 11) == 512 && cluster && cluster <= 128 &&
         !(cluster & (cluster - 1)) && boot[16] == 2 &&
         !get16(boot + 17) && !get16(boot + 19) && !get16(boot + 22) &&
         !memcmp(boot + 71, "PI-DOS     ", 11) &&
         sector && sector < reserved && sector != get16(boot + 50) &&
         get32(boot + 32) > overhead &&
         (get32(boot + 32) - overhead) / cluster == total &&
         total >= 65525 && total <= 0x0ffffff5;
    off_t offset = (off_t)sector * 512;
    if (ok) ok = pread(fd, info, sizeof(info), offset) == sizeof(info) &&
                 get32(info) == 0x41615252 && get32(info + 484) == 0x61417272 &&
                 get32(info + 508) == 0xaa550000 && get32(info + 488) == old;
    if (ok) {
        /* Only the primary FSInfo free-count field, as fsck.fat itself does.
         * No allocation tables, directory entries or file contents are changed. */
        unsigned char value[4] = {corrected, corrected >> 8, corrected >> 16, corrected >> 24};
        ok = pwrite(fd, value, sizeof(value), offset + 488) == sizeof(value);
        if (ok) ok = fsync(fd) == 0;
    }
    if (close(fd)) ok = false;
    return ok;
}

#ifndef PI_DOS_FSCK_FAT
#define PI_DOS_FSCK_FAT "/sbin/fsck.fat"
#endif

static int check_fat_once(const char *device, char *report, size_t capacity)
{
    pi_dos_storage_note("Pi-DOS: command: %s -n %s\n", PI_DOS_FSCK_FAT, device);
    int output;
    pid_t child = pi_dos_storage_spawn(&output);
    if (child < 0) return -1;
    if (!child) {
        execl(PI_DOS_FSCK_FAT, PI_DOS_FSCK_FAT, "-n", device, (char *)NULL);
        pi_dos_storage_note("Pi-DOS: cannot execute %s: %s\n", PI_DOS_FSCK_FAT, strerror(errno));
        _exit(127);
    }
    return pi_dos_storage_wait_capture(child, "FAT32 check", output, report, capacity);
}

int pi_dos_check_fat(const char *device)
{
    char report[2048];
    int checked = check_fat_once(device, report, sizeof(report));
    if (checked != 1) return checked;
    if (!pi_dos_repair_fat_summary(device, report)) return checked;
    pi_dos_storage_progress("Corrected stale FAT32 free-cluster count; checking again...");
    /* A successful metadata write is not sufficient: require a clean full check
     * before growing the partition or allowing a writable mount. */
    return check_fat_once(device, NULL, 0);
}

