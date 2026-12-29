/* pharlap.c: replaces the Phar Lap 286|DOS-Extender kernel's calls (include/phapi.h) over the port's
   linear memory and selectors (protmode.h). A program under another extender needs its own.

   Every call returns 0, or an error code. */
#include <string.h>
#include "port.h"
#include "phapi.h"
#include "protmode.h"

#define ERROR_NOT_ENOUGH_MEMORY 8
#define ERROR_INVALID_PARAMETER 87

/* Ranges handed out, in order of address: conventional memory and extended memory each. */
struct range {
    uint32_t base, size;
    SEL sel;                /* DosAllocRealSeg's selector; freeing another one on it keeps it */
};
struct pool {
    uint32_t first, end, grain;
    int count;
    struct range used[64];
};

/* Conventional memory starts where a program would under DOS and the extender, and ends below the
   VGA's window. */
static struct pool conventional = { 0x00010000, 0x000A0000, 16, 0, { { 0, 0, 0 } } };
static struct pool extended = { SEL_EXTENDED, SEL_LINEAR_SIZE, 4096, 0, { { 0, 0, 0 } } };

static uint32_t take(struct pool *p, uint32_t size)
{
    uint32_t at = p->first;
    int i;

    if (size == 0 || size > p->end - p->first || p->count == (int)(sizeof(p->used) / sizeof(p->used[0])))
        return 0;
    size = (size + p->grain - 1) & ~(p->grain - 1);
    for (i = 0; i < p->count; i++) {
        if (p->used[i].base - at >= size)
            break;
        at = p->used[i].base + p->used[i].size;
    }
    if (p->end - at < size) return 0;
    memmove(&p->used[i + 1], &p->used[i], (size_t)(p->count - i) * sizeof(struct range));
    p->used[i].base = at;
    p->used[i].size = size;
    p->used[i].sel = 0;
    p->count++;
    memset(sel_host(at), 0, size);
    return at;
}

static int give(struct pool *p, uint32_t base, SEL sel)
{
    int i;

    for (i = 0; i < p->count; i++)
        if (p->used[i].base == base && p->used[i].sel == sel) {
            p->count--;
            memmove(&p->used[i], &p->used[i + 1], (size_t)(p->count - i) * sizeof(struct range));
            return 1;
        }
    return 0;
}

static USHORT map(uint32_t base, ULONG size, SEL *sel)
{
    if (size == 0 || !sel_host(base) || !sel_host(base + size - 1))
        return ERROR_INVALID_PARAMETER;
    *sel = sel_map(base, size);
    return *sel ? 0 : ERROR_NOT_ENOUGH_MEMORY;
}

USHORT DosAllocRealSeg(ULONG size, USHORT *para, SEL *sel)
{
    uint32_t base;
    int i;

    sel_init();
    base = take(&conventional, size);
    if (!base) return ERROR_NOT_ENOUGH_MEMORY;
    if (map(base, size, sel)) {
        give(&conventional, base, 0);
        return ERROR_NOT_ENOUGH_MEMORY;
    }
    for (i = 0; conventional.used[i].base != base; i++) ;
    conventional.used[i].sel = *sel;
    sel_own(*sel, base, size);
    *para = base >> 4;
    return 0;
}

USHORT DosMapRealSeg(USHORT para, ULONG size, SEL *sel)
{
    uint32_t base = (uint32_t)para << 4;
    USHORT error = map(base, size, sel);

    if (!error)
        sel_own(*sel, base, size);
    return error;
}

USHORT DosMapLinSeg(ULONG linear, ULONG size, SEL *sel)
{
    return map(linear, size, sel);
}

USHORT DosAllocLinMem(ULONG size, ULONG *linear)
{
    uint32_t base;

    sel_init();
    base = take(&extended, size);
    if (!base) return ERROR_NOT_ENOUGH_MEMORY;
    *linear = base;
    return 0;
}

