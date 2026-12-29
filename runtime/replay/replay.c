/* replay.c: recording and replaying a session, and dumping the game state (Exhume's
   docs/port.md, "Verifying a port"), first written for UW2Decomp's port. Not a game source: the
   gate never compiles it. Two builds compile it, where it is (docs/port.md, "The runtime"):

   - the replay DOS build (tools/replay.py), the original compiler with -DREPLAY, linked into
     the modding build as one more resident module (the link's --add), with every source that
     uses the hooks of portable.h also compiled with -DREPLAY;
   - the port, as one of its game sources.

   It includes the project's bindings, rpgame.h, from the project's shared headers (an 8.3 name,
   since the DOS build stages it), which say what the hooks read and what the dumps hold:

     RP_MAGIC            four characters that start a recording ("UW2R")
     RP_CLOCK            the game clock, an lvalue read by GAME_TIME (UW2: (*Time))
     RP_KEY_READ()       the original key read (key()); RP_KEYSTATE, RP_KEYSTATE_LEN the bytes
                         of key state it changes, which a replay restores (Shift, 0x89);
                         RP_STOP_SCAN the scan code that ends a recording, which the game never
                         sees (0x58, F12)
     RP_MOUSE_READ(), RP_MOUSE_DX, RP_MOUSE_DY   the motion read and where it lands
     RP_BUTTONS_READ()   the buttons
     RP_JOY_READ(), RP_JOY_X, RP_JOY_Y, RP_JOYB_READ(), RP_JOYB_0, RP_JOYB_1   the joystick
     RP_SHUTDOWN()       what main does at its end before exit (free_world(1))
     RP_TICK_US          the clock tick in microseconds, for SLAVE_TIMER's DDA (3906)
     RP_PIT_DIVISOR      the PIT divisor of that tick, for the moment of a sound read (4661)
     RP_NULL_SUM_FROM, RP_NULL_SUM   C0's null-pointer checksum: from DS:RP_NULL_SUM_FROM to
                         DS:30h, expecting RP_NULL_SUM (UW2: 4 and 0CA5h; stock Turbo C sums
                         from DS:0)
     RP_LEVEL            a test: is there game state yet (a level loaded), which RP_DUMP gets
     RP_NSECTIONS(full, level, fb)   how many sections RP_DUMP writes
     RP_DUMP(full, level, fb)        the dump's sections, in order: the game's own, written
                         with section(), dump_bytes(), dump_far(), dump_word() and dump_dword(),
                         and the common ones with dump_rand() (RAND), dump_null() (NULL),
                         dump_counts() (CNTS) and, in a full dump, dump_screen() (PAL, CRTC,
                         VGA: the VGA's DAC, CRT controller and four planes)
   and optionally, each with a default that is the behaviour before it existed (UW1 and UW2 set
   none of them):
     RP_STOP_KEY(r)      whether key read r is the stop key (default: its high byte is
                         RP_STOP_SCAN; Ultima VI's KBD_GetKey answers 100h + scan, so it tests r)
     RP_RAND_SEED()      the dword the RAND section holds (default: Borland's rand seed, found
                         through srand's code, or port_rand_seed() in the port)
     RP_SRAND(s)         what rp_srand seeds (default srand(s))
     RP_WALL_READ()      what rp_walltime reads (default time(NULL))
     RP_START()          what the bindings do once, at the first hook call, before anything
                         else (default nothing; Ultima VI: fill the free stack for its depth check)
     RP_NULL_SUM_TO      the end of C0's checksummed bytes, exclusive (default 31h). Turbo C 2.0's
                         C0 sums DS:0..2Eh to 0D37h; with the default end the two message bytes
                         after it are summed too, so its RP_NULL_SUM is 0DFAh
     RP_CHUNK, RP_BOUNCE, RP_TRACE_BUF, RP_OWN_STACK   the buffers' sizes (200, 512, 1500, 800h:
                         a stream's chunk, the copy buffer, the trace's, replay.c's own stack;
                         RP_OWN_STACK 0 runs the deep work on the caller's stack). A build reads
                         a recording's chunks only up to its own RP_CHUNK + 8 bytes, so a build
                         that replays must have an RP_CHUNK at least the recorder's
     RP_OPEN_IN(name), RP_OPEN_OUT(name, flags), RP_READ(fd, buf, n), RP_WRITE(fd, buf, n),
     RP_SEEK(fd, offset), RP_CLOSE(fd)   the file I/O (default the C library's open, read,
                         write, lseek from the start, close; under RP_FAR_STORAGE in DOS, int 21h
                         through intdos and intdosx)
   and in the project's hookgame.h (portable.h reads it, for the prototype): HOOK_KEY_ARG, the
   game's key read takes an argument (Ultima VI's KBD_GetKey(keepLastOnly)): the hook is then
   KEY(a), rp_key(int a), and RP_KEY_READ(a) gets it.

   RP_FAR_STORAGE (defined on the command line or in rpgame.h): replay.c keeps nothing in DGROUP,
   for a game whose near data must not move and has no room (Ultima VI's GAME.EXE: any byte of
   near data shifts its BSS block, and 4.4 KB are left for stack and near heap). In DOS every
   buffer, variable and string of replay.c is then in the segment RP_FAR, defined by rpfar.asm
   beside this file (MASM 3.00 and later, TASM; linked with replay.c's object), which holds the
   strings and, zeroed, RP_FAR_SIZE bytes for struct RpVars; replay.c reaches them through far
   pointers made from rpfar.asm's public labels (Turbo C refuses far data in the medium model
   but takes a far function's address, a segment and offset fixup, no data). Its file I/O goes
   through intdos and intdosx (int 21h), its environment switches are read from the PSP's
   environment block, and it calls no other library routine that brings data, so the link adds
   no byte to _DATA or _BSS (Turbo C's helpers for long arithmetic and structure copies are
   code only). There is no own stack: each hook, its callees and its DOS calls stay within 256
   bytes of the caller's stack. A game's bindings then avoid string literals too: RP_MAGIC_TAG
   (RP_TAG('U','6','G','R')) instead of RP_MAGIC, section(RP_TAG('B','S','S',' '), n) for the
   tags, and RP_RAND_SEED() must be given (Borland's rand would bring its seed into DGROUP);
   rp_srand and rp_walltime exist only when RP_SRAND and RP_WALL_READ are given. TRACE.OUT's
   lines end in LF alone there. In the port, RP_FAR_STORAGE keeps the same variables in one
   static structure (to test that code on the host); the strings stay literals.

   rp_value(id, v), the hook RECORDED(id, x) of portable.h: a value the game reads from outside
   the program that no other stream holds (Ultima VI: farcoreleft(), the DOS version, the drive
   queries, the CPU speed), as MISC tag 10. Recording, x as read; replaying, the recorded value,
   with id checked (x is still evaluated). Compiled only when hookgame.h defines HOOK_RECORDED.

   and for the port, optionally: RP_PORT_IDLE() (rest a moment while the game waits on the clock),
   RP_PORT_CLOCK_READ(t) (UW2: port_clock_read, AIL's ticks
   under replay) and RP_PORT_SOUND, which makes the SOUND stream ask the port's own drivers
   (port_sound_read and port_sound_moment). UW2's is UW2Decomp's src/include/rpgame.h.

   The hooks (portable.h: GAME_TIME, KEY, MOUSE, MBUTTONS, JOY_READ, JOY_BUTTONS, WALL_TIME,
   SRAND, CHECKPOINT, SND_READ, SLAVE_TIMER) come here. Recording, each hook reads the world as
   the game would and writes the value it got to RECORD.OUT; replaying, it reads the value from
   REPLAY.IN instead and leaves the world alone. Both modes write STATE.OUT, the state dumps.
   In the DOS build the mode is chosen by the files: REPLAY.IN in the game's directory means
   replay, else record. The port chooses it from its command line (--record, --replay) and
   otherwise only reads the world (rp_request, set by the port's main before the game starts).

   The recording. The game polls its inputs hundreds of thousands of times a minute, almost
   always getting what it got last time, so each kind of input is a stream of runs: a run is
   how many calls in a row got one value (a word) and the value. The program makes its calls
   in the same order on replay, so the streams need not say how they interleave. Each stream
   is written in chunks as its buffer fills: a stream number (byte), a length (word) and the
   bytes, so the file is one sequence of chunks of the streams mixed. RECORD.OUT (and
   REPLAY.IN, the same), little-endian: RP_MAGIC, version (word, 4; 2 and 3 are read too, and
   differ only in SOUND), 0 (word), the number of hook calls at which the recording stopped (dword, 0
   if it never did); then the chunks.
   Version 5, the port only: version 4 with, right after the header, one chunk of stream 9
   (ENH), the enhancements the session was played with, their names comma-separated
   (runtime/port/sys/enhance.c); the port writes it only when one is on, and the DOS build,
   which reads versions 2 to 4, never replays it.
   Version 6, the port only: version 5 with its chunk of stream 9 always there (empty when no
   enhancement is on), written when the session's input script has cheats (a test's;
   runtime/port/sys/cheat.c), and each cheat as a chunk of stream 10 (CHEAT) where it ran: the
   number of the game's safe point it ran at (dword, counting from 1) and its text. The
   streams' readers skip those chunks; cheat.c reads them before the game starts and runs each
   again at its safe point. DOS has no cheats and never replays one.
   Version 7, the port only: version 6 (its chunk of stream 9 always there, its cheats if any)
   with, right after that chunk, one of stream 11 (START), the start level and square a mod set
   (runtime/port/sys/mods.c), a line for each: "start-level N", "start-square X,Y". Written only
   when one is set. DOS starts where the game does and never replays one.
     1 TIME     count, then a byte d: the clock is the last run's plus d, or d = FFh and the
                clock (dword) follows
     2 KEY      count, the key read's result (word), n (byte) and n pairs (offset, byte): the
                bytes of the key state RP_KEYSTATE that changed, as offsets into it; n = FFh is
                all RP_KEYSTATE_LEN bytes in order, as the first run has them
     3 MOUSE    count, the motion (two words)
     4 BUTTONS  count, the buttons (word)
     5 JOY      count, the joystick's position (two words)
     6 JOYB     count, its buttons (two words)
     7 MISC     a tag byte and its value, one call each: 7 WALL time()'s result (dword),
                8 SRAND a seed (word, checked on replay, not used), 9 CKPT a CHECKPOINT's
                number (word, checked), 10 VALUE an rp_value: its id (byte, checked) and the
                value (dword)
     8 SOUND    count, the value (word) of a read of the sound hardware's state (SND_READ),
                and (version 3) the moment of the run's first read: PIT input clocks since the
                start of the tick of the clock the game last read (pit_moment), FFFFh for
                none. Sessions with no sound card never read one. (Version 4) count 0 is a
                repeat: k (byte) and n (word), the last k runs again, n times over
                (snd_entry).
   Recording stops at RP_STOP_SCAN: the call count goes into the header. Replay stops at that
   call, or when a stream runs out, with a last dump; then the game shuts down as at the end of
   main (RP_SHUTDOWN) and exits, through C0's null pointer check in DOS. A count of FFFFFFFFh
   means no last call: the replay runs on until a stream runs out.

   The black box, in the port only: a player's session recorded with no state dumps, to the
   file rp_blackbox_name names (runtime/port/sys/blackbox.c sets rp_blackbox and the name, and
   rp_request to record), not stopped by RP_STOP_SCAN, and closed by rp_blackbox_close at the
   game's exit, at a host fault or when the window closes, with the call count left at
   FFFFFFFFh: live play wraps the 32-bit count within minutes, and a replay of a crash must
   run on into the code that crashed. rp_blackbox_close also closes a --record session's
   recording when the window closes (its header then has the call count it reached).
   The port may also set rp_blackbox for a replay that only shows a recording to the player:
   it then writes no STATE.OUT either. rp_take_over (port only) ends a replay between two hook
   calls, and the game goes on with live input.

   The dumps, STATE.OUT: a record per checkpoint, "CKPT", kind (word: 1 a CHECKPOINT, 2 every
   400h ticks of the replayed clock, 3 an input event, 4 the end, 5 the replay lost step, 6 a
   hook call, UWRPHOOK's),
   number (word), hook calls so far (dword), the clock (dword), sections (word), then each
   section: a four-character tag, its length (dword), its bytes. The common sections:
     RAND  Borland's rand seed (dword)
     NULL  DS:0..30h, the C0 null-pointer checksum's result (word, 0 when intact), and the
           interrupt vector table (400h); the port's are its stand-ins (port_null_near,
           port_null_far), so tools/replay.py checks this section in each build alone
     CNTS  the calls of each stream so far (eight dwords, TIME first), to show which kind
           of input a replay that went astray asked for once too often
     PAL, CRTC, VGA   in a full dump (a CHECKPOINT, a key, a change of buttons, the end): the
           DAC, 768 six-bit values; CRT controller registers 07, 09, 0C, 0D, 13, 18; the four
           planes of video memory, 64 KB each, plane 0 first
   and the game's own (UW2: the player record, the level, the far blocks' segments (SEGS), the
   3D frame buffer, the graphics library's data). A SEGS section, the segments of the far
   blocks as words, lets tools/replay.py treat a word that is block n's segment in one dump
   and block n's in the other as equal ([replay.segments]). tools/replay.py compares the dumps
   of two runs section by section.

   Environment, in both builds: UWRPCK=n (hex) a periodic dump every n clock ticks instead of
   400h; UWRPFB=1 sets fb for RP_DUMP (UW2: the frame buffer in every dump); UWRPTRACE=lo,hi
   every hook call while the clock is in [lo, hi) to TRACE.OUT, with its caller; UWRPFULL=lo,hi
   the periodic dumps while the clock is in [lo, hi) full ones; UWRPHOOK=lo,hi a full dump
   (kind 6) at every hook call whose count is in [lo, hi), to find the call after which a
   section first differs. The names are UW2's, kept so that its recordings and tools need no
   change. */
