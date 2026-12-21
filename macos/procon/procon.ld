/*
 * Where the translator goes inside the OH1 module of the Wii VC fw.img (r590). The module's debug printf and snprintf are
 * turned into "bx lr" (build.py), which leaves their formatting engine, its jump table and the format strings unused. The
 * file keeps its size: nothing moves.
 */
OUTPUT_FORMAT("elf32-bigarm")

MEMORY
{
    printf_helpers (rx) : ORIGIN = 0x138b654c, LENGTH = 0x4c    /* before printf */
    printf_engine  (rx) : ORIGIN = 0x138b659a, LENGTH = 0x4be   /* after the printf stub */
    format_helpers (rx) : ORIGIN = 0x138b6ad0, LENGTH = 0x100   /* helpers only the formatting engine uses */
    printf_table   (rx) : ORIGIN = 0x138b94b8, LENGTH = 0xbc    /* format switch table */
    debug_strings  (rx) : ORIGIN = 0x138b79f4, LENGTH = 0x1cc   /* debug-only messages */
    debug_strings2 (rx) : ORIGIN = 0x138b9360, LENGTH = 0x148   /* debug-only messages */
    /* before debug_strings3 lies a 6 byte table read by an index the code bounds to 0..5: nothing reads into the block */
    debug_strings3 (rx) : ORIGIN = 0x138b7494, LENGTH = 0x134   /* debug-only messages */
    /* more debug-only messages, each run checked to be reached only by the stubbed printf (see README, "free space") */
    dead_a         (rx) : ORIGIN = 0x138b73dc, LENGTH = 0xa8
    dead_b         (rx) : ORIGIN = 0x138b76ac, LENGTH = 0xe8
    dead_c         (rx) : ORIGIN = 0x138b77a8, LENGTH = 0x68
    dead_d         (rx) : ORIGIN = 0x138b7890, LENGTH = 0x7c
    dead_e         (rx) : ORIGIN = 0x138b9320, LENGTH = 0x30
    dead_f         (rx) : ORIGIN = 0x138b8560, LENGTH = 0x78   /* after a table of keys */
    dead_g         (rx) : ORIGIN = 0x138b871c, LENGTH = 0xbc
    dead_h         (rx) : ORIGIN = 0x138b8808, LENGTH = 0xe0
    state          (rw) : ORIGIN = 0x138bea00, LENGTH = 0x100   /* grown into the free space after the module's BSS */
}

SECTIONS
{
    .mp_c  : { *(.rodata.mp_y1) *(.rodata.mp_x) *(.rodata.mp_y0) *(.rodata.mp_reach) } > dead_c
    .mp_e  : { *(.rodata.mp_calibration) *(.rodata.calibration) } > dead_e
    .cal   : { *(.rodata*) *(.text.lean .text.lean.*) } > printf_helpers
    .main  : { *(.text.translate_out .text.translate_out.*) *(.text.classic_data .text.classic_data.*) *(.text.remote_data .text.remote_data.*) *(.text.data_report .text.data_report.*) } > printf_engine
    .in    : { *(.text.procon_in .text.procon_in.*) *(.text.memory .text.memory.*) } > debug_strings2
    .out   : { *(.text.translate_in .text.translate_in.*) } > printf_table
    .small : { *(.text.find .text.find.*) *(.text.procon_out_entry .text.procon_out_entry.*) *(.text.procon_out .text.procon_out.*) } > format_helpers
    .rest  : { *(.text.read_reply .text.read_reply.*) *(.text.zero .text.zero.*) } > debug_strings
    .more  : { *(.text.dots .text.dots.*) *(.text.tilt .text.tilt.*) *(.text.sticks .text.sticks.*) *(.text.mp_dots) *(.text.mp_status .text.mp_status.*) } > debug_strings3
    .mp_a  : { *(.text.mp_frame .text.mp_frame.*) } > dead_a
    .mp_b  : { *(.text.mp_step .text.mp_step.*) *(.text.mp_lean) } > dead_b
    .mp_f  : { *(.text.mp_memory .text.mp_memory.*) } > printf_table
    .mp_g  : { *(.text.mp_translate_in) } > dead_h
    .mp_h  : { *(.text.mp_mem) *(.text.mp_leap) } > dead_g
    .mp_j  : { *(.text.mp_tilt) } > dead_f
    .mp_i  : { *(.text.mp_write .text.mp_write.*) } > dead_d
    .bss (NOLOAD) : { *(.bss*) } > state
    .stray : { *(.text*) *(.data*) } > printf_helpers
    /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.ARM.exidx*) }
}

ASSERT(SIZEOF(.stray) == 0, "a function has no place: add it to a section above")
