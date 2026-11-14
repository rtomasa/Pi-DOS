#ifndef PI_DOS_FAT_SUMMARY_H
#define PI_DOS_FAT_SUMMARY_H
#include <stdbool.h>

/* Call only on the unmounted, identified data partition after fsck -n exits 1.
 * Accept only the pinned checker's complete counter-only diagnostic. */
bool pi_dos_repair_fat_summary(const char *device, const char *report);
/* Full read-only check, optional counter-only correction, and clean recheck. */
int pi_dos_check_fat(const char *device);
#endif
