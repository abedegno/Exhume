/* A host test of protected mode (runtime/pharlap), not part of any build:
   cc -std=gnu11 -Wall -Wextra -I runtime/tests -I runtime/port -I runtime/pharlap -I runtime/pharlap/include \
      runtime/tests/pharlap_test.c runtime/pharlap/[a-z]*.c -lpthread -o /tmp/pharlap && /tmp/pharlap
   (with sanitizers too: -fsanitize=address,undefined, and ASAN_OPTIONS=detect_stack_use_after_return=0,
   since ASan's fake stack is not the stack that has _SS's selector)
   Every pointer the program can take apart comes back from its selector and offset, and the
   Phar Lap calls hand out memory and selectors as the extender does. */
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "port.h"
#include "protmode.h"
#include "phapi.h"

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

/* The layer's needs from the rest of the port */
uint16_t port_ds, port_ss;
static jmp_buf stopped;
static int may_stop;

void port_log(const char *fmt, ...) { (void)fmt; }

void port_fatal(const char *fmt, ...)
{
    va_list ap;

    if (may_stop) longjmp(stopped, 1);
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
    exit(2);
}

#define STOPS(e) do { may_stop = 1; if (!setjmp(stopped)) { e; CHECK(!"stops: " #e); } may_stop = 0; } while (0)

/* Borland's, defined by selmap.c */
void movedata(unsigned srcseg, unsigned srcoff, unsigned dstseg, unsigned dstoff, unsigned n);

static char data[100000];

static int same(const void *p)
{
    return port_mk_fp(port_fp_seg(p), port_fp_off(p)) == p;
}

static void descriptors(void)
{
    uint16_t sel = sel_map(0x123456, 0x1234);
    const struct sel_desc *d = &sel_table[sel >> 3];

    CHECK(sizeof(struct sel_desc) == 8 && (sel & 7) == 7);
    CHECK(d->base_low == 0x3456 && d->base_mid == 0x12 && d->base_high == 0);
    CHECK(d->limit == 0x1233 && d->limit_high == 0 && d->access == SEL_DATA);
    CHECK(sel_base(sel) == 0x123456);
    sel_set_range(sel, 0x200000, 0x100000);
    CHECK(d->limit == 0xFFFF && d->limit_high == 0x0F);
    sel_set_range(sel, 0x200000, 0x300000);             /* past 1 MB the limit counts pages */
    CHECK(d->limit == 0x2FF && d->limit_high == 0x80);
    CHECK(port_mk_fp(sel, 0x2FFFFF) == sel_host(0x4FFFFF));
    sel_unmap(sel);
    CHECK(d->access == 0 && port_mk_fp(sel, 0) == NULL && pm_segbase(sel) == NULL);
    CHECK(port_mk_fp(0, 0) == NULL && port_fp_seg(NULL) == 0 && port_fp_off(NULL) == 0);
}

static void far_pointers(void)
{
    char local[8], *heap = malloc(100);
    int i;

    CHECK(port_fp_seg(data) == port_ds && port_fp_seg(data + 99999) == port_ds);
    CHECK(port_fp_seg(local) == port_ss);
    for (i = 0; i < 100000; i += 4999)                  /* more than 64 KB of the program's data */
        CHECK(same(data + i) && sel_ptr32(sel_far32(data + i)) == data + i
              && sel_far32(data + i) == sel_far32(data + i));
    CHECK(same(local + 3) && sel_ptr32(sel_far32(local + 3)) == local + 3);
    CHECK(same(heap) && same(heap + 7) && port_fp_seg(heap) == port_fp_seg(heap + 99));    /* a window */
    CHECK(sel_far32(NULL) == 0 && sel_ptr32(0) == NULL);
    free(heap);
}

static void big_block(void)
{
    const uint32_t size = 0x50000;
    uint32_t linear;
    uint16_t sel;
    char *p;
    int i, ok = 1;

    CHECK(DosAllocLinMem(size, &linear) == 0 && linear >= SEL_EXTENDED && linear % 4096 == 0);
    CHECK(DosMapLinSeg(linear, size, &sel) == 0);
    sel_own(sel, linear, size);
    p = sel_host(linear);
    CHECK(port_fp_seg(p + 0xFFFF) == sel && port_fp_off(p + 0xFFFF) == 0xFFFF);
    CHECK(port_fp_seg(p + 0x10000) != sel);             /* beyond 16 bits: the ring's */
    for (i = 0; i < 1000; i++) ok &= same(p + (uint32_t)i * 327);
    CHECK(ok);
    CHECK(sel_alias_to(linear + 0x23456) == port_fp_seg(p + 0x23456));
    CHECK(port_mk_fp(sel, 0xFFFF8000u) == p + 0x8000);  /* a sign-extended offset */
    CHECK(DosFreeSeg(sel) == 0 && DosFreeLinMem(linear) == 0 && DosFreeLinMem(linear) != 0);
}

