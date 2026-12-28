// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

#include "../src/hid_output.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>
#include <string.h>

int main(void)
{
    uint8_t raw[64] = {0x21, 0x03, 0x00, 0x0a, 0x01, 0x00, 0x20};
    uint8_t decoded[64] = {0};

    assert(decode_hid_output(0, raw, sizeof(raw), decoded));
    assert(memcmp(decoded, raw, sizeof(raw)) == 0);

    memset(decoded, 0, sizeof(decoded));
    assert(decode_hid_output(raw[0], &raw[1], sizeof(raw) - 1, decoded));
    assert(memcmp(decoded, raw, sizeof(raw)) == 0);

    assert(!decode_hid_output(0, raw, 63, decoded));
    assert(!decode_hid_output(0, raw, 0, decoded));
    assert(!decode_hid_output(0x21, raw, 64, decoded));
    assert(!decode_hid_output(0x21, raw, 62, decoded));
    return 0;
}