#include <io.h>
#include <fcntl.h>
#include <dos.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "rpgame.h"

#define RP_OFF      0
#define RP_RECORD   1
#define RP_REPLAY   2
#define RP_AUTO     3

#define S_TIME      1
#define S_KEY       2
#define S_MOUSE     3
#define S_BUTTONS   4
#define S_JOY       5
#define S_JOYB      6
#define S_MISC      7
#define S_SOUND     8
#define NSTREAMS    9                   /* 1..8 */

#define M_WALL      7
#define M_SRAND     8
#define M_CKPT      9

#define CK_NAMED    1
#define CK_PERIODIC 2
#define CK_INPUT    3
#define CK_END      4
#define CK_DESYNC   5
#define CK_HOOK     6                   /* UWRPHOOK: a full dump at a hook call */

#define M_VALUE     10                  /* rp_value */

#define KSTATE_LEN  RP_KEYSTATE_LEN
#define STOP_SCAN   RP_STOP_SCAN
#ifndef RP_CHUNK
#define RP_CHUNK    200
#endif
#ifndef RP_BOUNCE
#define RP_BOUNCE   512
#endif
#ifndef RP_TRACE_BUF
#define RP_TRACE_BUF 1500
#endif
#ifndef RP_OWN_STACK
#ifdef RP_FAR_STORAGE
#define RP_OWN_STACK 0
#else
#define RP_OWN_STACK 0x800
#endif
#endif
#define CHUNK       RP_CHUNK            /* bytes a stream buffers */
#define HDR_LEN     12

#ifndef RP_STOP_KEY
#define RP_STOP_KEY(r) (((r) >> 8 & 0xFF) == STOP_SCAN)
#endif
#ifndef RP_NULL_SUM_TO
#define RP_NULL_SUM_TO 0x31
#endif
#ifndef RP_SRAND
#ifndef RP_FAR_STORAGE
#define RP_SRAND(s) srand(s)
#endif
#endif
#ifndef RP_WALL_READ
#ifndef RP_FAR_STORAGE
#define RP_WALL_READ() time(NULL)
#endif
#endif
#ifdef HOOK_KEY_ARG                     /* the key read takes an argument (hookgame.h) */
#define RP_KEY_PARAMS int key_arg
#define RP_KEY_CALL() RP_KEY_READ(key_arg)
#else
#define RP_KEY_PARAMS void
#define RP_KEY_CALL() RP_KEY_READ()
#endif

/* RP_FAR_STORAGE (the first comment): RP_FAR is the qualifier of a pointer to replay.c's own
   data, far in DOS; RP_DOS_FAR marks what only DOS needs (rpfar.asm, int 21h, the PSP). */
#if defined(RP_FAR_STORAGE) && defined(__TURBOC__)
#define RP_DOS_FAR  1
#define RP_FAR      far
#define RP_FAR_SIZE 0x1800              /* rpfar.asm's RP_FAR_SIZE: the bytes for struct RpVars */
#if RP_OWN_STACK
#error RP_FAR_STORAGE has no own stack: RP_OWN_STACK must be 0
#endif
#if RP_BOUNCE < 256
#error RP_FAR_STORAGE: RP_BOUNCE must be at least 256 (dump_screen reads the DAC through it)
#endif
#ifndef RP_RAND_SEED
#error RP_FAR_STORAGE: rpgame.h must give RP_RAND_SEED() (the seed of Borland rand is DGROUP data)
#endif
#ifndef RP_MAGIC_TAG
#error RP_FAR_STORAGE: rpgame.h must give RP_MAGIC_TAG, RP_TAG of the four characters of RP_MAGIC
#endif
/* rpfar.asm's labels: far functions to Turbo C, so that their addresses are fixups, not data */
extern void cdecl rp_far_vars(void);
extern void cdecl rp_far_end(void);
extern void cdecl rp_s_replay_in(void);
extern void cdecl rp_s_record_out(void);
extern void cdecl rp_s_state_out(void);
extern void cdecl rp_s_trace_out(void);
extern void cdecl rp_s_sndcheck_out(void);
extern void cdecl rp_s_uwrpck(void);
extern void cdecl rp_s_uwrpfb(void);
extern void cdecl rp_s_uwrpfull(void);
extern void cdecl rp_s_uwrphook(void);
extern void cdecl rp_s_uwrptrace(void);
extern void cdecl rp_s_crtc_regs(void);
extern void cdecl rp_s_snd_reads(void);
extern void cdecl rp_s_snd_comma(void);
extern void cdecl rp_s_snd_where(void);
extern void cdecl rp_s_snd_ticks(void);
#define RP_S(label, lit) ((char far *)label)
#else
#define RP_FAR
#define RP_S(label, lit) lit
#endif

/* the section tags: a string literal, or under RP_FAR_STORAGE a dword of the four characters */
#define RP_TAG(a, b, c, d) ((uint32)(unsigned char)(a) | (uint32)(unsigned char)(b) << 8 | \
                            (uint32)(unsigned char)(c) << 16 | (uint32)(unsigned char)(d) << 24)
#ifdef RP_FAR_STORAGE
typedef uint32 RpTag;
#define TAG4(s, a, b, c, d) RP_TAG(a, b, c, d)
#else
typedef char *RpTag;
#define TAG4(s, a, b, c, d) s
#endif

/* the file I/O (the first comment) */
#ifdef RP_DOS_FAR
static int rp_dos_open(const char far *name, int create);
static int rp_dos_rw(int ah, int fd, const void far *buf, unsigned n);
static void rp_dos_seek(int fd, int32 off);
static void rp_dos_close(int fd);
#endif
#ifndef RP_OPEN_IN
#ifdef RP_DOS_FAR
#define RP_OPEN_IN(name)        rp_dos_open(name, 0)
#else
#define RP_OPEN_IN(name)        open(name, O_RDONLY | O_BINARY)
#endif
#endif
#ifndef RP_OPEN_OUT
#ifdef RP_DOS_FAR
#define RP_OPEN_OUT(name, fl)   rp_dos_open(name, 1)
#else
#define RP_OPEN_OUT(name, fl)   open(name, fl, 0x180)
#endif
#endif
#ifndef RP_READ
#ifdef RP_DOS_FAR
#define RP_READ(fd, buf, n)     rp_dos_rw(0x3F, fd, buf, n)
#else
#define RP_READ(fd, buf, n)     read(fd, buf, n)
#endif
#endif
#ifndef RP_WRITE
#ifdef RP_DOS_FAR
#define RP_WRITE(fd, buf, n)    rp_dos_rw(0x40, fd, buf, n)
#else
#define RP_WRITE(fd, buf, n)    write(fd, buf, n)
#endif
#endif
#ifndef RP_SEEK
#ifdef RP_DOS_FAR
#define RP_SEEK(fd, off)        rp_dos_seek(fd, off)
#else
#define RP_SEEK(fd, off)        lseek(fd, off, SEEK_SET)
#endif
#endif
#ifndef RP_CLOSE
#ifdef RP_DOS_FAR
#define RP_CLOSE(fd)            rp_dos_close(fd)
#else
#define RP_CLOSE(fd)            close(fd)
#endif
#endif

/* copies and comparisons of replay.c's own data: the C library's, or under RP_FAR_STORAGE
   replay.c's own loops over far pointers */
#ifdef RP_FAR_STORAGE
static void rp_move(void RP_FAR *d, const void RP_FAR *s, unsigned n);
static int rp_cmp(const void RP_FAR *a, const void RP_FAR *b, unsigned n);
#define RP_MEMCPY(d, s, n)  rp_move(d, s, n)
#define RP_MEMMOVE(d, s, n) rp_move(d, s, n)
#define RP_MEMCMP(a, b, n)  rp_cmp(a, b, n)
#else
#define RP_MEMCPY(d, s, n)  memcpy(d, s, n)
#define RP_MEMMOVE(d, s, n) memmove(d, s, n)
#define RP_MEMCMP(a, b, n)  memcmp(a, b, n)
#endif
#ifdef RP_DOS_FAR
static char far *rp_getenv(const char far *name);
static uint32 rp_hex(char far *s, char far **end);
typedef char far *RpEnvP;
#define RP_GETENV(name)     rp_getenv(name)
#define RP_HEX(s, end)      rp_hex(s, end)
#else
typedef char *RpEnvP;
#define RP_GETENV(name)     getenv(name)
#define RP_HEX(s, end)      strtoul(s, end, 16)
#endif

