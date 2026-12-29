/* selmap.c: replaces the 80286's descriptor table and the extender's hold on it (protmode.h;
   docs/port.md, "Protected mode and Phar Lap"), and, in a port with [port] extender, the
   runtime's own port/mem/parmap.c, whose names it defines, but for the far heap's, which are the
   project's. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "port.h"
#include "protmode.h"

struct sel_desc sel_table[SEL_ENTRIES];
static unsigned char *memory;

/* Host memory outside the block, with its linear address. */
struct region {
    const char *name;
    unsigned char *base;
    uint32_t size, linear;
    uint16_t sel;
    unsigned long used;     /* a window: when a pointer was last split through it */
};
#define MAX_REGIONS 32
static struct region regions[MAX_REGIONS];
static int nregions;
static uint32_t next_region = SEL_REGIONS;

#define WINDOWS 8
#define WINDOW_SIZE 0x10000u
static struct region windows[WINDOWS];
static unsigned long window_clock;

/* Whose memory is whose: the selector FP_SEG gives for a pointer, by base. */
struct owner {
    uint32_t base, size;
    uint16_t sel;
};
static struct owner owners[SEL_ENTRIES];
static int nowners;

static uint16_t ring[SEL_ALIASES];
static int ring_next;

void sel_init(void)
{
    if (memory) return;
    memory = calloc(SEL_LINEAR_SIZE, 1);
    if (!memory) port_fatal("no memory for the game's linear memory");
    sel_table[0].access = 0x80;         /* the null selector */
}

static struct region *region_at(uint32_t linear)
{
    int i;

    for (i = 0; i < nregions; i++)
        if (linear - regions[i].linear < regions[i].size) return &regions[i];
    if (linear >= SEL_WINDOWS) {
        i = (int)((linear - SEL_WINDOWS) / WINDOW_SIZE);
        if (i < WINDOWS && windows[i].base) return &windows[i];
    }
    return NULL;
}

void *sel_host(uint32_t linear)
{
    struct region *r;

    sel_init();
    r = region_at(linear);
    if (r) return r->base + (linear - r->linear);
    return linear < SEL_LINEAR_SIZE ? memory + linear : NULL;
}

int sel_linear(const void *vp, uint32_t *linear)
{
    const unsigned char *p = vp;
    int i;

    sel_init();
    if (p >= memory && p < memory + SEL_LINEAR_SIZE) {
        *linear = (uint32_t)(p - memory);
        return 1;
    }
    /* the last added first: the emulated VGA's window is inside the program's own data */
    for (i = nregions - 1; i >= 0; i--)
        if (p >= regions[i].base && p < regions[i].base + regions[i].size) {
            *linear = regions[i].linear + (uint32_t)(p - regions[i].base);
            return 1;
        }
    return 0;
}

/* Descriptors */

static struct sel_desc *desc(uint16_t sel) { return &sel_table[sel >> 3]; }

uint32_t sel_base(uint16_t sel)
{
    struct sel_desc *d = desc(sel);

    return (uint32_t)d->base_high << 24 | (uint32_t)d->base_mid << 16 | d->base_low;
}

void sel_set_base(uint16_t sel, uint32_t base)
{
    struct sel_desc *d = desc(sel);

    d->base_low = (uint16_t)base;
    d->base_mid = (uint8_t)(base >> 16);
    d->base_high = (uint8_t)(base >> 24);
}

/* The last byte's offset, or past 1 MB the last page's number. */
void sel_set_range(uint16_t sel, uint32_t base, uint32_t size)
{
    struct sel_desc *d = desc(sel);
    uint32_t limit = size - 1;
    int pages = limit > 0xFFFFF;

    sel_set_base(sel, base);
    if (pages) limit >>= 12;
    d->limit = (uint16_t)limit;
    d->limit_high = (uint8_t)((d->limit_high & 0x70) | limit >> 16 | (pages ? 0x80 : 0));
}

static uint32_t limit_of(const struct sel_desc *d)
{
    uint32_t limit = d->limit | (uint32_t)(d->limit_high & 0x0F) << 16;

    return d->limit_high & 0x80 ? limit << 12 | 0xFFF : limit;
}

uint16_t sel_map(uint32_t base, uint32_t size)
{
    int i;

    sel_init();
    for (i = 1; i < SEL_ENTRIES; i++)
        if (sel_table[i].access == 0) {
            sel_table[i].access = SEL_DATA;
            sel_set_range(SEL_OF(i), base, size);
            return SEL_OF(i);
        }
    return 0;
}

void sel_unmap(uint16_t sel)
{
    sel_disown(sel);
    memset(desc(sel), 0, sizeof(struct sel_desc));
}

/* Owners */

/* The last owner whose base is at or below linear, or -1. */
static int owner_below(uint32_t linear)
{
    int low = 0, high = nowners;

    while (low < high) {
        int mid = (low + high) / 2;

        if (owners[mid].base <= linear) low = mid + 1;
        else high = mid;
    }
    return low - 1;
}

