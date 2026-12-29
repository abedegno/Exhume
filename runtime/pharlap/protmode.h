/* protmode.h: 80286 protected mode for a port (docs/port.md, "Protected mode and Phar Lap"):
   selectors, the descriptor table and linear memory. C and C++ may include it.

   A program built for a DOS extender has selectors where a real-mode one has paragraph
   numbers: each names a descriptor with a linear base and a limit, and a program with a memory
   manager of its own writes the descriptor table itself. The port keeps that shape. One block
   of host memory is the machine's linear memory, sel_table is a real table of descriptors, and
   MK_FP, FP_SEG and FP_OFF (compat.h) go through it, so selmap.c takes the place of
   port/mem/parmap.c and defines the same names, but for the far heap (farmalloc and the rest of
   alloc.h), which is the program's own over the extender's calls: the project defines what it uses.

   Linear memory, from 0:
     00000000  low memory: the vector table, the BIOS's data at 400h, a conventional heap
               (DosAllocRealSeg), and whatever pm_add lays over it (gfx/vga.c's window at A0000h)
     00110000  extended memory (DosAllocLinMem), up to SEL_LINEAR_SIZE
     80000000  regions: host memory outside the block (the program's own data, the game
               thread's stack), given linear addresses so that its pointers have selectors
     F0000000  windows: any other host pointer the game splits, the least recently used reused

   A block must not move once the game has a pointer to it. Under an extender a memory manager
   can slide a block and rebase its selector, which selector:offset pointers never notice; the
   port's pointers are host addresses and would be left behind. */
#ifndef EXHUME_PROTMODE_H
#define EXHUME_PROTMODE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* An 80286 segment descriptor as the processor reads it, with the 386's two high bytes. */
#pragma pack(push, 1)
struct sel_desc {
    uint16_t limit;
    uint16_t base_low;
    uint8_t base_mid;
    uint8_t access;         /* 0: free */
    uint8_t limit_high;     /* limit bits 16 to 19, and bit 7: the limit counts 4 KB pages */
    uint8_t base_high;
};
#pragma pack(pop)

#define SEL_ENTRIES 8192                /* a full local descriptor table */
#define SEL_DATA 0xF3                   /* access: present, ring 3, writable data, accessed */
#define SEL_OF(i) ((uint16_t)((i) << 3 | 7))    /* entry i's selector: local table, ring 3 */

/* The table, zeroed but for entry 0, the null selector. A program's own memory manager may keep
   its free list in it, under any access but 0 and SEL_DATA. */
extern struct sel_desc sel_table[SEL_ENTRIES];

#define SEL_EXTENDED 0x00110000u
#ifndef SEL_LINEAR_SIZE                 /* portgame.h may give another */
#define SEL_LINEAR_SIZE 0x06000000u     /* 96 MB; the host commits only what is touched */
#endif
#define SEL_REGIONS 0x80000000u
#define SEL_WINDOWS 0xF0000000u

void sel_init(void);                    /* every function here does it first if need be */
void *sel_host(uint32_t linear);        /* the host address, or 0 */
int sel_linear(const void *p, uint32_t *linear);    /* 1 if p is in linear memory or a region */

/* Descriptors. sel_set_range takes the size in bytes and writes the limit, in pages past 1 MB. */
uint32_t sel_base(uint16_t sel);
void sel_set_base(uint16_t sel, uint32_t base);
void sel_set_range(uint16_t sel, uint32_t base, uint32_t size);
uint16_t sel_map(uint32_t base, uint32_t size);     /* the first free entry, as the extender takes; 0 if none */
void sel_unmap(uint16_t sel);

/* Which selector FP_SEG gives for a pointer into base..base+size, from own to disown. Memory
   mapped a second time (an alias) keeps its first. */
void sel_own(uint16_t sel, uint32_t base, uint32_t size);
void sel_disown(uint16_t sel);

/* Host memory outside the block, given a linear address: its selector. */
uint16_t sel_region_add(const char *name, void *base, uint32_t size);

/* A ring of SEL_ALIASES selectors to point at any linear address, each reused after the others:
   how a program reaches the inside of a block longer than 64 KB. FP_SEG splits a pointer past
   the first 64 KB of an owned block through the ring. sel_alias(i) is the ring's selector i, for
   a program that saves and restores their bases. */
#define SEL_ALIASES 32
uint16_t sel_alias_to(uint32_t linear);
uint16_t sel_alias(int i);

/* A pointer as the 32 bits DOS had, selector high and offset low, for a program that keeps far
   pointers in longs (a script's stack, a saved game), and back. The same pointer always gives
   the same 32 bits, except inside an owned block past its first 64 KB, where the ring is used. */
uint32_t sel_far32(const void *p);
void *sel_ptr32(uint32_t far32);

/* Called on the game's thread before its main: gives the program's image and this thread's
   stack their selectors (_DS and _SS). */
void sel_game_thread(void);

/* Where the host put the program, and the calling thread's stack: from range[0] to range[1],
   which the caller sets to the highest and lowest address first; 0 if not known (progmem.c). */
int progmem_image(uintptr_t range[2]);
int progmem_stack(uintptr_t range[2]);

#ifdef __cplusplus
}
#endif
#endif