#ifndef __TURBOC__
/* enhance_on and enhance_names: sys/enhance.h, through compat.h, which the port force-includes;
   cheat_scripted: sys/cheat.h, and port_mods_active: sys/mods.h, the same way */
#define RP_MAX_VERSION 7                /* the port: 5 is 4 with the enhancements' chunk first,
                                           6 is 5 with the cheats' chunks too, 7 is 6 with the
                                           start's chunk second */
#define S_CHEAT     10                  /* format 6 and 7: a cheat run (runtime/port/sys/cheat.c) */
#define S_START     11                  /* format 7: a mod's start (runtime/port/sys/mods.c) */
#else
#define RP_MAX_VERSION 4
#endif

#ifndef __TURBOC__
/* The port's side (runtime/port): the emulated VGA's memory and registers, Borland's rand
   seed, and the stand-ins for DS:0 and the vector table. */
const unsigned char *vga_plane(int p);
unsigned char vga_reg_crtc(int i);
void vga_get_dac(unsigned char rgb6[768]);
uint32 port_rand_seed(void);
unsigned char *port_null_copy(int far_table);
#endif

/* A stream: recording, the run in hand (its count and value) and the bytes not yet written;
   replaying, where its next chunk is looked for, its chunk's bytes, and the run in hand. */
struct Stream {
    unsigned char buf[CHUNK + 8];
    int16 len, pos;
    int32 scan;                         /* replay: the file offset to look for its next chunk */
    uint16 count;                       /* the run: calls left (replay) or made (record) */
    uint32 v1;                          /* its value */
    int16 v2;
    uint16 sub;                         /* SOUND: the moment of the run's first call (rp_sound_at) */
    unsigned char kn;                   /* KEY: n */
    unsigned char kd[KSTATE_LEN * 2];   /* KEY: the pairs, or the whole state */
};

#ifndef RP_DOS_FAR
int16 rp_request = RP_AUTO;             /* the port sets it before the game starts */
#endif
#ifndef __TURBOC__
/* The port's black box (runtime/port/sys/blackbox.c): every player's session is recorded,
   with no state dumps and no stop at RP_STOP_SCAN, to the file blackbox.c names, so that a
   crash can be replayed. Its name is a host path (recordings/YYYYMMDD-HHMMSS/RECORD.OUT in the
   home directory), opened as it is: as a DOS path the game's 8.3 names cut it to
   RECORDIN/YYYYMMDD, a folder blackbox.c neither made nor prunes. */
int16 rp_blackbox;
const char *rp_blackbox_name;
#define BLACKBOX rp_blackbox
#define OPEN_RECORD(fl, mode) (rp_blackbox ? bc_open_host(rp_blackbox_name, fl, mode) : RP_OPEN_OUT("RECORD.OUT", fl))
/* a black box recording has no last call: live play can make tens of millions of hook calls
   a second (UW2: some 30 million, so the 32-bit count wraps every two minutes or so), and a
   replay of one runs on to the end of its streams (or into the code that crashed) */
#define NO_STOP (stop_at == 0xFFFFFFFFUL)
#else
#define BLACKBOX 0
#define OPEN_RECORD(fl, mode) RP_OPEN_OUT(RP_S(rp_s_record_out, "RECORD.OUT"), fl)
#define NO_STOP 0
#endif
#ifndef RP_FAR_STORAGE
static int16 rp_mode = -1;              /* RP_OFF, RP_RECORD or RP_REPLAY once started */
static int16 rp_version = 4;            /* of the file replayed: 2 has no SOUND moments, 3 no repeats */
static int16 log_fd = -1, dump_fd = -1;
static struct Stream st[NSTREAMS];
static unsigned char bounce[RP_BOUNCE];
static uint32 events, stop_at;
static uint32 t_now;                    /* the clock the game last read */
static uint32 t_last;                   /* TIME: the last run's clock, for the deltas */
static uint32 last_ck_time;
static uint32 ck_mask = ~(uint32)0x3FF;   /* periodic dumps every 400h ticks; UWRPCK=n (hex) for n */
static int dump_fb;                        /* UWRPFB: every dump holds the 3D frame buffer */
static uint32 full_lo, full_hi;            /* UWRPFULL=lo,hi: the periodic dumps in that clock range are full */
static uint32 hook_lo, hook_hi;            /* UWRPHOOK=lo,hi: a full dump at each hook call in that range */
static uint32 calls[NSTREAMS];
/* UWRPTRACE=lo,hi (hex clock values): every hook call while the clock is in [lo, hi) goes to
   TRACE.OUT as a line: the call count, the stream, the value, and in DOS the caller's return
   address (CS:IP, from the hook's stack frame), to find where two runs part. */
static int16 trace_fd = -1;
static uint32 trace_lo, trace_hi;
static char trace_buf[RP_TRACE_BUF];
static int16 trace_len;
static int16 last_buttons = -1;
static unsigned char kstate[KSTATE_LEN];
static char kstate_known;
static char finishing;
#endif

#ifdef RP_FAR_STORAGE
/* RP_FAR_STORAGE has no own stack, so the wrappers that would move the deep work onto it are
   that work itself, and desync is written out where it is used: every level of calls between a
   hook and int 21h costs the game's stack (the first comment: 256 bytes) */
static void rp_finish_on(int kind);
static void rp_dump_on(int kind, int n, int full);
static void chunk_write(int s);
#define rp_finish(kind)         do { if (!finishing) rp_finish_on(kind); } while (0)
#define rp_dump(kind, n, full)  rp_dump_on(kind, n, full)
#define chunk_out(s)            chunk_write(s)
#define desync(want, got)       do { rp_dump(CK_DESYNC, ((want) << 8) | ((got) & 0xFF), 1); rp_finish(-1); } while (0)
#else
static void rp_finish(int kind);
static void desync(int want, int got);
#endif
#ifndef RP_FAR_STORAGE
static uint16 snd_moment = 0xFFFF;      /* SOUND: rp_sound_at's moment of the read in hand */
static char snd_have;                   /* replaying: rp_sound_at has taken the read's value */
static uint16 snd_value;
#endif
/* SOUND's repeats. A game polling two digital buffers' status (UW2: SOUND.C's st[0] and st[1])
   reads 2, 0, 2, 0 ..., a run of one call each, and the port, which records no moments, made
   150 million such runs in six minutes of play, 900 MB of black box. So a SOUND run that
   continues a repeat of the last 1 to SND_REP runs is not written; the repeat is, as count 0,
   k and n (version 4). Both sides keep the last runs in snd_hist, newest last, the runs a
   repeat stands for included. */
#define SND_REP 4
struct SndRun { uint16 count, v, sub; };
#ifndef RP_FAR_STORAGE
static struct SndRun snd_hist[SND_REP], snd_pat[SND_REP];
static int snd_nhist, snd_k, snd_pos;   /* the repeat in hand: its period, where in it */
static uint16 snd_n;                    /* recording: its whole periods so far */
static uint32 snd_left;                 /* replaying: its runs still to come */
/* replaying in DOS: the reads where DOS's own driver gave another value than the recording's,
   and the clock ticks they spanned (SNDCHECK.OUT), the noise floor of the port's count */
static uint32 snd_reads, snd_diffs, snd_diff_ticks, snd_diff_clock;
#endif
static void snd_check_out(void);

/* Replay.c's own stack. The game calls the hooks on whatever stack it is running on, and some
   of its stacks are small: UW1 polls the mouse buttons on SYSENTRY.ASM's 0D4h-byte stack in
   DGROUP, below which lie the C library's near heap variables (__first, __last, __rover), so a
   full dump made there overran it and corrupted the heap, and DS:4 was written later through
   the heap's free list. In the DOS build the work that goes deep (opening the files, writing
   and reading chunks, the dumps, the trace, the end) runs on this stack instead, when the
   caller's stack is in DGROUP (SS = DS, as Turbo C's near pointers to locals need); in the
   port it runs where it is. */
#if defined(__TURBOC__) && RP_OWN_STACK
static unsigned char own_stack[RP_OWN_STACK];
static unsigned own_sp;
static int16 own_on;
#define OWN_STACK(stmt) do { \
    if (own_on || _SS != _DS) { stmt; } \
    else { own_on = 1; own_sp = _SP; _SP = (unsigned)(own_stack + sizeof own_stack); \
           stmt; _SP = own_sp; own_on = 0; } \
} while (0)
#else
#define OWN_STACK(stmt) do { stmt; } while (0)
#endif

#define NSLAVES 2                       /* SLAVE_TIMER's timers (below) */

#ifdef RP_FAR_STORAGE
/* RP_FAR_STORAGE (the first comment): the variables above, with their names, and the few
   below (refill_end, rp_start_on's hdr, the slave timers'), in one structure that rp_init
   fills with their first values at the first hook call: in DOS in rpfar.asm's segment, where
   they start as zeros; in the port one static. */