void sel_own(uint16_t sel, uint32_t base, uint32_t size)
{
    int i = owner_below(base);

    if (i >= 0 && base - owners[i].base < owners[i].size) return;
    if (nowners == SEL_ENTRIES) port_fatal("selector owners full");
    i++;
    memmove(&owners[i + 1], &owners[i], (size_t)(nowners - i) * sizeof(struct owner));
    owners[i].base = base;
    owners[i].size = size;
    owners[i].sel = sel;
    nowners++;
}

void sel_disown(uint16_t sel)
{
    int i = owner_below(sel_base(sel));

    if (i < 0 || owners[i].sel != sel) return;
    nowners--;
    memmove(&owners[i], &owners[i + 1], (size_t)(nowners - i) * sizeof(struct owner));
}

/* Regions and windows */

static struct region *new_region(const char *name, void *base, uint32_t size)
{
    struct region *r;

    sel_init();
    if (nregions == MAX_REGIONS) port_fatal("no room for the region %s", name);
    r = &regions[nregions++];
    r->name = name;
    r->base = base;
    r->size = size;
    r->sel = 0;
    return r;
}

/* At least 64 KB of nothing after each, so that a pointer run off one end is not in the next. */
uint16_t sel_region_add(const char *name, void *base, uint32_t size)
{
    struct region *r = new_region(name, base, size);

    if (size > SEL_WINDOWS - next_region - 0x20000) port_fatal("no linear addresses for the region %s", name);
    r->linear = next_region;
    next_region += (size + 0x1FFFF) & ~0xFFFFu;
    r->sel = sel_map(r->linear, size);
    sel_own(r->sel, r->linear, size);
    return r->sel;
}

/* Exhume's runtime gives its emulated hardware memory by paragraph (gfx/vga.c: the window at
   A000h): that range of linear memory is then the block given. */
void pm_add(const char *name, void *base, size_t size, unsigned seg)
{
    new_region(name, base, (uint32_t)size)->linear = (uint32_t)seg << 4;
}

void pm_remove(void *base)
{
    int i;

    for (i = 0; i < nregions; i++)
        if (regions[i].base == base) {
            if (regions[i].sel) sel_unmap(regions[i].sel);
            nregions--;
            memmove(&regions[i], &regions[i + 1], (size_t)(nregions - i) * sizeof(struct region));
            return;
        }
}

static struct region *window_for(const unsigned char *p)
{
    struct region *r = NULL;
    int i;

    for (i = 0; i < WINDOWS; i++)
        if (windows[i].base && p >= windows[i].base && p < windows[i].base + WINDOW_SIZE - 0x1000) {
            windows[i].used = ++window_clock;
            return &windows[i];
        }
    for (i = 0; i < WINDOWS; i++)
        if (!r || windows[i].used < r->used) r = &windows[i];
    r->linear = SEL_WINDOWS + (uint32_t)(r - windows) * WINDOW_SIZE;
    if (!r->sel) r->sel = sel_map(r->linear, WINDOW_SIZE);
    r->name = "window";
    r->base = (unsigned char *)p;
    r->size = WINDOW_SIZE;
    r->used = ++window_clock;
    port_log("selectors: window %04X at host %p\n", r->sel, (void *)p);
    return r;
}

/* The ring */

uint16_t sel_alias(int i)
{
    int k;

    for (k = 0; !ring[SEL_ALIASES - 1] && k < SEL_ALIASES; k++)
        if ((ring[k] = sel_map(0, 0x10000)) == 0) port_fatal("no selectors for the ring");
    return ring[i];
}

uint16_t sel_alias_to(uint32_t linear)
{
    uint16_t sel = sel_alias(ring_next);

    sel_set_base(sel, linear);
    ring_next = (ring_next + 1) % SEL_ALIASES;
    return sel;
}

/* Far pointers */

/* A far pointer as DOS would hold it. Memory with a selector of its own gives that selector. In a
   block longer than 64 KB DOS had only pointers made through a selector pointed there, with an
   offset of 16 bits, so beyond the first 64 KB the pointer is split through the ring: the
   selector last pointed at or just below it, else the next in turn. A region's offset may be
   longer than 16 bits: the program's data is one segment in DOS and one region here, whatever
   its size. */
