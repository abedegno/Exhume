/* phapi.h: the stand-in for the header of Phar Lap's 286|DOS-Extender API. It replaces nothing:
   it declares the names that a ported program has used so far, with the types their calls give
   them, and pharlap.c gives each its meaning over the port's selectors. Phar Lap's own header is
   not here and is not copied; a program that uses more adds the names it needs.

   A selector is a word, as in DOS. A real-mode address (REALPTR) is a segment and offset in one
   32-bit value, segment high. Every call returns 0 on success, else an error code. */
#ifndef EXHUME_PHAPI_H
#define EXHUME_PHAPI_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef uint16_t USHORT;
typedef uint32_t ULONG;
typedef uint16_t SEL;
typedef uint32_t REALPTR;

/* The registers of a real-mode interrupt or far call. */
typedef struct {
    USHORT ax, bx, cx, dx, si, di, ds, es;
} REGS16;

/* The registers a Borland interrupt function's frame holds, in the order Borland pushes them. */
typedef struct {
    USHORT bp, di, si, ds, es, dx, cx, bx, ax, ip, cs, flags;
} REGS_BINT;

/* A protected-mode interrupt handler. */
typedef void (*PIHANDLER)(REGS_BINT);

/* DosExitList's function codes, and its routines (pascal in DOS). */
#define EXLST_ADD  1
#define EXLST_EXIT 3
typedef void (*PEXITLIST)(USHORT);

USHORT DosAllocRealSeg(ULONG size, USHORT *para, SEL *sel);
USHORT DosMapRealSeg(USHORT para, ULONG size, SEL *sel);
USHORT DosAllocLinMem(ULONG size, ULONG *linear);
USHORT DosFreeLinMem(ULONG linear);
USHORT DosMapLinSeg(ULONG linear, ULONG size, SEL *sel);
USHORT DosFreeSeg(SEL sel);
USHORT DosGetBIOSSeg(SEL *sel);
USHORT DosExitList(USHORT code, PEXITLIST routine);
USHORT DosRealIntr(USHORT vector, REGS16 *regs, ULONG reserved, short words, ...);
USHORT DosRealFarCall(REALPTR address, REGS16 *regs, ULONG reserved, short words, ...);
USHORT DosIsRealIntr(REGS_BINT *regs);
USHORT DosSetPassToProtVec(USHORT vector, PIHANDLER handler, PIHANDLER *old, REALPTR *oldReal);
USHORT DosSetRealProtVec(USHORT vector, PIHANDLER handler, REALPTR real, PIHANDLER *old,
                         REALPTR *oldReal);

/* The host's side, for the port's own C. pharlap_run_exit_list runs the routines given to
   DosExitList, the last added first, once each: the port calls it as the program ends
   (PORT_EXIT_CHAIN). pharlap_handler is the handler the game has on an interrupt, or 0 when it is
   the machine's own: the port's timer calls interrupt 8's. */
void pharlap_run_exit_list(void);
PIHANDLER pharlap_handler(unsigned vector);

#ifdef __cplusplus
}
#endif
#endif