struct RpVars {
    char inited;                        /* rp_init has run */
#ifdef RP_DOS_FAR
    int16 rp_request;
#endif
    int16 rp_mode, rp_version, log_fd, dump_fd;
    struct Stream st[NSTREAMS];
    unsigned char bounce[RP_BOUNCE];
    uint32 events, stop_at, t_now, t_last, last_ck_time, ck_mask;
    int dump_fb;
    uint32 full_lo, full_hi, hook_lo, hook_hi;
    uint32 calls[NSTREAMS];
    int16 trace_fd;
    uint32 trace_lo, trace_hi;
    char trace_buf[RP_TRACE_BUF];
    int16 trace_len, last_buttons;
    unsigned char kstate[KSTATE_LEN];
    char kstate_known, finishing;
    uint16 snd_moment;
    char snd_have;
    uint16 snd_value;
    struct SndRun snd_hist[SND_REP], snd_pat[SND_REP];
    int snd_nhist, snd_k, snd_pos;
    uint16 snd_n;
    uint32 snd_left, snd_reads, snd_diffs, snd_diff_ticks, snd_diff_clock;
    int16 refill_end;
    unsigned char hdr[HDR_LEN];
    unsigned char dbuf[8];              /* dump_word, dump_dword, section */
    RpTimerFn slave_fn[NSLAVES];
    uint32 slave_period[NSLAVES], slave_last[NSLAVES];
    char slave_started[NSLAVES], slave_busy;
};
#ifdef RP_DOS_FAR
#define RpV ((struct RpVars far *)rp_far_vars)
/* a compile error here: struct RpVars has outgrown rpfar.asm's RP_FAR_SIZE (raise both) */
typedef char rp_far_fits[sizeof(struct RpVars) <= RP_FAR_SIZE ? 1 : -1];
#else
static struct RpVars rp_vars;
#define RpV (&rp_vars)
#endif
#define rp_inited       (RpV->inited)
#ifdef RP_DOS_FAR
#define rp_request      (RpV->rp_request)
#endif
#define rp_mode         (RpV->rp_mode)
#define rp_version      (RpV->rp_version)
#define log_fd          (RpV->log_fd)
#define dump_fd         (RpV->dump_fd)
#define st              (RpV->st)
#define bounce          (RpV->bounce)
#define events          (RpV->events)
#define stop_at         (RpV->stop_at)
#define t_now           (RpV->t_now)
#define t_last          (RpV->t_last)
#define last_ck_time    (RpV->last_ck_time)
#define ck_mask         (RpV->ck_mask)
#define dump_fb         (RpV->dump_fb)
#define full_lo         (RpV->full_lo)
#define full_hi         (RpV->full_hi)
#define hook_lo         (RpV->hook_lo)
#define hook_hi         (RpV->hook_hi)
#define calls           (RpV->calls)
#define trace_fd        (RpV->trace_fd)
#define trace_lo        (RpV->trace_lo)
#define trace_hi        (RpV->trace_hi)
#define trace_buf       (RpV->trace_buf)
#define trace_len       (RpV->trace_len)
#define last_buttons    (RpV->last_buttons)
#define kstate          (RpV->kstate)
#define kstate_known    (RpV->kstate_known)
#define finishing       (RpV->finishing)
#define snd_moment      (RpV->snd_moment)
#define snd_have        (RpV->snd_have)
#define snd_value       (RpV->snd_value)
#define snd_hist        (RpV->snd_hist)
#define snd_pat         (RpV->snd_pat)
#define snd_nhist       (RpV->snd_nhist)
#define snd_k           (RpV->snd_k)
#define snd_pos         (RpV->snd_pos)
#define snd_n           (RpV->snd_n)
#define snd_left        (RpV->snd_left)
#define snd_reads       (RpV->snd_reads)
#define snd_diffs       (RpV->snd_diffs)
#define snd_diff_ticks  (RpV->snd_diff_ticks)
#define snd_diff_clock  (RpV->snd_diff_clock)
#define refill_end      (RpV->refill_end)
#define hdr             (RpV->hdr)
#define dbuf            (RpV->dbuf)
#define slave_fn        (RpV->slave_fn)
#define slave_period    (RpV->slave_period)
#define slave_last      (RpV->slave_last)
#define slave_started   (RpV->slave_started)
#define slave_busy      (RpV->slave_busy)

/* the first values of the variables that do not start at zero; and in DOS, if rpfar.asm's
   segment is too small for the structure (a mismatched RP_FAR_SIZE), the harness stays off */
static void rp_init(void)
{
#ifdef RP_DOS_FAR
    if (FP_OFF((void far *)rp_far_end) - FP_OFF((void far *)rp_far_vars) < sizeof(struct RpVars)) {
        rp_mode = RP_OFF;               /* rp_mode is near the start, inside the segment */
        rp_inited = 1;
        return;
    }
    rp_request = RP_AUTO;
#endif
    rp_mode = -1;
    rp_version = 4;
    log_fd = dump_fd = trace_fd = -1;
    ck_mask = ~(uint32)0x3FF;
    last_buttons = -1;
    snd_moment = 0xFFFF;
    hdr[0] = (unsigned char)RP_MAGIC_TAG;
    hdr[1] = (unsigned char)(RP_MAGIC_TAG >> 8);
    hdr[2] = (unsigned char)(RP_MAGIC_TAG >> 16);
    hdr[3] = (unsigned char)(RP_MAGIC_TAG >> 24);
    hdr[4] = 4;                         /* the version; the rest stays 0 */
    rp_inited = 1;
}

static void rp_move(void RP_FAR *d, const void RP_FAR *s, unsigned n)
{
    unsigned char RP_FAR *dp = (unsigned char RP_FAR *)d;
    const unsigned char RP_FAR *sp = (const unsigned char RP_FAR *)s;
    while (n--) *dp++ = *sp++;          /* forwards: memmove's one use moves down */
}

static int rp_cmp(const void RP_FAR *a, const void RP_FAR *b, unsigned n)
{
    const unsigned char RP_FAR *ap = (const unsigned char RP_FAR *)a;
    const unsigned char RP_FAR *bp = (const unsigned char RP_FAR *)b;
    for (; n; n--, ap++, bp++)
        if (*ap != *bp) return *ap - *bp;
    return 0;
}
#endif

#ifdef RP_DOS_FAR
/* int 21h through intdosx (DS:DX the far buffer or name) and intdos: a handle or a count, or
   -1 when DOS sets the carry */
static int rp_dos_open(const char far *name, int create)
{
    union REGS r;
    struct SREGS sr;
    r.x.ax = create ? 0x3C00 : 0x3D00;  /* create (truncating) or open to read */
    r.x.cx = 0;
    r.x.dx = FP_OFF(name);
    sr.ds = sr.es = FP_SEG(name);
    intdosx(&r, &r, &sr);
    return r.x.cflag ? -1 : (int)r.x.ax;
}

static int rp_dos_rw(int ah, int fd, const void far *buf, unsigned n)
{
    union REGS r;
    struct SREGS sr;
    if (fd < 0 || !n) return 0;         /* a count of 0 would truncate the file */
    r.h.ah = (unsigned char)ah;
    r.x.bx = fd;
    r.x.cx = n;
    r.x.dx = FP_OFF(buf);
    sr.ds = sr.es = FP_SEG(buf);
    intdosx(&r, &r, &sr);
    return r.x.cflag ? -1 : (int)r.x.ax;
}

static void rp_dos_seek(int fd, int32 off)
{
    union REGS r;
    r.x.ax = 0x4200;
    r.x.bx = fd;
    r.x.cx = (unsigned)(off >> 16);
    r.x.dx = (unsigned)off;
    intdos(&r, &r);
}

static void rp_dos_close(int fd)
{
    union REGS r;
    if (fd < 0) return;
    r.h.ah = 0x3E;
    r.x.bx = fd;
    intdos(&r, &r);
}

/* the environment switches: the value of NAME in the PSP's environment block, or 0 */
static char far *rp_getenv(const char far *name)
{
    char far *e = (char far *)MK_FP(*(unsigned far *)MK_FP(_psp, 0x2C), 0);
    const char far *n;
    char far *q;
    while (*e) {
        for (n = name, q = e; *n && *q == *n; n++, q++)
            ;
        if (!*n && *q == '=') return q + 1;
        while (*e++)
            ;
    }
    return 0;
}

/* strtoul(s, end, 16) without its whitespace and 0x */
static uint32 rp_hex(char far *s, char far **end)
{
    uint32 v = 0;
    int d;
    for (;; s++) {
        d = *s;
        if (d >= '0' && d <= '9') d -= '0';
        else if (d >= 'A' && d <= 'F') d -= 'A' - 10;
        else if (d >= 'a' && d <= 'f') d -= 'a' - 10;
        else break;
        v = v << 4 | d;
    }
    if (end) *end = s;
    return v;
}
#endif

/* ---- the recording ------------------------------------------------------------------- */

static void chunk_write(int s)
{
    unsigned char h[3];
    struct Stream RP_FAR *p = &st[s];
    if (!p->len) return;
    h[0] = (unsigned char)s;
    h[1] = (unsigned char)p->len;
    h[2] = (unsigned char)(p->len >> 8);
    RP_WRITE(log_fd, h, 3);
    RP_WRITE(log_fd, p->buf, p->len);
    p->len = 0;
}

#ifndef RP_FAR_STORAGE
static void chunk_out(int s)
{
    OWN_STACK(chunk_write(s));
}
#endif

static void put_byte(int s, int b)
{
    st[s].buf[st[s].len++] = (unsigned char)b;
}

static void put_word(int s, unsigned w)
{
    put_byte(s, w & 0xFF);
    put_byte(s, (w >> 8) & 0xFF);
}

static void put_dword(int s, uint32 d)
{
    put_word(s, (unsigned)(d & 0xFFFF));
    put_word(s, (unsigned)(d >> 16));
}

static void snd_push(struct SndRun RP_FAR *r)
{
    if (snd_nhist == SND_REP) {
        RP_MEMMOVE(snd_hist, snd_hist + 1, (SND_REP - 1) * sizeof *snd_hist);
        snd_nhist--;
    }
    snd_hist[snd_nhist++] = *r;
}

static int snd_same(struct SndRun RP_FAR *a, struct SndRun RP_FAR *b)
{
    return a->count == b->count && a->v == b->v && a->sub == b->sub;
}

static void snd_put(struct SndRun RP_FAR *r)
{
    if (st[S_SOUND].len > CHUNK - 8) chunk_out(S_SOUND);
    put_word(S_SOUND, r->count);
    put_word(S_SOUND, r->v);
    put_word(S_SOUND, r->sub);
}

/* the repeat in hand written: its whole periods as one entry, the runs of a period it had
   begun as they are */
static void snd_rep_out(void)
{
    int i;
    if (!snd_k) return;
    if (snd_n) {
        if (st[S_SOUND].len > CHUNK - 8) chunk_out(S_SOUND);
        put_word(S_SOUND, 0);
        put_byte(S_SOUND, snd_k);
        put_word(S_SOUND, snd_n);
    }
    for (i = 0; i < snd_pos; i++) snd_put(&snd_pat[i]);
    snd_k = 0;
}

/* a finished SOUND run: it continues the repeat in hand, or starts one, or is written */
static void snd_entry(struct SndRun RP_FAR *r)
{
    int k;
    if (snd_k) {
        if (snd_same(r, &snd_pat[snd_pos])) {
            snd_push(r);
            if (++snd_pos == snd_k) {
                snd_pos = 0;
                if (++snd_n == 0xFFFF) snd_rep_out();
            }
            return;
        }
        snd_rep_out();
    }
    for (k = 1; k <= snd_nhist; k++)
        if (snd_same(r, &snd_hist[snd_nhist - k])) {
            RP_MEMCPY(snd_pat, snd_hist + snd_nhist - k, k * sizeof *snd_pat);
            snd_k = k;
            snd_n = k == 1;
            snd_pos = k == 1 ? 0 : 1;
            snd_push(r);
            return;
        }
    snd_put(r);
    snd_push(r);
}

/* the run in hand of stream s, written out (an entry is under 300 bytes, so a stream's
   buffer is written whenever it might not hold the next) */
