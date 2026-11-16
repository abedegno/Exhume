; rpfar.asm: replay.c's storage outside DGROUP, for a replay DOS build compiled with
; -DRP_FAR_STORAGE (replay.c's first comment). Assembled with MASM 3.00 or later, or TASM, and
; linked with replay.c's object; nothing else uses it.
;
; One segment, RP_FAR: the strings replay.c would otherwise keep in _DATA, then RP_FAR_SIZE
; zeros for its variables (struct RpVars, which rp_init fills with their first values at the
; first hook call). replay.c reaches every label through a far pointer made from the label's
; address, which Turbo C takes as that of a far function: a segment and an offset fixup in the
; code, no data. The names are C's (cdecl, a leading underscore); MASM 3.00 makes them upper
; case, which TLINK matches without /c.
;
; The class is 'CODE', so that TLINK places the segment among the code, before DGROUP, however
; late in the link the object comes: a segment after DGROUP would lie inside the 64 KB that C0
; gives DGROUP in the medium model (the near heap and the stack, which runs down from DGROUP's
; top), and a new class seen after DATA would be placed between _DATA and _BSS and move the
; game's BSS. Nothing in it is executed.
;
; RP_FAR_SIZE must be at least sizeof(struct RpVars) and the same as replay.c's RP_FAR_SIZE
; (replay.c fails to compile when the structure outgrows its own value, and rp_init leaves the
; harness off when this segment is smaller than the structure). MASM 3.00 has no /D, so a
; project that changes the buffers' sizes past it raises the value in both files.

RP_FAR_SIZE     EQU     1800h

RP_FAR  SEGMENT PARA PUBLIC 'CODE'

        PUBLIC  _rp_far_vars, _rp_far_end
        PUBLIC  _rp_s_replay_in, _rp_s_record_out, _rp_s_state_out, _rp_s_trace_out
        PUBLIC  _rp_s_sndcheck_out
        PUBLIC  _rp_s_uwrpck, _rp_s_uwrpfb, _rp_s_uwrpfull, _rp_s_uwrphook, _rp_s_uwrptrace
        PUBLIC  _rp_s_crtc_regs
        PUBLIC  _rp_s_snd_reads, _rp_s_snd_comma, _rp_s_snd_where, _rp_s_snd_ticks

; the files
_rp_s_replay_in         LABEL FAR
        DB      'REPLAY.IN', 0
_rp_s_record_out        LABEL FAR
        DB      'RECORD.OUT', 0
_rp_s_state_out         LABEL FAR
        DB      'STATE.OUT', 0
_rp_s_trace_out         LABEL FAR
        DB      'TRACE.OUT', 0
_rp_s_sndcheck_out      LABEL FAR
        DB      'SNDCHECK.OUT', 0
; the environment switches
_rp_s_uwrpck            LABEL FAR
        DB      'UWRPCK', 0
_rp_s_uwrpfb            LABEL FAR
        DB      'UWRPFB', 0
_rp_s_uwrpfull          LABEL FAR
        DB      'UWRPFULL', 0
_rp_s_uwrphook          LABEL FAR
        DB      'UWRPHOOK', 0
_rp_s_uwrptrace         LABEL FAR
        DB      'UWRPTRACE', 0
; dump_screen's CRT controller registers
_rp_s_crtc_regs         LABEL FAR
        DB      07h, 09h, 0Ch, 0Dh, 13h, 18h
; SNDCHECK.OUT's line
_rp_s_snd_reads         LABEL FAR
        DB      'sound reads: ', 0
_rp_s_snd_comma         LABEL FAR
        DB      ', ', 0
_rp_s_snd_where         LABEL FAR
        DB      ' where DOS', 27h, 's driver differed from the recording (over ', 0
_rp_s_snd_ticks         LABEL FAR
        DB      ' clock ticks)', 13, 10, 0

        EVEN
; struct RpVars
_rp_far_vars            LABEL FAR
        DB      RP_FAR_SIZE DUP (0)
_rp_far_end             LABEL FAR

RP_FAR  ENDS
        END
