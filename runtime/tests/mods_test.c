/* A host test of a mod's start (runtime/port/sys/mods.c), not part of any build:
   cc -I runtime/tests -I runtime/port -I runtime/port/platform -I runtime/port/sys \
      runtime/tests/mods_test.c runtime/port/sys/mods.c runtime/port/sys/enhance.c \
      runtime/tests/config_stub.c -o /tmp/mods && /tmp/mods
   Each case runs in a process of its own, since mods.c holds one session's settings. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#include "enhance.h"
#include "mods.h"

int port_config_set(const char *home, const char *key, const char *v);
#define REC "/tmp/mods_test.rec"
#define ARK "/tmp/mods_test.ark"
static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

/* platform/files.c's part: the game's DATA\LEV.ARK */
int plat_resolve(const char *dos, int mode, char *out, size_t n)
{
    (void)mode;
    if (strcmp(dos, "DATA\\LEV.ARK")) return -1;
    snprintf(out, n, "%s", ARK);
    return 0;
}

/* a recording's start: the header of VERSION, the enhancements' chunk (NAMES) and, unless NULL,
   the start's (TEXT), then a TIME chunk */
static void recording(int version, const char *names, const char *text)
{
    FILE *f = fopen(REC, "wb");
    unsigned char h[12] = { 'T', 'S', 'T', 'R', (unsigned char)version }, c[3] = { 9, (unsigned char)strlen(names), 0 };
    fwrite(h, 1, 12, f);
    if (version > 4) {
        fwrite(c, 1, 3, f);
        fwrite(names, 1, strlen(names), f);
    }
    if (text) {
        c[0] = 11;
        c[1] = (unsigned char)strlen(text);
        fwrite(c, 1, 3, f);
        fwrite(text, 1, strlen(text), f);
    }
    fwrite("\x01\x02\0\xAA\xBB", 1, 5, f);
    fclose(f);
}

static int is(int level, int x, int y)
{
    return port_start_level(1) == level && port_start_square(0, 32) == x && port_start_square(1, 2) == y;
}

static void nothing_set(void)
{
    CHECK(port_mods_init("home", NULL) == 0 && !port_mods_active() && is(1, 32, 2) && !port_mods_error());
}
static void the_settings_file(void)
{
    char t[128];
    port_config_set("home", "start-level", "2");
    port_config_set("home", "start-square", "33,5");
    CHECK(port_mods_init("home", NULL) == 0 && port_mods_active() && is(2, 33, 5));
    CHECK(port_mods_text(t, sizeof t) == strlen(t) && !strcmp(t, "start-level 2\nstart-square 33,5\n"));
}
static void the_options_win(void)
{
    char t[128];
    port_config_set("home", "start-level", "2");
    port_config_set("home", "start-square", "33,5");
    port_mods_cl_level("3");
    port_mods_cl_start("off");
    CHECK(port_mods_init("home", NULL) == 0 && is(3, 32, 2));
    CHECK(port_mods_text(t, sizeof t) && !strcmp(t, "start-level 3\n"));
}
static void refused(const char *level, const char *square, const char *why)
{
    port_mods_cl_level(level);
    port_mods_cl_start(square);
    CHECK(port_mods_init("home", NULL) == -1 && port_mods_error() && strstr(port_mods_error(), why));
}
static void level_0(void) { refused("0", NULL, "1 to 9"); }
static void level_10(void) { refused("10", NULL, "1 to 9"); }
static void level_x(void) { refused("2x", NULL, "1 to 9"); }
static void level_no_map(void) { refused("4", NULL, "no map"); }
static void square_edge(void) { refused(NULL, "63,5", "1 to 62"); }
static void square_half(void) { refused(NULL, "5", "1 to 62"); }
static void a_replay(void)
{
    uint32_t m;
    int carries;
    recording(7, "", "start-level 2\nstart-square 33,5\n");
    port_config_set("home", "start-level", "3");        /* the settings file's is not the recording's */
    CHECK(port_mods_init("home", REC) == 0 && is(2, 33, 5));
    CHECK(enhance_from_recording(REC, &m, &carries) == 0 && carries == 1 && m == 0);
}
static void a_replay_level_alone(void)
{
    recording(7, "", "start-level 2\n");
    CHECK(port_mods_init("home", REC) == 0 && is(2, 32, 2));
}
static void a_replay_without(void)
{
    int v;
    port_config_set("home", "start-level", "3");
    for (v = 4; v <= 6; v++) {
        recording(v, "", NULL);
        CHECK(port_mods_init("home", REC) == 0 && !port_mods_active() && is(1, 32, 2));
    }
}
static void a_replay_and_an_option(void)
{
    recording(7, "", "start-level 2\n");
    port_mods_cl_level("3");
    CHECK(port_mods_init("home", REC) == -1);
}
static void a_replay_no_chunk(void) { recording(7, "", NULL); CHECK(port_mods_init("home", REC) == -1); }
static void a_replay_empty(void) { recording(7, "", ""); CHECK(port_mods_init("home", REC) == -1); }
static void a_replay_unknown(void)
{
    recording(7, "", "start-level 2\nstart-facing 3\n");
    CHECK(port_mods_init("home", REC) == -1 && strstr(port_mods_error(), "start-facing 3"));
}

int main(void)
{
    static void (*const cases[])(void) = {
        nothing_set, the_settings_file, the_options_win, level_0, level_10, level_x, level_no_map,
        square_edge, square_half, a_replay, a_replay_level_alone, a_replay_without,
        a_replay_and_an_option, a_replay_no_chunk, a_replay_empty, a_replay_unknown,
    };
    int i, st, n = sizeof cases / sizeof cases[0], bad = 0;
    unsigned char ark[2 + 9 * 4] = { 9, 0 };
    FILE *f = fopen(ARK, "wb");
    for (i = 0; i < 9; i++) ark[2 + 4 * i] = i == 3 ? 0 : 100;  /* level 4 has no map */
    fwrite(ark, 1, sizeof ark, f);
    fclose(f);
    for (i = 0; i < n; i++) {
        pid_t p;
        fflush(stdout);
        if (!(p = fork())) {
            freopen("/dev/null", "w", stderr);
            cases[i]();
            fflush(stdout);
            _exit(fails != 0);
        }
        waitpid(p, &st, 0);
        if (st) bad++;
    }
    remove(REC);
    remove(ARK);
    printf("mods_test: %d of %d cases pass\n", n - bad, n);
    return bad != 0;
}