static void conventional(void)
{
    USHORT para, para2;
    SEL sel, alias, bios;
    char *p;

    CHECK(DosAllocRealSeg(1000, &para, &sel) == 0 && para >= 0x1000 && para < 0xA000);
    p = port_mk_fp(sel, 0);
    CHECK(p == sel_host((uint32_t)para << 4) && p[0] == 0 && p[999] == 0);
    CHECK(DosMapRealSeg(para, 1000, &alias) == 0 && alias != sel && port_mk_fp(alias, 5) == p + 5);
    CHECK(port_fp_seg(p) == sel);                       /* an alias leaves the first its memory */
    CHECK(DosFreeSeg(alias) == 0);                      /* and does not free it */
    CHECK(DosAllocRealSeg(1000, &para2, &alias) == 0 && para2 != para);
    CHECK(DosFreeSeg(alias) == 0 && DosFreeSeg(sel) == 0 && DosFreeSeg(sel) != 0 && DosFreeSeg(0) != 0);
    CHECK(DosAllocRealSeg(1000, &para2, &sel) == 0 && para2 == para);
    CHECK(DosAllocRealSeg(0xA0000, &para2, &alias) != 0 && DosAllocRealSeg(0, &para2, &alias) != 0);
    CHECK(DosFreeSeg(sel) == 0);
    CHECK(DosGetBIOSSeg(&bios) == 0 && port_mk_fp(bios, 0x6C) == sel_host(0x46C));
}

static void video(void)
{
    static unsigned char window[0x10000];
    SEL sel;

    pm_add("VGA", window, sizeof window, 0xA000);       /* as gfx/vga.c does */
    CHECK(DosMapRealSeg(0xA000, 0x10000, &sel) == 0 && port_mk_fp(sel, 320) == window + 320);
    CHECK(port_fp_seg(window + 1) == sel && sel_host(0xA0000) == window);
    movedata(port_ds, port_fp_off(data), sel, 100, 4);
    CHECK(window[100] == (unsigned char)data[0]);
    pm_remove(window);
    CHECK(sel_host(0xA0000) != window);
    STOPS(movedata(0xFFF7, 0, sel, 0, 1));
}

static int ran[3], nran;
static void first(USHORT code) { (void)code; ran[nran++] = 1; DosExitList(EXLST_EXIT, 0); }
static void second(USHORT code) { (void)code; ran[nran++] = 2; }
static void timer(REGS_BINT regs) { (void)regs; }

static void interrupts(void)
{
    PIHANDLER old, again;
    REALPTR real, real2;
    REGS16 r;

    CHECK(pharlap_handler(8) == 0);
    CHECK(DosSetPassToProtVec(8, timer, &old, &real) == 0 && old && real && pharlap_handler(8) == timer);
    CHECK(DosRealFarCall(real, 0, 0, 0) == 0);
    STOPS(DosRealFarCall(0x12345678, 0, 0, 0));
    CHECK(DosSetRealProtVec(8, old, real, &again, &real2) == 0 && again == timer && pharlap_handler(8) == 0);
    CHECK(DosSetPassToProtVec(256, timer, &old, &real) != 0);
    memset(&r, 0, sizeof r);
    r.ax = 0x3400;
    CHECK(DosRealIntr(0x21, &r, 0, 0) == 0 && *(char *)sel_host(((uint32_t)r.es << 4) + r.bx) == 0);
    r.ax = 0x4B00;
    STOPS(DosRealIntr(0x21, &r, 0, 0));
    DosExitList(EXLST_ADD, first);
    DosExitList(EXLST_ADD, second);
    pharlap_run_exit_list();
    pharlap_run_exit_list();
    CHECK(nran == 2 && ran[0] == 2 && ran[1] == 1);     /* the last added first, once */
}

int main(void)
{
    data[0] = 'x';
    sel_game_thread();
    descriptors();
    far_pointers();
    big_block();
    conventional();
    video();
    interrupts();
    printf("pharlap: %d checks, %d failed\n", checks, fails);
    return fails != 0;
}