USHORT DosFreeLinMem(ULONG linear)
{
    return give(&extended, linear, 0) ? 0 : ERROR_INVALID_PARAMETER;
}

/* Frees a selector, and the conventional memory DosAllocRealSeg gave with it. */
USHORT DosFreeSeg(SEL sel)
{
    if (sel < 8 || sel_table[sel >> 3].access != SEL_DATA) return ERROR_INVALID_PARAMETER;
    give(&conventional, sel_base(sel), sel);
    sel_unmap(sel);
    return 0;
}

USHORT DosGetBIOSSeg(SEL *sel)
{
    return DosMapRealSeg(0x40, 0x100, sel);
}

/* The exit list. */

static PEXITLIST exit_list[32];
static int exit_count;

USHORT DosExitList(USHORT code, PEXITLIST routine)
{
    if ((code & 0xFF) == EXLST_ADD) {
        if (exit_count == (int)(sizeof(exit_list) / sizeof(exit_list[0])))
            return ERROR_NOT_ENOUGH_MEMORY;
        exit_list[exit_count++] = routine;
    }
    return 0;
}

void pharlap_run_exit_list(void)
{
    while (exit_count)
        exit_list[--exit_count](0);
}

/* Interrupts. Real mode is asked for one thing, the address of DOS's InDOS flag (int 21h, ah 34h),
   so that a timer leaves DOS alone while a call is in progress; here no call ever is. The flag
   is a zero byte in the BIOS's print screen area, which nothing writes. The machine's own
   handlers are in the BIOS, from F000:0000: not 0, and only DosRealFarCall knows them. */
#define INDOS_PARA 0x50
#define BIOS_PARA 0xF000u

USHORT DosRealIntr(USHORT vector, REGS16 *regs, ULONG reserved, short words, ...)
{
    (void)reserved;
    (void)words;
    if (vector == 0x21 && regs->ax >> 8 == 0x34) {
        regs->es = INDOS_PARA;
        regs->bx = 0;
        return 0;
    }
    port_fatal("real mode interrupt %02X, ax %04X, is not in the port", vector, regs->ax);
}

/* A handler that passes an interrupt on calls the machine's own, whose work (the timer's tick
   count and diskette motor) the port's runtime does. There is no other real-mode code. */
USHORT DosRealFarCall(REALPTR address, REGS16 *regs, ULONG reserved, short words, ...)
{
    (void)regs;
    (void)reserved;
    (void)words;
    if (address >> 16 != BIOS_PARA) port_fatal("real mode call to %04X:%04X", address >> 16, address & 0xFFFF);
    return 0;
}

/* Whether an interrupt arrived in real mode, inside DOS or the BIOS. */
USHORT DosIsRealIntr(REGS_BINT *regs)
{
    (void)regs;
    return 0;
}

static PIHANDLER handlers[256];

static void machines_own(REGS_BINT regs)
{
    (void)regs;
}

static USHORT set_vector(USHORT vector, PIHANDLER handler, PIHANDLER *old, REALPTR *oldReal)
{
    if (vector > 255) return ERROR_INVALID_PARAMETER;
    *old = handlers[vector] ? handlers[vector] : machines_own;
    *oldReal = BIOS_PARA << 16 | vector * 4u;
    handlers[vector] = handler == machines_own ? 0 : handler;
    return 0;
}

USHORT DosSetPassToProtVec(USHORT vector, PIHANDLER handler, PIHANDLER *old, REALPTR *oldReal)
{
    return set_vector(vector, handler, old, oldReal);
}

USHORT DosSetRealProtVec(USHORT vector, PIHANDLER handler, REALPTR real, PIHANDLER *old,
                         REALPTR *oldReal)
{
    (void)real;
    return set_vector(vector, handler, old, oldReal);
}

PIHANDLER pharlap_handler(unsigned vector)
{
    return vector < 256 ? handlers[vector] : 0;
}