static void run_out(int s)
{
    struct Stream RP_FAR *p = &st[s];
    int i;
    if (!p->count) return;
    if (s == S_SOUND) {
        struct SndRun r;
        r.count = p->count;
        r.v = (uint16)p->v1;
        r.sub = p->sub;
        snd_entry(&r);
        p->count = 0;
        return;
    }
    if (p->len > CHUNK - 8 || (s == S_KEY && p->len + 4 + (p->kn == 0xFF ? KSTATE_LEN : 2 * p->kn) > CHUNK))
        chunk_out(s);
    put_word(s, p->count);
    switch (s) {
    case S_TIME:
        if (p->v1 - t_last < 0xFF) put_byte(s, (int)(p->v1 - t_last));
        else {
            put_byte(s, 0xFF);
            put_dword(s, p->v1);
        }
        t_last = p->v1;
        break;
    case S_KEY:
        put_word(s, (unsigned)p->v1);
        put_byte(s, p->kn);
        for (i = 0; i < (p->kn == 0xFF ? KSTATE_LEN : 2 * p->kn); i++) {
            if (p->len >= CHUNK) chunk_out(s);
            put_byte(s, p->kd[i]);
        }
        break;
    case S_BUTTONS:
        put_word(s, (unsigned)p->v1);
        break;
    default:                            /* MOUSE, JOY, JOYB */
        put_word(s, (unsigned)p->v1);
        put_word(s, (unsigned)p->v2);
        break;
    }
    p->count = 0;
}

/* a call that got v1, v2: the run grows, or the run is written and a new one starts */
static void record(int s, uint32 v1, int v2)
{
    struct Stream RP_FAR *p = &st[s];
    if (p->count && p->v1 == v1 && p->v2 == v2 && p->count < 0xFFFF && (s != S_KEY || p->kn == 0)) {
        p->count++;
        return;
    }
    run_out(s);
    p->v1 = v1;
    p->v2 = v2;
    p->kn = 0;
    if (s == S_SOUND) p->sub = snd_moment;
    p->count = 1;
}

static void misc_out(int tag, uint32 v, int dword)
{
    if (st[S_MISC].len > CHUNK - 8) chunk_out(S_MISC);
    put_byte(S_MISC, tag);
    if (dword) put_dword(S_MISC, v);
    else put_word(S_MISC, (unsigned)v);
}

/* ---- the replay ---------------------------------------------------------------------- */

/* the next byte of stream s: its next chunk is found by reading the chunk headers from where
   the last one ended, or -1 at the end of the file */
#ifndef RP_FAR_STORAGE
static int16 refill_end;
#endif

static void refill(int s)
{
    struct Stream RP_FAR *p = &st[s];
    unsigned char h[3];
    unsigned n;
    while (p->pos >= p->len) {
        RP_SEEK(log_fd, p->scan);
        if (RP_READ(log_fd, h, 3) != 3) { refill_end = 1; return; }
        n = h[1] | h[2] << 8;
        p->scan += 3 + n;
        if (h[0] == s && n <= sizeof p->buf) {
            p->len = RP_READ(log_fd, p->buf, n);
            p->pos = 0;
        }
    }
}

static int get_byte(int s)
{
    struct Stream RP_FAR *p = &st[s];
    if (p->pos >= p->len) {
        refill_end = 0;
        OWN_STACK(refill(s));
        if (refill_end) return -1;
    }
    return p->buf[p->pos++];
}

static unsigned get_word(int s)
{
    unsigned lo = get_byte(s) & 0xFF;
    return lo | (get_byte(s) & 0xFF) << 8;
}

static uint32 get_dword(int s)
{
    uint32 lo = get_word(s);
    return lo | (uint32)get_word(s) << 16;
}

/* SOUND's next run: from the repeat in hand, or read, which may start a repeat */
static void snd_next(struct Stream RP_FAR *p)
{
    struct SndRun r;
    int c;
    if (!snd_left) {
        c = get_byte(S_SOUND);
        if (c < 0) rp_finish(CK_END);
        r.count = c | get_byte(S_SOUND) << 8;
        if (r.count == 0 && rp_version >= 4) {
            snd_k = get_byte(S_SOUND);
            snd_left = (uint32)get_word(S_SOUND) * snd_k;
            if (snd_k < 1 || snd_k > snd_nhist || !snd_left) desync(S_SOUND, 0);
            RP_MEMCPY(snd_pat, snd_hist + snd_nhist - snd_k, snd_k * sizeof *snd_pat);
            snd_pos = 0;
        } else {
            r.v = get_word(S_SOUND);
            r.sub = rp_version >= 3 ? get_word(S_SOUND) : 0xFFFF;
        }
    }
    if (snd_left) {
        r = snd_pat[snd_pos];
        if (++snd_pos == snd_k) snd_pos = 0;
        snd_left--;
    }
    if (r.count == 0) desync(S_SOUND, 0);
    snd_push(&r);
    p->count = r.count;
    p->v1 = r.v;
    p->sub = r.sub;
}

/* the next call of stream s: when its run is used up the next run is read (and a key run's
   state applied); a stream that has run out ends the replay */
static struct Stream RP_FAR *replayed(int s)
{
    struct Stream RP_FAR *p = &st[s];
    int i, c, n;
    if (p->count == 0 && s == S_SOUND)
        snd_next(p);
    else if (p->count == 0) {
        c = get_byte(s);
        if (c < 0) rp_finish(CK_END);
        p->count = c | get_byte(s) << 8;
        switch (s) {
        case S_TIME:
            c = get_byte(s);
            p->v1 = c == 0xFF ? get_dword(s) : p->v1 + c;
            break;
        case S_KEY:
            p->v1 = get_word(s);
            n = get_byte(s);
            if (n == 0xFF)
                for (i = 0; i < KSTATE_LEN; i++) RP_KEYSTATE[i] = (unsigned char)get_byte(s);
            else
                while (n-- > 0) {
                    i = get_byte(s);
                    RP_KEYSTATE[i] = (unsigned char)get_byte(s);
                }
            break;
        case S_BUTTONS:
            p->v1 = get_word(s);
            break;
        default:
            p->v1 = get_word(s);
            p->v2 = get_word(s);
            break;
        }
        if (p->count == 0) desync(s, 0);
    }
    p->count--;
    return p;
}

/* ---- starting and stopping -------------------------------------------------------- */

static void rp_start_on(void)
{
#ifndef RP_FAR_STORAGE
    static char hdr[] = RP_MAGIC "\4\0\0\0\0\0\0\0";
#endif
    int s;
#ifdef RP_START
    RP_START();
#endif
    rp_mode = RP_OFF;
    if (rp_request == RP_OFF) return;
    if (rp_request != RP_RECORD) {
        log_fd = RP_OPEN_IN(RP_S(rp_s_replay_in, "REPLAY.IN"));
        if (log_fd >= 0) {
            RP_READ(log_fd, bounce, HDR_LEN);
            if (RP_MEMCMP(bounce, hdr, 4) || (bounce[4] < 2 || bounce[4] > RP_MAX_VERSION) || bounce[5]) {
                RP_CLOSE(log_fd);
                return;
            }
            rp_version = bounce[4];
            stop_at = bounce[8] | (uint32)bounce[9] << 8 | (uint32)bounce[10] << 16 | (uint32)bounce[11] << 24;
            for (s = 1; s < NSTREAMS; s++) st[s].scan = HDR_LEN;
#ifndef __TURBOC__
            if (bounce[4] == 7 && !port_mods_active())  /* main did not read it: not the session recorded */
                port_fatal("the recording has a mod's start level or square, which this port does not take");
            if (bounce[4] >= 5) {
                /* skip the enhancements' chunk (stream 9): main applied them before the game
                   started; the streams start after it, and the rest is version 4's (the cheats'
                   chunks, stream 10, and 7's start, stream 11, the streams' readers skip;
                   cheat.c and mods.c have read them) */
                unsigned char c[3];
                read(log_fd, c, 3);
                for (s = 1; s < NSTREAMS; s++) st[s].scan = HDR_LEN + 3 + (c[1] | c[2] << 8);
                rp_version = 4;
            }
#endif
            rp_mode = RP_REPLAY;
        } else if (rp_request == RP_REPLAY)
            return;
    }
    if (rp_mode == RP_OFF) {
        log_fd = OPEN_RECORD(O_WRONLY | O_CREAT | O_TRUNC | O_BINARY, 0x180);
        if (log_fd < 0) return;
        rp_mode = RP_RECORD;
#ifndef __TURBOC__
        if (enhance_on || cheat_scripted() || port_mods_active()) {
            /* format 5: the enhancements the session is played with, as one chunk of stream 9
               after the header (enhance.c reads it before the game starts); 6 when the input
               script has cheats, which follow as chunks of stream 10 (rp_cheat_put); 7 when a
               mod's start is set, the next chunk, of stream 11 */
            char names[512], h5[HDR_LEN];
            unsigned n = (unsigned)strlen(enhance_names(enhance_on, names, sizeof names));
            unsigned char c[3];
            memcpy(h5, hdr, HDR_LEN);
            h5[4] = port_mods_active() ? 7 : cheat_scripted() ? 6 : 5;
            write(log_fd, h5, HDR_LEN);
            c[0] = 9;
            c[1] = (unsigned char)n;
            c[2] = (unsigned char)(n >> 8);
            write(log_fd, c, 3);
            write(log_fd, names, n);
            if (port_mods_active()) {
                n = (unsigned)port_mods_text(names, sizeof names);
                c[0] = S_START;
                c[1] = (unsigned char)n;
                c[2] = (unsigned char)(n >> 8);
                write(log_fd, c, 3);
                write(log_fd, names, n);
            }
        } else
#endif
        RP_WRITE(log_fd, hdr, HDR_LEN);
    }
    if (BLACKBOX) return;
    dump_fd = RP_OPEN_OUT(RP_S(rp_s_state_out, "STATE.OUT"), O_WRONLY | O_CREAT | O_TRUNC | O_BINARY);
    if (RP_GETENV(RP_S(rp_s_uwrpck, "UWRPCK"))) ck_mask = ~(RP_HEX(RP_GETENV(RP_S(rp_s_uwrpck, "UWRPCK")), 0) - 1);
    if (RP_GETENV(RP_S(rp_s_uwrpfb, "UWRPFB"))) dump_fb = 1;
    if (RP_GETENV(RP_S(rp_s_uwrpfull, "UWRPFULL"))) {
        RpEnvP e = RP_GETENV(RP_S(rp_s_uwrpfull, "UWRPFULL"));
        full_lo = RP_HEX(e, &e);
        full_hi = *e ? RP_HEX(e + 1, 0) : 0xFFFFFFFFUL;
    }
    if (RP_GETENV(RP_S(rp_s_uwrphook, "UWRPHOOK"))) {
        RpEnvP e = RP_GETENV(RP_S(rp_s_uwrphook, "UWRPHOOK"));
        hook_lo = RP_HEX(e, &e);
        hook_hi = *e ? RP_HEX(e + 1, 0) : 0xFFFFFFFFUL;
    }
    if (RP_GETENV(RP_S(rp_s_uwrptrace, "UWRPTRACE"))) {
        RpEnvP e = RP_GETENV(RP_S(rp_s_uwrptrace, "UWRPTRACE"));
        trace_lo = RP_HEX(e, &e);
        trace_hi = *e ? RP_HEX(e + 1, 0) : 0xFFFFFFFFUL;
        trace_fd = RP_OPEN_OUT(RP_S(rp_s_trace_out, "TRACE.OUT"), O_WRONLY | O_CREAT | O_TRUNC | O_TEXT);
    }
}

