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
    state          (rw) : ORIGIN = 0x138bea00, LENGTH = 0x100   /* grown into the free space after the module's BSS */
}

SECTIONS
{
    .cal   : { *(.rodata*) } > printf_helpers
    .main  : { *(.text.translate_out .text.translate_out.*) *(.text.classic_data .text.classic_data.*) *(.text.remote_data .text.remote_data.*) *(.text.data_report .text.data_report.*) } > printf_engine
    .in    : { *(.text.procon_in .text.procon_in.*) *(.text.memory .text.memory.*) } > debug_strings2
    .out   : { *(.text.translate_in .text.translate_in.*) } > printf_table
    .small : { *(.text.find .text.find.*) *(.text.procon_out_entry .text.procon_out_entry.*) *(.text.procon_out .text.procon_out.*) } > format_helpers
    .rest  : { *(.text.read_reply .text.read_reply.*) *(.text.zero .text.zero.*) } > debug_strings
    .more  : { *(.text.dots .text.dots.*) *(.text.tilt .text.tilt.*) *(.text.sticks .text.sticks.*) } > debug_strings3
    .bss (NOLOAD) : { *(.bss*) } > state
    .stray : { *(.text*) *(.data*) } > printf_helpers
    /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.ARM.exidx*) }
}

ASSERT(SIZEOF(.stray) == 0, "a function has no place: add it to a section above")
