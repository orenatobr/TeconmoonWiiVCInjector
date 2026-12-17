@ Entry points of the original OH1 module (Thumb). Used by procon.c.
    .syntax unified
    .thumb
    .macro fw name, address
    .global \name
    .thumb_set \name, \address
    .endm

    fw fw_report_activity, 0x138b35c4
    fw fw_output_activity, 0x138b3150
    fw fw_set_key, 0x138b3bf0
    fw fw_encrypt, 0x138b3b84
    fw fw_decrypt, 0x138b3b18
    fw fw_sync_after_write, 0x138b7354

@ Where the game's bulk transfers go: r4 holds the transfer of the request, which procon_out needs for the endpoint.
    .section .text.procon_out_entry, "ax", %progbits
    .global procon_out_entry
    .thumb_func
procon_out_entry:
    adds r3, r4, #0
    b procon_out