#ifndef __TURBOC__
/* format 6 and 7: a cheat run at the game's safe point POLL (sys/cheat.c), recorded as a chunk of
   stream 10 of its own, the poll (dword) and the text, when a recording is being made */
void rp_cheat_put(uint32_t poll, const char *text)
{
    unsigned char c[3 + 4 + 128];
    unsigned n = (unsigned)strlen(text);
    if (rp_mode != RP_RECORD || log_fd < 0) return;
    if (n > 128) n = 128;
    c[0] = S_CHEAT;
    c[1] = (unsigned char)(n + 4);
    c[2] = (unsigned char)((n + 4) >> 8);
    c[3] = (unsigned char)poll;
    c[4] = (unsigned char)(poll >> 8);
    c[5] = (unsigned char)(poll >> 16);
    c[6] = (unsigned char)(poll >> 24);
    memcpy(c + 7, text, n);
    write(log_fd, c, 7 + n);
}
#endif

static void rp_start(void)
{
#ifdef RP_FAR_STORAGE
    if (!rp_inited) rp_init();
#endif
    if (rp_mode >= 0) return;
    OWN_STACK(rp_start_on());
}

/* recording: every run and chunk written, and the call count it stopped at in the header; a
   black box's is always FFFFFFFFh (NO_STOP), however it ended (rp_blackbox_close, rp_halt, the
   game's exit) */
static void record_close(void)
{
    unsigned char b[4];
    uint32 n = BLACKBOX ? 0xFFFFFFFFUL : events;
    int s;
    for (s = 1; s < NSTREAMS; s++) {
        run_out(s);
        if (s == S_SOUND) snd_rep_out();
        chunk_out(s);
    }
    b[0] = (unsigned char)n;
    b[1] = (unsigned char)(n >> 8);
    b[2] = (unsigned char)(n >> 16);
    b[3] = (unsigned char)(n >> 24);
    RP_SEEK(log_fd, 8);
    RP_WRITE(log_fd, b, 4);
}

/* ---- the state dump ---------------------------------------------------------------- */

#ifdef RP_FAR_STORAGE
/* each a single write, the words from dbuf (fewer calls deep: the first comment's 256 bytes) */
#define dump_bytes(p, n)    RP_WRITE(dump_fd, p, n)

static void dump_put(uint32 d, int at)
{
    dbuf[at] = (unsigned char)d;
    dbuf[at + 1] = (unsigned char)(d >> 8);
    dbuf[at + 2] = (unsigned char)(d >> 16);
    dbuf[at + 3] = (unsigned char)(d >> 24);
}

static void dump_word(unsigned w)
{
    dump_put(w, 0);
    RP_WRITE(dump_fd, dbuf, 2);
}

static void dump_dword(uint32 d)
{
    dump_put(d, 0);
    RP_WRITE(dump_fd, dbuf, 4);
}

/* a section's header: its tag, TAG4("NAME", 'N', 'A', 'M', 'E') or RP_TAG('N', 'A', 'M', 'E'),
   and its length */
static void section(RpTag tag, uint32 len)
{
    dump_put(tag, 0);
    dump_put(len, 4);
    RP_WRITE(dump_fd, dbuf, 8);
}
#else
static void dump_bytes(void RP_FAR *p, unsigned n)
{
    RP_WRITE(dump_fd, p, n);
}

static void dump_word(unsigned w)
{
    unsigned char b[2];
    b[0] = (unsigned char)w;
    b[1] = (unsigned char)(w >> 8);
    dump_bytes(b, 2);
}

static void dump_dword(uint32 d)
{
    dump_word((unsigned)(d & 0xFFFF));
    dump_word((unsigned)(d >> 16));
}

/* a section's header: its tag, TAG4("NAME", 'N', 'A', 'M', 'E'), and its length */
static void section(RpTag tag, uint32 len)
{
    dump_bytes(tag, 4);
    dump_dword(len);
}
#endif

/* far bytes to the dump through a near buffer; under RP_FAR_STORAGE in DOS straight from where
   they are, in pieces that stay inside one segment */
static void dump_far(unsigned char far *p, uint32 n)
{
    unsigned k;
#ifdef RP_DOS_FAR
    while (n) {
        p = (unsigned char far *)MK_FP(FP_SEG(p) + (FP_OFF(p) >> 4), FP_OFF(p) & 15);
        k = n > 0x8000UL ? 0x8000 : (unsigned)n;
        dump_bytes(p, k);
        p += k;
        n -= k;
    }
#else
    while (n) {
        k = n > sizeof bounce ? sizeof bounce : (unsigned)n;
        FAR_COPY(bounce, p, k);
        dump_bytes(bounce, k);
        p += k;
        n -= k;
    }
#endif
}

/* Borland's rand seed, unless rpgame.h says where the game's is (RP_RAND_SEED). In DOS it is a
   static of the C library's rand module; srand's code
   stores to it with mov [Seed],ax at its byte 6 (A3 lo hi), so its DGROUP offset is the word
   at srand + 7 (TC++ 1.01's CM.LIB, checked against UW2.EXE; profiles/borland-tc101). */
static uint32 rand_seed(void)
{
#ifdef RP_RAND_SEED
    return RP_RAND_SEED();
#else
#ifdef __TURBOC__
    unsigned char far *code = (unsigned char far *)srand;
    unsigned off = code[7] | code[8] << 8;
    return *(uint32 *)off;
#else
    return port_rand_seed();
#endif
#endif
}

static void dump_rand(void)
{
    section(TAG4("RAND", 'R', 'A', 'N', 'D'), 4);
    dump_dword(rand_seed());
}

static void dump_null(void)
{
    unsigned char far *ds0;
    unsigned char far *ivt;
    unsigned sum, i;
#ifdef __TURBOC__
    ds0 = (unsigned char far *)MK_FP(_DS, 0);
    ivt = (unsigned char far *)MK_FP(0, 0);
#else
    ds0 = port_null_copy(0);
    ivt = port_null_copy(1);
#endif
    for (sum = 0, i = RP_NULL_SUM_FROM; i < RP_NULL_SUM_TO; i++)
        sum += ds0[i];
    section(TAG4("NULL", 'N', 'U', 'L', 'L'), 0x31 + 2 + 0x400);
    dump_far(ds0, 0x31);
    dump_word(sum - RP_NULL_SUM);
    dump_far(ivt, 0x400);
}

static void dump_screen(void)
{
#ifdef RP_DOS_FAR
    unsigned char far *regs = (unsigned char far *)rp_s_crtc_regs;
#else
    static unsigned char regs[6] = { 0x07, 0x09, 0x0C, 0x0D, 0x13, 0x18 };
#endif
    unsigned char crtc[6];
    int p, i;
#ifdef __TURBOC__
    unsigned gi, rm, ci;
    unsigned off;
#else
    unsigned char dac[768];
#endif

#ifdef __TURBOC__
    /* the DAC, read from the card (the game never reads it, so its read index is ours) */
    section(TAG4("PAL ", 'P', 'A', 'L', ' '), 768);
    outportb(0x3C7, 0);
    for (i = 0; i < 768; i++) {
        bounce[i & 0xFF] = inportb(0x3C9);
        if ((i & 0xFF) == 0xFF) dump_bytes(bounce, 256);
    }
    ci = inportb(0x3D4);
    for (i = 0; i < 6; i++) {
        outportb(0x3D4, regs[i]);
        crtc[i] = inportb(0x3D5);
    }
    outportb(0x3D4, ci);
    section(TAG4("CRTC", 'C', 'R', 'T', 'C'), 6);
    dump_bytes(crtc, 6);
    /* the planes, through the graphics controller's read map; its index and the read map
       are put back */
    section(TAG4("VGA ", 'V', 'G', 'A', ' '), 0x40000L);
    gi = inportb(0x3CE);
    outportb(0x3CE, 4);
    rm = inportb(0x3CF);
    for (p = 0; p < 4; p++) {
        outportb(0x3CF, p);
        off = 0;
        do {
#ifdef RP_DOS_FAR
            dump_bytes((unsigned char far *)MK_FP(0xA000, off), 0x8000);
            off += 0x8000;
#else
            movedata(0xA000, off, _DS, (unsigned)bounce, sizeof bounce);
            dump_bytes(bounce, sizeof bounce);
            off += sizeof bounce;
#endif
        } while (off);
    }
    outportb(0x3CF, rm);
    outportb(0x3CE, gi);
#else
    section(TAG4("PAL ", 'P', 'A', 'L', ' '), 768);
    vga_get_dac(dac);
    dump_bytes(dac, 768);
    for (i = 0; i < 6; i++)
        crtc[i] = vga_reg_crtc(regs[i]);
    section(TAG4("CRTC", 'C', 'R', 'T', 'C'), 6);
    dump_bytes(crtc, 6);
    section(TAG4("VGA ", 'V', 'G', 'A', ' '), 0x40000L);
    for (p = 0; p < 4; p++)
        dump_far((unsigned char far *)vga_plane(p), 0x10000L);
#endif
}

static void dump_counts(void)
{
    int i;
    section(TAG4("CNTS", 'C', 'N', 'T', 'S'), 4 * (NSTREAMS - 1));
    for (i = 1; i < NSTREAMS; i++) dump_dword(calls[i]);
}

static void rp_dump_on(int kind, int n, int full)
{
    int level;
    if (dump_fd < 0) return;
#ifdef RP_FAR_STORAGE
    dump_dword(RP_TAG('C', 'K', 'P', 'T'));
#else
    dump_bytes("CKPT", 4);
#endif
    dump_word(kind);
    dump_word(n);
    dump_dword(events);
    dump_dword(t_now);
    level = (RP_LEVEL) != 0;
    dump_word(RP_NSECTIONS(full, level, dump_fb));
    RP_DUMP(full, level, dump_fb);
}

#ifndef RP_FAR_STORAGE
static void rp_dump(int kind, int n, int full)
{
    OWN_STACK(rp_dump_on(kind, n, full));
}

/* The replay has gone astray: stream want did not give what the game asked for. */
static void desync(int want, int got)
{
    rp_dump(CK_DESYNC, (want << 8) | (got & 0xFF), 1);
    rp_finish(-1);
}
#endif

/* The end: a last full dump, the files closed, and the game shut down as main does. A
   negative kind means the dump is written already (desync). */
static void rp_finish_on(int kind)
{
    finishing = 1;
    if (rp_mode == RP_RECORD) record_close();
    if (rp_mode == RP_REPLAY) snd_check_out();
    if (kind >= 0) rp_dump(kind, 0, 1);
    if (trace_fd >= 0) {
        RP_WRITE(trace_fd, trace_buf, trace_len);
        RP_CLOSE(trace_fd);
    }
    RP_CLOSE(log_fd);
    if (dump_fd >= 0) RP_CLOSE(dump_fd);
    RP_SHUTDOWN();
    exit(0);
}

#ifndef RP_FAR_STORAGE
static void rp_finish(int kind)
{
    if (finishing) return;
    OWN_STACK(rp_finish_on(kind));
}
#endif

