/* mods.c: replaces nothing in the DOS build. The settings a mod for the original game makes in
   its executable, given to the port instead (mods.h). A mod for DOS changes bytes of the
   executable, but a port runs its own compiled code and refuses any executable but the one it
   was made from, so it takes them like this:

     start-level   The level a new game starts on. --start-level N for this run, or
                   start-level=N in the settings file; 1 to PORT_NUM_LEVELS, "off" for the
                   game's own. A level LEV.ARK has no map for stops the start with a message.
     start-square  The square a new game starts on. --start-square X,Y for this run, or
                   start-square=X,Y in the settings file; 1 to 62 each, "off" for the game's own.
     --features    Prints what this build supports, one line each, and exits: for a mod manager,
                   which tells from it which mods this build can play.

   Both settings change play. A session played with either says so in its log ("mods: ... (not
   as DOS)"), and its recording is format 7 and holds them (runtime/replay/replay.c), so DOS
   refuses it. A replay takes them from its recording alone, never from the settings file or the
   command line, so a recording replays as it was played. */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "port.h"
#include "plat.h"
#include "sys/enhance.h"
#include "sys/mods.h"

#ifndef PORT_NUM_LEVELS
#define PORT_NUM_LEVELS 0               /* a game with no start settings */
#endif
#ifndef PORT_LEVARK_OFFSETS
#define PORT_LEVARK_OFFSETS 0
#endif

static int start_x = -1, start_y = -1;  /* -1: the game's own square */
static int start_level = -1;            /* -1: the game's own level */
static const char *cl_start, *cl_level; /* the command line's, for this run */
static char mods_error[1500];           /* the last refusal, for main's message box */

/* A refusal: on stderr, and kept for port_mods_error. */
static int fail(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(mods_error, sizeof mods_error, fmt, ap);
    va_end(ap);
    fprintf(stderr, PORT_NAME ": mods: %s\n", mods_error);
    return -1;
}

const char *port_mods_error(void) { return mods_error[0] ? mods_error : NULL; }

void port_mods_cl_start(const char *v) { cl_start = v; }
void port_mods_cl_level(const char *v) { cl_level = v; }

int port_mods_active(void) { return start_x >= 0 || start_level >= 0; }

int port_start_level(int dflt) { return start_level < 0 ? dflt : start_level; }

int port_start_square(int axis, int dflt)
{
    int v = axis ? start_y : start_x;
    return v < 0 ? dflt : v;
}

void port_start_placed(int level, int x, int y, int nx, int ny, int found)
{
    if (!found) {
        fprintf(stderr, PORT_NAME ": mods: level %d has no room for the player at or near square (%d, %d)\n", level, x, y);
        return;
    }
    if (nx != x || ny != y)
        fprintf(stderr, PORT_NAME ": mods: square (%d, %d) has no room for the player, who is put near it\n", x, y);
    fprintf(stderr, PORT_NAME ": mods: a new game starts on level %d, square (%d, %d)\n", level, nx, ny);
}

static int is_off(const char *v) { return !*v || !strcmp(v, "off"); }

static int parse_level(const char *v, const char *where)
{
    int n;
    char extra;
    while (*v == ' ') v++;
    if (is_off(v)) { start_level = -1; return 0; }
    if (!PORT_NUM_LEVELS) return fail("%s: this game takes no start level", where);
    if (sscanf(v, "%d %c", &n, &extra) != 1 || n < 1 || n > PORT_NUM_LEVELS)
        return fail("%s: the start level must be 1 to %d, or off, not \"%s\"", where, PORT_NUM_LEVELS, v);
    start_level = n;
    return 0;
}

static int parse_start(const char *v, const char *where)
{
    int x, y;
    char extra;
    while (*v == ' ') v++;
    if (is_off(v)) { start_x = start_y = -1; return 0; }
    if (!PORT_NUM_LEVELS) return fail("%s: this game takes no start square", where);
    if (sscanf(v, "%d , %d %c", &x, &y, &extra) != 2 || x < 1 || x > 62 || y < 1 || y > 62)
        return fail("%s: the start square must be X,Y with each 1 to 62, or off, not \"%s\"", where, v);
    start_x = x;
    start_y = y;
    return 0;
}

/* The start level has a map in the game's DATA\LEV.ARK (or the one in the home folder that a
   mod puts there), which a new game copies to SAVE0: its level block's offset is not 0. */
