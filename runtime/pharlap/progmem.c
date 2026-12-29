/* progmem.c: where the host put the program and the calling thread's stack, which selmap.c gives
   their selectors (protmode.h). It replaces nothing. Each system has its own way to say; it
   includes neither port.h nor compat.h, whose names Windows's headers also use. */
#if defined(_WIN32) && !defined(_WIN32_WINNT)
#define _WIN32_WINNT 0x0602     /* Windows 8: GetCurrentThreadStackLimits */
#endif
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <stddef.h>
#include <stdint.h>
#if defined(_WIN32)
#include <windows.h>
#elif defined(__APPLE__)
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <pthread.h>
#include <string.h>
#else
#include <link.h>
#include <pthread.h>
#endif

#include "protmode.h"

static void widen(uintptr_t range[2], uintptr_t low, uintptr_t size)
{
    if (low < range[0])
        range[0] = low;
    if (low + size > range[1])
        range[1] = low + size;
}

#if defined(_WIN32)

int progmem_image(uintptr_t range[2])
{
    uintptr_t base = (uintptr_t)GetModuleHandleW(0);
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)(base + ((const IMAGE_DOS_HEADER *)base)->e_lfanew);

    widen(range, base, nt->OptionalHeader.SizeOfImage);
    return 1;
}

int progmem_stack(uintptr_t range[2])
{
    ULONG_PTR low, high;

    GetCurrentThreadStackLimits(&low, &high);
    widen(range, low, high - low);
    return 1;
}

#elif defined(__APPLE__)

/* Every segment but the guard at 0 and the linker's tables. */
int progmem_image(uintptr_t range[2])
{
    const struct mach_header_64 *header = (const struct mach_header_64 *)_dyld_get_image_header(0);
    intptr_t slide = _dyld_get_image_vmaddr_slide(0);
    const char *p = (const char *)(header + 1);
    uint32_t i;

    for (i = 0; i < header->ncmds; i++) {
        const struct load_command *command = (const struct load_command *)p;

        if (command->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *s = (const struct segment_command_64 *)p;

            if (s->vmsize && strcmp(s->segname, "__PAGEZERO") && strcmp(s->segname, "__LINKEDIT"))
                widen(range, (uintptr_t)s->vmaddr + slide, (uintptr_t)s->vmsize);
        }
        p += command->cmdsize;
    }
    return range[1] != 0;
}

/* macOS gives the stack's top, not its bottom. */
int progmem_stack(uintptr_t range[2])
{
    size_t size = pthread_get_stacksize_np(pthread_self());

    widen(range, (uintptr_t)pthread_get_stackaddr_np(pthread_self()) - size, size);
    return 1;
}

#else

static int first(struct dl_phdr_info *info, size_t size, void *range)
{
    int i;

    (void)size;
    for (i = 0; i < info->dlpi_phnum; i++)
        if (info->dlpi_phdr[i].p_type == PT_LOAD)
            widen((uintptr_t *)range, info->dlpi_addr + info->dlpi_phdr[i].p_vaddr, info->dlpi_phdr[i].p_memsz);
    return 1;                       /* the first is the program itself */
}

int progmem_image(uintptr_t range[2])
{
    dl_iterate_phdr(first, range);
    return range[1] != 0;
}

int progmem_stack(uintptr_t range[2])
{
    pthread_attr_t attr;
    void *low;
    size_t size;
    int ok;

    if (pthread_getattr_np(pthread_self(), &attr))
        return 0;
    ok = pthread_attr_getstack(&attr, &low, &size) == 0;
    pthread_attr_destroy(&attr);
    if (ok)
        widen(range, (uintptr_t)low, size);
    return ok;
}

#endif