#ifndef __TURBOC__
/* The port stops at a stub or an unported path (port_halt): the recording so far and a last
   full dump (kind END, number 1) are written, so a replay that stops early still compares
   up to where it stopped. */
void rp_halt(void)
{
    if (rp_mode <= RP_OFF || finishing) return;
    finishing = 1;
    if (rp_mode == RP_RECORD) record_close();
    rp_dump(CK_END, 1, 1);
    close(log_fd);
    if (dump_fd >= 0) close(dump_fd);
}
#endif

/* Every hook starts here. The call count names the moment for the dumps, and a replay stops
   at the call the recording stopped at. */
static int begin(void)
{
    rp_start();
    if (rp_mode == RP_OFF || finishing) return 0;
    events++;
    if (rp_mode == RP_REPLAY && events == stop_at && !NO_STOP) rp_finish(CK_END);
    if (events >= hook_lo && events < hook_hi && dump_fd >= 0) rp_dump(CK_HOOK, 0, 1);
    return 1;
}

static void hex(char RP_FAR *p, uint32 v, int n)
{
    while (n--) {
#ifdef RP_FAR_STORAGE
        unsigned d = (unsigned)v & 15;
        p[n] = (char)(d < 10 ? '0' + d : 'A' - 10 + d);
#else
        p[n] = "0123456789ABCDEF"[(unsigned)v & 15];
#endif
        v >>= 4;
    }
}

/* one trace line: the call count, the stream, the value, the caller (under RP_FAR_STORAGE
   written in trace_buf where it goes) */
static void trace(int s, uint32 v, unsigned cs, unsigned ip)
{
#ifdef RP_FAR_STORAGE
    char RP_FAR *line;
#else
    char line[48];
#endif
#ifdef __TURBOC__
    /* and the caller's caller, one frame further up the saved BP chain */
    unsigned bp2 = ((unsigned *)_BP)[0];
    unsigned bp3 = ((unsigned *)bp2)[0];
    unsigned cs2 = ((unsigned *)bp3)[2], ip2 = ((unsigned *)bp3)[1];
#else
    unsigned cs2 = 0, ip2 = 0;
#endif
    if (trace_fd < 0 || t_now < trace_lo || t_now >= trace_hi) return;
#ifdef RP_FAR_STORAGE
    if (trace_len + 40 > sizeof trace_buf) {
        RP_WRITE(trace_fd, trace_buf, trace_len);
        trace_len = 0;
    }
    line = trace_buf + trace_len;
#endif
    hex(line, events, 8);
    line[8] = ' ';
    line[9] = (char)('0' + s);
    line[10] = ' ';
    hex(line + 11, v, 8);
    line[19] = ' ';
    hex(line + 20, cs, 4);
    line[24] = ':';
    hex(line + 25, ip, 4);
    line[29] = ' ';
    hex(line + 30, cs2, 4);
    line[34] = ':';
    hex(line + 35, ip2, 4);
    line[39] = '\n';
#ifndef RP_FAR_STORAGE
    if (trace_len + 40 > sizeof trace_buf) {
        OWN_STACK(RP_WRITE(trace_fd, trace_buf, trace_len));
        trace_len = 0;
    }
    memcpy(trace_buf + trace_len, line, 40);
#endif
    trace_len += 40;
}

#ifdef __TURBOC__
/* the caller of the hook that calls this: its frame's saved BP, then its return address */
#define CALLER_CS (((unsigned *)_BP)[2])
#define CALLER_IP (((unsigned *)_BP)[1])
#else
#define CALLER_CS 0
#define CALLER_IP ((unsigned)(uintptr_t)__builtin_return_address(0))
#endif

/* ---- the hooks ---------------------------------------------------------------------- */

/* ---- the timers REPLAY.C runs (SLAVE_TIMER) ------------------------------------------ */

/* A game callback the sound driver ran from the timer interrupt runs here instead, at a read
   of the game clock, as many times as the driver's DDA would have fired it by then: the PIT
   ticks once a clock tick (RP_TICK_US; UW2: 3906 us, the 256 Hz clock being the fastest timer),
   and the timer fires whenever the ticks' microseconds pass a multiple of its period. In DOS that phase is set by when the
   timers were last reprogrammed, which no run controls; here it is a function of the clock
   alone, the same in every run. */
#ifndef RP_FAR_STORAGE
static RpTimerFn slave_fn[NSLAVES];
static uint32 slave_period[NSLAVES];
static uint32 slave_last[NSLAVES];
static char slave_started[NSLAVES];
static char slave_busy;
#endif

static void far rp_null_timer(void)
{
}

RpTimerFn far rp_slave_timer(RpTimerFn f, unsigned hz)
{
    int i;
    for (i = 0; i < NSLAVES; i++)
        if (!slave_fn[i] || slave_fn[i] == f) {
            slave_fn[i] = f;
            slave_period[i] = 1000000UL / hz;
            slave_started[i] = 0;
            return rp_null_timer;
        }
    return f;
}

static void slave_ticks(uint32 t)
{
    int i;
    uint32 n;
    if (slave_busy) return;
    slave_busy = 1;
    for (i = 0; i < NSLAVES; i++) {
        if (!slave_fn[i]) continue;
        /* the DDA's firings by clock t, t * RP_TICK_US / period without overflowing 32 bits */
        n = (t / slave_period[i]) * RP_TICK_US + ((t % slave_period[i]) * RP_TICK_US) / slave_period[i];
        if (!slave_started[i] || n < slave_last[i]) {
            slave_started[i] = 1;
            slave_last[i] = n;
            continue;
        }
        while (slave_last[i] < n) {
            slave_last[i]++;
            slave_fn[i]();
        }
    }
    slave_busy = 0;
}

uint32 far rp_time(void)
{
    uint32 t;
#if !defined(__TURBOC__) && defined(RP_PORT_IDLE)
    /* the port, playing (not replaying): a game that reads the same clock value again and again
       is waiting for it to move on, so after IDLE_READS such reads the port rests a moment
       (RP_PORT_IDLE) instead of spinning a core. The clock moves on at its own rate meanwhile,
       so play is unchanged; a recording holds that many fewer reads, which makes its replay
       quicker. A replay reads its recorded values and never rests. */
    static uint32 idle_t;
    static int idle_n;
#define IDLE_READS 64
#endif
#if !defined(__TURBOC__) && defined(RP_PORT_PAUSE)
    /* the port, playing: while the settings screen is open the game waits here, so that its clock
       (and with it a recording) holds no time that passed behind the screen. A replay never waits. */
    if (rp_mode != RP_REPLAY) RP_PORT_PAUSE();
#endif
#if !defined(__TURBOC__) && defined(RP_PORT_IDLE)
    if (rp_mode != RP_REPLAY && idle_n >= IDLE_READS) {
        RP_PORT_IDLE();
        idle_n = 0;
    }
#endif
    if (!begin())
        t = RP_CLOCK;
    else {
        if (rp_mode == RP_RECORD) {
            t_now = RP_CLOCK;
            record(S_TIME, t_now, 0);
        } else
            t_now = replayed(S_TIME)->v1;
        calls[S_TIME]++;
        if (trace_fd >= 0) trace(S_TIME, t_now, CALLER_CS, CALLER_IP);
        if ((t_now ^ last_ck_time) & ck_mask) {
            last_ck_time = t_now;
            rp_dump(CK_PERIODIC, 0, t_now >= full_lo && t_now < full_hi);
        }
        t = t_now;
    }
#if !defined(__TURBOC__) && defined(RP_PORT_CLOCK_READ)
    RP_PORT_CLOCK_READ(t);
#endif
#if !defined(__TURBOC__) && defined(RP_PORT_IDLE)
    if (t == idle_t)
        idle_n++;
    else {
        idle_t = t;
        idle_n = 0;
    }
#endif
    slave_ticks(t);
    return t;
}

int far rp_key(RP_KEY_PARAMS)
{
    struct Stream RP_FAR *p = &st[S_KEY];
    int r, i, n;
    if (!begin()) return RP_KEY_CALL();
    if (rp_mode == RP_RECORD) {
        r = RP_KEY_CALL();
        if (RP_STOP_KEY(r) && !BLACKBOX) rp_finish(CK_END);
        for (n = 0, i = 0; i < KSTATE_LEN; i++)
            if (RP_KEYSTATE[i] != kstate[i]) n++;
        if (n || !kstate_known) {
            run_out(S_KEY);
            p->kn = !kstate_known || n > 64 ? 0xFF : (unsigned char)n;
            for (n = 0, i = 0; i < KSTATE_LEN; i++)
                if (p->kn == 0xFF) p->kd[n++] = RP_KEYSTATE[i];
                else if (RP_KEYSTATE[i] != kstate[i]) {
                    p->kd[n++] = (unsigned char)i;
                    p->kd[n++] = RP_KEYSTATE[i];
                }
            for (i = 0; i < KSTATE_LEN; i++) kstate[i] = RP_KEYSTATE[i];
            kstate_known = 1;
            p->v1 = (uint16)r;
            p->v2 = 0;
            p->count = 1;
        } else
            record(S_KEY, (uint16)r, 0);
    } else
        r = (int16)replayed(S_KEY)->v1;
    calls[S_KEY]++;
    if (trace_fd >= 0) trace(S_KEY, (uint16)r, CALLER_CS, CALLER_IP);
    if (r) rp_dump(CK_INPUT, r, 1);
    return r;
}

void far rp_mouse(void)
{
    struct Stream RP_FAR *p;
    if (!begin()) {
        RP_MOUSE_READ();
        return;
    }
    calls[S_MOUSE]++;
    if (rp_mode == RP_RECORD) {
        RP_MOUSE_READ();
        record(S_MOUSE, (uint16)RP_MOUSE_DX, RP_MOUSE_DY);
    } else {
        p = replayed(S_MOUSE);
        RP_MOUSE_DX = (int16)p->v1;
        RP_MOUSE_DY = p->v2;
    }
    if (trace_fd >= 0) trace(S_MOUSE, (uint32)(uint16)RP_MOUSE_DX << 16 | (uint16)RP_MOUSE_DY, CALLER_CS, CALLER_IP);
}

int far rp_mbuttons(void)
{
    int b;
    if (!begin()) return RP_BUTTONS_READ();
    calls[S_BUTTONS]++;
    if (rp_mode == RP_RECORD) {
        b = RP_BUTTONS_READ();
        record(S_BUTTONS, (uint16)b, 0);
    } else
        b = (int16)replayed(S_BUTTONS)->v1;
    if (trace_fd >= 0) trace(S_BUTTONS, (uint16)b, CALLER_CS, CALLER_IP);
    if (b != last_buttons) {
        last_buttons = b;
        rp_dump(CK_INPUT, 0x8000 | b, 1);
    }
    return b;
}

#if !defined(__TURBOC__) && defined(RP_PORT_SOUND)
void port_sound_read(unsigned own, unsigned recorded, uint32 clock);   /* runtime/port/sound/ail.c */
void port_sound_moment(uint32 clock, unsigned moment);
#endif

