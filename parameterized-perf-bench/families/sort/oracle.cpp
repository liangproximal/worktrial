#include "solution.h"
#include <algorithm>
#include <cstring>
#include <cstdint>

// Radix sort for uint64 — 8-pass LSD on individual bytes
// Expected speedup: 3-10x over std::sort for random data

static thread_local std::vector<Element> radix_buffer;

void do_sort(std::vector<Element>& data) {
    const size_t n = data.size();
    if (n <= 64) {
        std::sort(data.begin(), data.end());
        return;
    }

    radix_buffer.resize(n);
    uint64_t* src = data.data();
    uint64_t* dst = radix_buffer.data();

    // 8-pass radix sort, LSD (least significant byte first)
    for (int pass = 0; pass < 8; pass++) {
        const int shift = pass * 8;

        // Histogram
        size_t count[256] = {};
        for (size_t i = 0; i < n; i++) {
            count[(src[i] >> shift) & 0xFF]++;
        }

        // Check if this byte is uniform (all same value) — skip pass
        bool uniform = false;
        for (int j = 0; j < 256; j++) {
            if (count[j] == n) { uniform = true; break; }
        }
        if (uniform) continue;

        // Prefix sum
        size_t sum = 0;
        for (int j = 0; j < 256; j++) {
            size_t c = count[j];
            count[j] = sum;
            sum += c;
        }

        // Scatter
        for (size_t i = 0; i < n; i++) {
            uint64_t v = src[i];
            dst[count[(v >> shift) & 0xFF]++] = v;
        }

        // Swap src/dst
        uint64_t* tmp = src;
        src = dst;
        dst = tmp;
    }

    // If we ended on the buffer, copy back
    if (src != data.data()) {
        std::memcpy(data.data(), src, n * sizeof(uint64_t));
    }
}
