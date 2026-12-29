/* mods.h: the start level and square a mod for the original game sets in its executable, given
   to the port instead (mods.c; runtime/README.md, "A mod's start"). Off unless set. The game's
   portgame.h says what may be set:
     PORT_NUM_LEVELS      the start levels a mod may give, 1 to this; without it the game has no
                          start settings and refuses them
     PORT_LEVARK_OFFSETS  where the block offsets start in its DATA\LEV.ARK */
#ifndef MODS_H
#define MODS_H
#include <stddef.h>
#include <stdio.h>

/* main, for --start-level N and --start-square X,Y: this run's, over the settings file's. */
void port_mods_cl_level(const char *v);
void port_mods_cl_start(const char *v);
/* main, once the game's folder and executable are known to be good: this run's settings, a
   replay's from its recording REPLAY (NULL for none), else the options', else the settings
   file's. 0, or -1 after a message, which port_mods_error gives again for a dialog. */
int port_mods_init(const char *home, const char *replay);
const char *port_mods_error(void);

/* Whether a start level or square is set. */
int port_mods_active(void);
/* The game's new game: the start level, or DFLT for the game's own; the start square's x
   (axis 0) or y (axis 1), or DFLT. */
int port_start_level(int dflt);
int port_start_square(int axis, int dflt);
/* The game's new game, with a setting on: where it put the player, for the log. (x, y) is the
   square asked for, (nx, ny) the one the player got; found 0: there was no room near it. */
void port_start_placed(int level, int x, int y, int nx, int ny, int found);

/* replay.c: the settings as the recording's chunk holds them, into out; their length. */
size_t port_mods_text(char *out, size_t n);
/* --features: what this build plays, a line each, for a mod manager. */
void port_mods_features(FILE *f);
#endif
