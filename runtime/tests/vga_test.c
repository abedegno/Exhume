/* A host test of mode 13h on the VGA (runtime/port/gfx/vga.c), not part of any build:
   cc -std=gnu11 -Wall -Wextra -I runtime/tests -I runtime/port -I runtime/port/platform \
      runtime/tests/vga_test.c runtime/port/gfx/vga.c -o /tmp/vga && /tmp/vga
   In chained mode a byte written at A000:off is read back there and is the scan-out's pixel off
   (row off / 320, column off % 320), and the display start moves the picture by 4 pixels a
   unit; with a linear window (vga_linear_window) the same holds of the window's memory, which
   the game may also write directly. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "port.h"

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

int16_t rp_request;
void port_log(const char *fmt, ...) { (void)fmt; }
void port_fatal(const char *fmt, ...) { (void)fmt; exit(1); }
void pm_add(const char *name, void *base, size_t size, unsigned seg) { (void)name; (void)base; (void)size; (void)seg; }
uint64_t plat_counter(void) { return 0; }
uint64_t plat_counter_hz(void) { return 1000; }

static uint8_t pix[640 * 480], pal[768];

static uint8_t value(unsigned off) { return (uint8_t)(off * 7 + (off >> 8)); }

/* how many of the 64000 pixels are not value(off + shift) */
static int differ(unsigned shift)
{
    int w, h, n = 0;
    unsigned off;
    vga_scanout_now(pix, &w, &h, pal);
    if (w != 320 || h != 200) return -1;
    for (off = 0; off < 64000; off++)
        if (pix[off] != value(off + shift)) n++;
    return n;
}

int main(void)
{
    static uint8_t window[0x10000];
    unsigned off;
    int bad;
    vga_set_mode(0x13);
    for (off = 0; off < 0x10000; off++) vga_write((uint16_t)off, value(off));
    for (bad = 0, off = 0; off < 0x10000; off++) bad += vga_read((uint16_t)off) != value(off);
    CHECK(bad == 0);
    CHECK(differ(0) == 0);
    vga_outw(0x3D4, 0x0C | (0 << 8));       /* display start 10 (40 pixels in) */
    vga_outw(0x3D4, 0x0D | (10 << 8));
    CHECK(differ(40) == 0);
    vga_outw(0x3D4, 0x0D | (0 << 8));

    vga_linear_window(window);
    for (off = 0; off < 0x10000; off++) window[off] = value(off + 1);
    CHECK(differ(1) == 0);
    vga_write(5, 0xEE);
    CHECK(window[5] == 0xEE && vga_read(5) == 0xEE);
    vga_linear_window(0);
    CHECK(differ(0) == 0);
    vga_linear_window(window);
    vga_set_mode(0x13);                     /* a mode set clears it, as it does the planes */
    for (bad = 0, off = 0; off < 0x10000; off++) bad += window[off] != 0;
    CHECK(bad == 0);
    vga_linear_window(0);

    printf("vga: %d of %d checks pass\n", checks - fails, checks);
    return fails != 0;
}
