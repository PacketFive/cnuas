// SPDX-License-Identifier: Apache-2.0
#include <stddef.h>

void *memset(void *dest, int value, size_t len)
{
    unsigned char *p = dest;

    while (len-- > 0u) {
        *p++ = (unsigned char)value;
    }
    return dest;
}

void *memcpy(void *dest, const void *src, size_t len)
{
    unsigned char *d = dest;
    const unsigned char *s = src;

    while (len-- > 0u) {
        *d++ = *s++;
    }
    return dest;
}