static void split(const void *p, unsigned *seg, unsigned *off)
{
    uint32_t linear;
    int i, k;

    *seg = *off = 0;
    if (!p) return;
    if (!sel_linear(p, &linear)) {
        struct region *r = window_for(p);

        *seg = r->sel;
        *off = (unsigned)((const unsigned char *)p - r->base);
        return;
    }
    i = owner_below(linear);
    if (i >= 0 && linear - owners[i].base < owners[i].size
            && (linear - owners[i].base < 0x10000 || linear >= SEL_REGIONS)) {
        *seg = owners[i].sel;
        *off = linear - owners[i].base;
        return;
    }
    for (k = 1; k <= SEL_ALIASES; k++) {
        uint16_t sel = sel_alias((ring_next + SEL_ALIASES - k) % SEL_ALIASES);
        uint32_t base = sel_base(sel);

        if (base && linear >= base && linear - base < 0x10000) {
            *seg = sel;
            *off = linear - base;
            return;
        }
    }
    *seg = sel_alias_to(linear);
}

unsigned port_fp_seg(const volatile void *p)
{
    unsigned seg, off;

    split((const void *)p, &seg, &off);
    return seg;
}

unsigned port_fp_off(const volatile void *p)
{
    unsigned seg, off;

    split((const void *)p, &seg, &off);
    return off;
}

void port_fp_split_recent(const void *p, unsigned *seg, unsigned *off)
{
    split(p, seg, off);
}

/* An offset past the selector's limit is taken as the 16 bits DOS had: the game's 16-bit values
   arrive here sign-extended. */
void *port_mk_fp(unsigned seg, unsigned off)
{
    const struct sel_desc *d = desc((uint16_t)seg);

    if (seg == 0 && off == 0) return NULL;
    if (d->access != SEL_DATA) {
        port_log("selectors: MK_FP(%04X, %04X): no such selector\n", seg, off);
        return NULL;
    }
    if (off > limit_of(d)) off &= 0xFFFF;
    return sel_host(sel_base((uint16_t)seg) + off);
}

void *pm_segbase(unsigned seg)
{
    return desc((uint16_t)seg)->access == SEL_DATA ? sel_host(sel_base((uint16_t)seg)) : NULL;
}

/* A region's offset may not fit 16 bits (split). Past its first 64 KB, each 64 KB has a selector
   of its own from its first use on. */
uint32_t sel_far32(const void *p)
{
    enum { PIECES = 256 };
    static struct { uint32_t base; uint16_t sel; } pieces[PIECES];
    static int npieces;
    unsigned seg, off;
    uint32_t linear;
    int i;

    split(p, &seg, &off);
    if (off <= 0xFFFF) return (uint32_t)seg << 16 | off;
    if (!sel_linear(p, &linear)) port_fatal("selectors: %p has no linear address", p);
    for (i = 0; i < npieces && pieces[i].base != (linear & ~0xFFFFu); i++) ;
    if (i == npieces) {
        if (i == PIECES || (pieces[i].sel = sel_map(linear & ~0xFFFFu, 0x10000)) == 0)
            port_fatal("selectors: none left for the program's data");
        pieces[i].base = linear & ~0xFFFFu;
        npieces++;
    }
    return (uint32_t)pieces[i].sel << 16 | (linear & 0xFFFF);
}

void *sel_ptr32(uint32_t far32)
{
    return port_mk_fp(far32 >> 16, far32 & 0xFFFF);
}

/* The rest of what parmap.c defines */

void port_far_copy(void *dst, const void *src, unsigned n)
{
    memmove(dst, src, n);
}

void movedata(unsigned srcseg, unsigned srcoff, unsigned dstseg, unsigned dstoff, unsigned n)
{
    void *s = port_mk_fp(srcseg, srcoff), *d = port_mk_fp(dstseg, dstoff);

    if (!s || !d)
        port_fatal("movedata %04X:%04X to %04X:%04X, %u bytes: no such selector", srcseg, srcoff, dstseg, dstoff, n);
    memmove(d, s, n);
}

/* What a read through a null pointer finds (portable.h's NULLTRAP): zeros near, the vector table
   far. The null selector faults in protected mode, so a game that ran cannot depend on either. */
unsigned char *port_null_copy(int far_table)
{
    static unsigned char near_null[0x100];

    return far_table ? sel_host(0) : near_null;
}

void *port_null_near(const char *file, int line)
{
    fprintf(stderr, PORT_NAME ": near null pointer read at %s:%d\n", file, line);
    return port_null_copy(0);
}

void *port_null_far(const char *file, int line)
{
    fprintf(stderr, PORT_NAME ": far null pointer read at %s:%d\n", file, line);
    return port_null_copy(1);
}

/* The program's image and the stack */

static uint16_t region_of(const char *name, int (*find)(uintptr_t *))
{
    uintptr_t range[2] = { ~(uintptr_t)0, 0 };

    if (!find(range) || range[1] - range[0] > 0x10000000)
        port_fatal("cannot find the memory of %s, or it is too large", name);
    return sel_region_add(name, (void *)range[0], (uint32_t)(range[1] - range[0]));
}

extern uint16_t port_ds, port_ss;       /* _DS and _SS (compat.h) */

void sel_game_thread(void)
{
    port_ds = region_of("the program", progmem_image);
    port_ss = region_of("the stack", progmem_stack);
}