static int check_level(void)
{
    char path[1200];
    unsigned char b[4];
    unsigned long off = 0;
    unsigned n = 0;
    FILE *f;
    if (start_level < 0) return 0;
    if (plat_resolve("DATA\\LEV.ARK", PLAT_READ, path, sizeof path) || !(f = fopen(path, "rb")))
        return fail("cannot read the game's DATA\\LEV.ARK to check the start level");
    if (fread(b, 1, 2, f) == 2) n = b[0] | (unsigned)b[1] << 8;
    if ((unsigned)start_level <= n && fseek(f, PORT_LEVARK_OFFSETS + 4L * (start_level - 1), SEEK_SET) == 0
        && fread(b, 1, 4, f) == 4)
        off = b[0] | (unsigned long)b[1] << 8 | (unsigned long)b[2] << 16 | (unsigned long)b[3] << 24;
    fclose(f);
    if (off == 0) return fail("level %d has no map in %s, so a new game cannot start there", start_level, path);
    return 0;
}

/* The recording's chunk: "start-level N" and "start-square X,Y", a line for each that is set. */
size_t port_mods_text(char *out, size_t n)
{
    size_t k = 0;
    out[0] = 0;
    if (start_level >= 0) k += (size_t)snprintf(out + k, n - k, "start-level %d\n", start_level);
    if (start_x >= 0) k += (size_t)snprintf(out + k, n - k, "start-square %d,%d\n", start_x, start_y);
    return k;
}

static int parse_text(char *t, const char *path)
{
    char *line;
    for (line = strtok(t, "\n"); line; line = strtok(NULL, "\n")) {
        if (!strncmp(line, "start-level ", 12)) {
            if (parse_level(line + 12, path)) return -1;
        } else if (!strncmp(line, "start-square ", 13)) {
            if (parse_start(line + 13, path)) return -1;
        } else
            return fail("%s has a start setting this build does not know (%s)", path, line);
    }
    return 0;
}

/* Format 7: the 12-byte header (the version at 4), then a chunk of stream 9 (the enhancements)
   and one of stream 11, the settings. A chunk is its stream (byte), a length (word) and the
   bytes. */
static int from_recording(const char *path)
{
    unsigned char h[12], c[3];
    char t[256];
    unsigned n;
    int ok;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;                   /* the replay itself says it cannot open it */
    if (fread(h, 1, 12, f) != 12 || h[4] != 7) {
        fclose(f);
        return 0;
    }
    ok = fread(c, 1, 3, f) == 3 && c[0] == 9 && fseek(f, c[1] | (long)c[2] << 8, SEEK_CUR) == 0
         && fread(c, 1, 3, f) == 3 && c[0] == 11 && (n = c[1] | (unsigned)c[2] << 8) < sizeof t
         && fread(t, 1, n, f) == n;
    fclose(f);
    if (ok) {
        t[n] = 0;
        if (parse_text(t, path)) return -1;
    }
    if (!ok || !port_mods_active()) return fail("%s is a format 7 recording without its start settings", path);
    return 0;
}

int port_mods_init(const char *home, const char *replay)
{
    char v[1024];
    if (replay) {
        if (cl_start || cl_level)
            return fail("a replay takes its recording's start; give no --start-level or --start-square");
        if (from_recording(replay)) return -1;
    } else {
        if (cl_level) { if (parse_level(cl_level, "--start-level")) return -1; }
        else if (port_config_get(home, "start-level", v, sizeof v) == 0 && parse_level(v, "start-level in the settings file")) return -1;
        if (cl_start) { if (parse_start(cl_start, "--start-square")) return -1; }
        else if (port_config_get(home, "start-square", v, sizeof v) == 0 && parse_start(v, "start-square in the settings file")) return -1;
    }
    if (check_level()) return -1;
    if (port_mods_active()) {
        char lv[32] = "", sq[48] = "";
        if (start_level >= 0) snprintf(lv, sizeof lv, "start level %d", start_level);
        if (start_x >= 0) snprintf(sq, sizeof sq, "%sstart square (%d, %d)", lv[0] ? "; " : "", start_x, start_y);
        fprintf(stderr, PORT_NAME ": mods: %s%s (not as DOS)\n", lv, sq);
    }
    return 0;
}

void port_mods_features(FILE *f)
{
    char b[600];
    fprintf(f, "features 1 " PORT_NAME "\n");
    if (PORT_NUM_LEVELS) fprintf(f, "start-square\nstart-level 1-%d\n", PORT_NUM_LEVELS);
    fprintf(f, "data-overlay\n");       /* files in the home's DATA etc. are read before the game's (platform/files.c) */
    /* this game's enhancements and fixes, all of which --enhance takes (the kind masks leave
       out the other game's) */
    fprintf(f, "enhance %s\n", enhance_names(enhance_kind_mask(ENH_PRESENTATION) | enhance_kind_mask(ENH_TIMING)
                                             | enhance_kind_mask(ENH_GAMEPLAY) | enhance_kind_mask(ENH_FIX), b, sizeof b));
}
