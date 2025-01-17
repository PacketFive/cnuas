/* Freestanding replacements for the handful of C library routines the ORV3
 * core needs.
 *
 * The satellite firmware links -nostdlib so that the image stays small and has
 * no hosted-runtime assumptions. GCC still emits calls to these for structure
 * assignment and initialisation, so they must exist.
 */

#include <stddef.h>

void *memset(void *dest, int value, size_t len)
{
    unsigned char *p = (unsigned char *)dest;

    while (len-- > 0u) {
        *p++ = (unsigned char)value;
    }
    return dest;
}

void *memcpy(void *dest, const void *src, size_t len)
{
    unsigned char *d = (unsigned char *)dest;
    const unsigned char *s = (const unsigned char *)src;

    while (len-- > 0u) {
        *d++ = *s++;
    }
    return dest;
}

void *memmove(void *dest, const void *src, size_t len)
{
    unsigned char *d = (unsigned char *)dest;
    const unsigned char *s = (const unsigned char *)src;

    if (d == s || len == 0u) {
        return dest;
    }
    /* Copy backwards when the ranges overlap with dest above src. */
    if (d < s) {
        while (len-- > 0u) {
            *d++ = *s++;
        }
    } else {
        d += len;
        s += len;
        while (len-- > 0u) {
            *--d = *--s;
        }
    }
    return dest;
}

size_t strlen(const char *s)
{
    const char *p = s;

    while (*p != '\0') {
        p++;
    }
    return (size_t)(p - s);
}