#ifdef __TURBOC__
/* The moment of a read of the sound hardware, in PIT input clocks (1193182 Hz) since the
   start of the clock tick t_now, the one the game last read: with a sound card a digital
   buffer ends at any moment of a tick, and a game that polls its status sees it change
   between two reads of one clock value. UW2's AIL runs the PIT in mode 3 at 3906 us for the
   256 Hz clock, divisor 3906 * 10000 / 8380 = 4661 (set_PIT_period, RP_PIT_DIVISOR); each
   interrupt is one tick of the clock. The read-back command latches channel 0's status (bit
   7, the output: high for the first half of the period) and its count (which mode 3 counts
   down twice a period, by 2); an interrupt the PIC holds but has not yet delivered is a tick
   the clock does not yet show. */
#define PIT_DIVISOR RP_PIT_DIVISOR
static uint16 pit_moment(void)
{
    unsigned status, n, e, irr;
    uint32 now, d;
    disable();
    outportb(0x43, 0xC2);
    status = inportb(0x40);
    n = inportb(0x40);
    n |= inportb(0x40) << 8;
    outportb(0x20, 0x0A);
    irr = inportb(0x20);
    now = RP_CLOCK;
    enable();
    e = n < PIT_DIVISOR ? (PIT_DIVISOR - n) / 2 : 0;
    if (!(status & 0x80)) e += PIT_DIVISOR / 2;
    d = (now - t_now + (irr & 1)) * PIT_DIVISOR + e;
    return d > 0xFFFEu ? 0xFFFE : (uint16)d;
}
#endif

/* SND_READ's first half, before the read: recording, the moment of the read (in DOS; the
   port records none); replaying, the read's recorded value is taken here, and the port's
   drivers are told the moment DOS read it, so that its own driver is asked at that moment */
void far rp_sound_at(int drv)
{
    if (drv < 0) return;
    rp_start();
    if (finishing) return;
    if (rp_mode == RP_RECORD) {
#ifdef __TURBOC__
        snd_moment = pit_moment();
#endif
    } else if (rp_mode == RP_REPLAY) {
        struct Stream RP_FAR *p = replayed(S_SOUND);
        snd_value = (uint16)p->v1;
        snd_have = 1;
#if !defined(__TURBOC__) && defined(RP_PORT_SOUND)
        port_sound_moment(t_now, p->sub);
#endif
        p->sub = 0xFFFF;            /* the moment is the run's first call's */
    }
}

unsigned far rp_sound(int drv, unsigned v)
{
    if (drv < 0) return v;          /* no driver: AIL answers 0, the same in every run */
    if (!begin()) return v;
    calls[S_SOUND]++;
    if (rp_mode == RP_RECORD)
        record(S_SOUND, (uint16)v, 0);
    else {
#if !defined(__TURBOC__) && defined(RP_PORT_SOUND)
        unsigned own = v;
#endif
        if (!snd_have) snd_value = (uint16)replayed(S_SOUND)->v1;
        snd_have = 0;
#ifdef __TURBOC__
        snd_reads++;
        if ((uint16)v != snd_value) {
            if (snd_diffs++ == 0 || t_now != snd_diff_clock) snd_diff_ticks++;
            snd_diff_clock = t_now;
        }
#endif
#if !defined(__TURBOC__) && defined(RP_PORT_SOUND)
        port_sound_read(own, snd_value, t_now);
#endif
        v = snd_value;
    }
    if (trace_fd >= 0) trace(S_SOUND, (uint16)v, CALLER_CS, CALLER_IP);
    return v;
}

#ifdef RP_DOS_FAR
/* SNDCHECK.OUT's line, built in bounce: rpfar.asm's strings, and the numbers in decimal */
static char far *rp_cat(char far *d, const char far *s)
{
    while (*s) *d++ = *s++;
    return d;
}

static char far *rp_dec(char far *d, uint32 v)
{
    char far *b = d, far *e;
    char c;
    do {
        *d++ = (char)('0' + (unsigned)(v % 10));
        v /= 10;
    } while (v);
    for (e = d - 1; b < e; b++, e--) {
        c = *b;
        *b = *e;
        *e = c;
    }
    return d;
}
#endif

static void snd_check_out(void)
{
#ifdef RP_DOS_FAR
    char far *p;
    int fd;
    if (!snd_reads) return;
    p = rp_cat((char far *)bounce, RP_S(rp_s_snd_reads, "sound reads: "));
    p = rp_dec(p, snd_reads);
    p = rp_cat(p, RP_S(rp_s_snd_comma, ", "));
    p = rp_dec(p, snd_diffs);
    p = rp_cat(p, RP_S(rp_s_snd_where, " where DOS's driver differed from the recording (over "));
    p = rp_dec(p, snd_diff_ticks);
    p = rp_cat(p, RP_S(rp_s_snd_ticks, " clock ticks)\r\n"));
    fd = RP_OPEN_OUT(RP_S(rp_s_sndcheck_out, "SNDCHECK.OUT"), O_WRONLY | O_CREAT | O_TRUNC | O_BINARY);
    if (fd >= 0) {
        RP_WRITE(fd, bounce, (unsigned)(p - (char far *)bounce));
        RP_CLOSE(fd);
    }
#else
#ifdef __TURBOC__
    char line[128], *p = line;
    int fd;
    if (!snd_reads) return;
    strcpy(p, "sound reads: ");
    ultoa(snd_reads, p + strlen(p), 10);
    strcat(p, ", ");
    ultoa(snd_diffs, p + strlen(p), 10);
    strcat(p, " where DOS's driver differed from the recording (over ");
    ultoa(snd_diff_ticks, p + strlen(p), 10);
    strcat(p, " clock ticks)\r\n");
    fd = RP_OPEN_OUT("SNDCHECK.OUT", O_WRONLY | O_CREAT | O_TRUNC | O_BINARY);
    if (fd >= 0) {
        RP_WRITE(fd, line, strlen(line));
        RP_CLOSE(fd);
    }
#endif
#endif
}

void far rp_joy(void)
{
    struct Stream RP_FAR *p;
    if (!begin()) {
        RP_JOY_READ();
        return;
    }
    calls[S_JOY]++;
    if (rp_mode == RP_RECORD) {
        RP_JOY_READ();
        record(S_JOY, (uint16)RP_JOY_X, RP_JOY_Y);
    } else {
        p = replayed(S_JOY);
        RP_JOY_X = (int16)p->v1;
        RP_JOY_Y = p->v2;
    }
}

void far rp_joyb(void)
{
    struct Stream RP_FAR *p;
    if (!begin()) {
        RP_JOYB_READ();
        return;
    }
    calls[S_JOYB]++;
    if (rp_mode == RP_RECORD) {
        RP_JOYB_READ();
        record(S_JOYB, (uint16)RP_JOYB_0, RP_JOYB_1);
    } else {
        p = replayed(S_JOYB);
        RP_JOYB_0 = (int16)p->v1;
        RP_JOYB_1 = p->v2;
    }
}

/* a MISC entry: recording, written; replaying, the tag read and checked */
static uint32 misc(int tag, uint32 v, int dword)
{
    int got;
    calls[S_MISC]++;
    if (rp_mode == RP_RECORD) {
        misc_out(tag, v, dword);
        return v;
    }
    got = get_byte(S_MISC);
    if (got < 0) rp_finish(CK_END);
    if (got != tag) desync(S_MISC, got);
    return dword ? get_dword(S_MISC) : get_word(S_MISC);
}

#ifdef RP_WALL_READ
int32 far rp_walltime(void)
{
    if (!begin()) return (int32)RP_WALL_READ();
    return (int32)misc(M_WALL, rp_mode == RP_RECORD ? (uint32)RP_WALL_READ() : 0, 1);
}
#endif

#ifdef RP_SRAND
void far rp_srand(unsigned seed)
{
    if (begin() && misc(M_SRAND, seed & 0xFFFF, 0) != (seed & 0xFFFF))
        desync(S_MISC, M_SRAND);
    RP_SRAND(seed);
}
#endif

void far rp_checkpoint(int n)
{
    if (!begin()) return;
    if (misc(M_CKPT, (unsigned)n, 0) != (unsigned)n) desync(S_MISC, M_CKPT);
    rp_dump(CK_NAMED, n, 1);
}

/* The program is about to run another (Ultima VI: GAME's exec of END.EXE, the ending), which no
   build records: a recording or a replay ends here as at the stop key, with a last dump, and the
   program shuts down and exits instead (in DOS the exec would replace the program before its
   last chunks are written). It counts as a hook call, so a replay ends at the same call as its
   recording did. The port's black box goes on, so that its player sees the ending. The game's
   bindings call it (Ultima VI: hookgame.h's HOOK_EXEC). */
void far rp_exec(void)
{
    if (!begin()) return;
    if (BLACKBOX) return;
    rp_finish(CK_END);
}

#ifdef HOOK_RECORDED                    /* the game uses RECORDED (hookgame.h) */
/* A value the game reads from outside the program that no stream holds (RECORDED, portable.h):
   recording, v as the game read it, written; replaying, the recorded value, its id checked. */
uint32 far rp_value(int id, uint32 v)
{
    int got;
    if (!begin()) return v;
    calls[S_MISC]++;
    if (rp_mode == RP_RECORD) {
        if (st[S_MISC].len > CHUNK - 8) chunk_out(S_MISC);
        put_byte(S_MISC, M_VALUE);
        put_byte(S_MISC, id);
        put_dword(S_MISC, v);
    } else {
        got = get_byte(S_MISC);
        if (got < 0) rp_finish(CK_END);
        if (got != M_VALUE || get_byte(S_MISC) != (id & 0xFF)) desync(S_MISC, got);
        v = get_dword(S_MISC);
    }
    if (trace_fd >= 0) trace(S_MISC, v, CALLER_CS, CALLER_IP);
    return v;
}
#endif

#ifndef __TURBOC__
/* The black box's end: the streams' last runs and chunks written, and the header's call count
   left at FFFFFFFFh (NO_STOP), so that a replay goes on to the end of the streams, and after a
   crash into the code that crashed, instead of stopping at a count that has wrapped. Called
   from the fault handler too, on the game thread that faulted, so it only writes, and when the
   window closes (the port's main, through port_blackbox_close), for a --record session as
   well. crashed is for the log. */
void rp_blackbox_close(int crashed)
{
    (void)crashed;
    if (rp_mode != RP_RECORD || finishing) return;
    finishing = 1;
    record_close();
    close(log_fd);
}

/* The player takes over a replay (Ultima VI's port: its settings screen's "Take over"): called
   between two hook calls, it ends the replay there with no last dump, and from then on every
   hook reads the world, as when no session is recorded. The recording and STATE.OUT are closed.
   Nothing is recorded after it. Returns 1 if a replay was taken over. */
int rp_take_over(void)
{
    if (rp_mode != RP_REPLAY || finishing) return 0;
    rp_mode = RP_OFF;
    close(log_fd);
    log_fd = -1;
    if (dump_fd >= 0) close(dump_fd);
    dump_fd = -1;
    return 1;
}
#endif
