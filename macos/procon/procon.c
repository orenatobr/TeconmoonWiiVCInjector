/*
 * Wii U Pro Controller as a Classic Controller, for Wii games in vWii.
 *
 * Runs inside the OH1 module of the Wii VC IOS (code/fw.img), between the Bluetooth chip and the game. A real Pro Controller
 * answers like a Wii Remote with a built-in extension that Wii games do not know (ID ....0120). This code rewrites both
 * directions of that link so the game sees a Wii Remote with a Classic Controller:
 *
 *   game -> Pro: the reporting mode is forced to 0x3D (all 21 extension bytes), and everything the Pro lacks (infrared,
 *                speaker, EEPROM calibration, register writes) is turned into a request it does answer.
 *   Pro -> game: extension ID, calibration and data reports are rewritten; the data report gets the layout the game asked
 *                for, encrypted with the game's own key when the game turned encryption on.
 *
 * Only controllers that answer with the Pro extension ID are touched. Nothing is done while the GamePad emulation is on
 * (the firmware then talks to no real controller). See README.md.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

/* Functions of the original firmware (addresses in procon.ld). */
extern void fw_report_activity(u8 *report, u32 handle);
extern u32 fw_output_activity(u8 *report, u32 handle, u32 emulating);
extern void fw_set_key(u32 handle, const u8 *data, u32 offset, u32 len);
extern void fw_encrypt(u32 handle, u8 *data, u32 len, u32 offset);
extern void fw_decrypt(u32 handle, u8 *data, u32 len, u32 offset);
extern void fw_sync_after_write(const void *ptr, u32 len);

/* What the Pro stands for. One build each: the code of all of them would not fit in the firmware. */
#define CLASSIC 0 /* a Wii Remote with a Classic Controller */
#define REMOTE 1  /* a Wii Remote alone, held sideways */
#define NUNCHUK 2 /* a Wii Remote and a Nunchuk, the right stick as the pointer */
#define UPRIGHT 3 /* a Wii Remote alone, pointed at the screen */
#define MOTIONPLUS 4 /* a Wii Remote with a Nunchuk like NUNCHUK, and a MotionPlus whose gyroscopes follow the right stick */
#ifndef MODE
#define MODE CLASSIC
#endif
#ifndef OTHERM
#define OTHERM 0 /* with REMOTE: Metroid: Other M, in which the remote is held sideways, pointed at the screen and turned upright */
#endif
#ifndef REST_Y
#define REST_Y 281 /* where the middle of the screen is for a game that uses KPAD's aiming mode: see dots() */
#endif
#define NOEXT (MODE == REMOTE || MODE == UPRIGHT) /* nothing plugged into the remote */

#if MODE == MOTIONPLUS
#define SLOTS 2 /* the state of each is larger: Skyward Sword is played with one Pro, and a slot is spare */
#else
#define SLOTS 6 /* four controllers, a balance board and one to spare */
#endif
#define MAGIC 0x50524f31u /* "PRO1" */
#define PROBE 2 /* slot.rd_moved: the pending read is our question, not the game's */

struct slot {
    u8 used, handle, pro, enc, pro_enc, fmt, mode, leds;
    u8 ir, spk, calibrated, rd_pending, rd_reg, rd_err, rd_moved, nacks;
    u8 acks[4];
    u16 rd_size, rd_low;
    u32 rd_addr;
    u16 center[4];
    u16 buttons; /* Wii Remote buttons of the last data report, for the other reports that carry them */
    u8 tick;     /* counts reports while a shake button is held */
#if MODE == MOTIONPLUS
    /* the MotionPlus: 0 or the mode the game turned it on in (4, or 5 with the Nunchuk), the steps of that turning on, the state
     * of the challenge and its timer, which of y0 and y1 the game asked for, which report is next, the stick of the last report */
    u8 mp, mp_ph, mp_cs, mp_x, mp_ct, mp_f;
    /* where the remote the right stick stands for points (camera pixels: yaw, pitch, and roll), and how far it moved; and where the
     * stick wants the pitch and the roll: gravity follows them at once, the gyroscopes through the filter (see mp_step) */
    short mp_pos[3], mp_d[3], mp_ty, mp_tr;
    signed char mp_cd; /* a leap: 48 to the right, -48 to the left, counting to 0 (the burst is the first 7, the rest keeps another from coming) */
#endif
};

static struct {
    u32 magic;
    u32 next;
    struct slot slots[SLOTS];
#if MODE == MOTIONPLUS
#endif
} g __attribute__((section(".bss.g")));

static void zero(void *p, u32 n)
{
    u8 *b = p;
    while (n--)
        *b++ = 0;
}

static struct slot *reset(struct slot *s, u32 handle)
{
    zero(s, sizeof(*s));
    s->used = 1;
    s->handle = handle;
    s->fmt = 1;
    return s;
}

static struct slot *find(u32 handle)
{
    u32 i;
    if (g.magic != MAGIC) {
        zero(&g, sizeof(g));
        g.magic = MAGIC;
    }
    for (i = 0; i < SLOTS; i++)
        if (g.slots[i].used && g.slots[i].handle == handle)
            return &g.slots[i];
    for (i = 0; i < SLOTS; i++)
        if (!g.slots[i].used)
            return reset(&g.slots[i], handle);
    if (++g.next >= SLOTS)
        g.next = 0;
    return reset(&g.slots[g.next], handle);
}

/* The handle belongs to someone else from now on: give its slot back, so slots of gone controllers never pile up. */
static void release(u32 handle)
{
    u32 i;
    if (g.magic != MAGIC)
        return;
    for (i = 0; i < SLOTS; i++)
        if (g.slots[i].handle == handle)
            g.slots[i].used = 0;
}

static void push_ack(struct slot *s, u32 id)
{
    if (s->nacks < sizeof(s->acks))
        s->acks[s->nacks++] = id;
}

#if MODE == CLASSIC
static const u8 calibration[16] = {0xe1, 0x1f, 0x80, 0xe1, 0x1f, 0x80, 0xe1, 0x1f,
                                   0x80, 0xe1, 0x1f, 0x80, 0,    0,    0x55, 0xaa};
#elif MODE == NUNCHUK || MODE == MOTIONPLUS
static const u8 calibration[16] = {0x80, 0x80, 0x80, 0,    0xb3, 0xb3, 0xb3, 0,
                                   0xe0, 0x20, 0x80, 0xe0, 0x20, 0x80, 0xee, 0x43};
#endif

#if MODE == MOTIONPLUS
#include "mp_const.h"
#define MP_ON(s) ((s)->mp)
#define MP_INACTIVE(s) (!(s)->mp) /* the MotionPlus answers at 0xA6, not yet at 0xA4 */
#define MP_PLAIN(s) ((s)->rd_addr >> 16 == 0xa6) /* the MotionPlus does not encrypt, whatever the Nunchuk behind it does */
#else
#define MP_ON(s) 0
#define MP_INACTIVE(s) 0
#define MP_PLAIN(s) 0
#endif

#if MODE == MOTIONPLUS

/*
 * What a game writes to the MotionPlus: 0xA600FE turns it on (4: gyroscopes, 5: with the Nunchuk passed through), 0xA400F0 or a
 * zero at 0xA400FE turns it off, 0xA400F1 asks for y0 or y1 of the challenge. Turning it on or off drops the extension for a
 * moment: translate_in sends the status reports for it.
 */
__attribute__((noinline)) static void mp_write(struct slot *s, u32 addr, u32 v)
{
    if (addr == 0xa600fe && (v | 1) == 5) {
        s->mp = v;
        s->enc = 0; /* it starts plain: the game's key was for the Nunchuk */
        s->mp_ph = 1;
        zero(s->mp_pos, 2 * sizeof(s->mp_pos) + 2 * sizeof(s->mp_ty) + sizeof(s->mp_cd)); /* up to mp_cd, which follows */
    } else if (s->mp && (addr == 0xa400f0 || (addr == 0xa400fe && !v))) {
        s->mp = 0;
        s->mp_ph = 1;
    } else if (s->mp && addr == 0xa400f1) {
        s->mp_ct = v & 1;
        s->mp_cs = 0x14;
        s->mp_x = 30;
    }
}

/* One byte of the registers of the MotionPlus (0xA600xx before it is on, 0xA400xx after). */
__attribute__((noinline)) static u32 mp_memory(const struct slot *s, u32 a)
{
    if (a >= 0x20 && a < 0x40)
        return mp_calibration[a - 0x20];
    if (a >= 0x40 && a < 0x50) /* the calibration of the passed through Nunchuk */
        return calibration[a & 15];
    if (a >= 0x50 && a < 0x90) {
        a -= 0x50;
        if (s->mp_cs == 0x0e)
            return a < sizeof(mp_x) ? mp_x[a] : 0;
        if (s->mp_cs == 0x1a)
            return s->mp_ct ? mp_y1[a] : a < sizeof(mp_y0) ? mp_y0[a] : 0;
        return 0;
    }
    switch (a) {
    case 0xf7: return s->mp_cs;
    case 0xfc: return s->mp ? 0xa4 : 0xa6; /* 00 00 A6 20 00 05, then 00 00 A4 20 <mode> 05 */
    case 0xfd: return 0x20;
    case 0xfe: return s->mp;
    case 0xff: return 5;
    }
    return 0;
}
#endif

/* One byte of the memory the game believes the controller has: EEPROM (reg == 0) or the extension registers. */
#if MODE == MOTIONPLUS
__attribute__((section(".text.mp_mem"))) /* the code of the MotionPlus is larger: this one goes to a block of its own */
#endif
__attribute__((noinline)) static u32 memory(const struct slot *s, u32 reg, u32 addr)
{
    if (!reg) {
        u32 i = addr - 0x16;
        if (i >= 20) /* accelerometer calibration lives at 0x16 and 0x20, the rest (infrared, Mii) reads as zero */
            return 0;
        if (i >= 10)
            i -= 10;
        if (i < 3)
            return 0x80;
        if (i >= 4 && i < 7)
            return 0x9a;
        return i == 9 ? 0xa3 : 0;
    }
#if NOEXT /* no extension: register reads are refused before anything asks here */
    (void)s;
    return 0;
#else
#if MODE == MOTIONPLUS
    if ((addr >> 16) == 0xa6 || s->mp)
        return mp_memory(s, addr & 0xff);
#endif
    addr &= 0xff;
    if (addr >= 0x20 && addr < 0x40) { /* the extension's calibration, twice, with its two checksum bytes */
        return calibration[addr & 0x0f];
    }
    if (addr >= 0xfa) { /* 00 00 A4 20 <data format> 01 is a Classic Controller, 00 00 A4 20 00 00 a Nunchuk */
        switch (addr) {
        case 0xfc: return 0xa4;
        case 0xfd: return 0x20;
        case 0xfe: return MODE == CLASSIC ? s->fmt : 0;
        case 0xff: return MODE == CLASSIC;
        default: return 0;
        }
    }
    return 0;
#endif
}

__attribute__((noinline)) static void translate_out(u8 *r, struct slot *s)
{
    u32 addr, size, reg;

    switch (r[0]) {
    case 0x11: /* LEDs */
        s->leds = r[1] & 0xf0;
        if (s->pro && (r[1] & 2))
            push_ack(s, 0x11);
        break;
    case 0x12: /* data reporting mode */
        s->mode = r[2];
        if (s->pro) {
            r[2] = 0x3d;
#if MODE != CLASSIC
            r[1] |= 4; /* report all the time: a held shake button must keep moving the accelerometer */
#endif
        }
        break;
    case 0x13: /* infrared camera */
    case 0x1a:
    case 0x14: /* speaker */
    case 0x19:
        if (r[0] == 0x13 || r[0] == 0x1a)
            s->ir = (r[1] >> 2) & 1;
        else
            s->spk = (r[1] >> 2) & 1;
        if (s->pro) { /* the Pro has neither: send its LEDs instead and rename the acknowledgement */
            if (r[1] & 2)
                push_ack(s, r[0]);
            r[0] = 0x11;
            r[1] = s->leds | (r[1] & 3);
        }
        break;
    case 0x16: /* write memory */
        reg = r[1] & 4;
        addr = (u32)r[2] << 16 | (u32)r[3] << 8 | r[4];
        if (reg) {
#if MODE == MOTIONPLUS
            mp_write(s, addr, r[6]);
#endif
            if (addr == 0xa400f0) {
                if (r[6] == 0xaa)
                    s->enc = 1;
                else if (r[6] == 0x55)
                    s->enc = 0;
            }
            if (addr == 0xa400fe)
                s->fmt = r[6];
            if (addr >= 0xa40040 && addr < 0xa40050)
                fw_set_key(s->handle, r + 6, addr - 0xa40040, r[5] & 0x1f);
        }
        if (s->pro) { /* always a harmless write, so the Pro never turns its own encryption on */
            r[1] = (r[1] & 1) | 4;
            r[2] = 0xa4;
            r[3] = 0;
            r[4] = 0xf0;
            r[5] = 1;
            r[6] = 0x55;
        }
        break;
    case 0x17: /* read memory */
        reg = r[1] & 4;
        addr = (u32)r[2] << 16 | (u32)r[3] << 8 | r[4];
        size = (u32)r[5] << 8 | r[6];
        s->rd_pending = 1;
        s->rd_reg = reg != 0;
        s->rd_addr = addr;
        s->rd_low = addr;
        s->rd_size = size;
        s->rd_err = 0;
        s->rd_moved = s->pro;
        /* A game's first question, which a Wii Remote refuses. It drops the controller when a later read fails, so this one is
         * turned into "which extension is this?": the Pro is known before the reads it cannot answer. */
        if (!reg && addr == 0x1770 && size == 1) {
            s->rd_moved = PROBE;
            r[1] = (r[1] & 1) | 4;
            r[2] = 0xa4;
            r[3] = 0;
            r[4] = 0xfe;
            r[5] = 0;
            r[6] = 2;
            break;
        }
        if (!s->pro)
            break;
        if (reg && (NOEXT || ((addr >> 16) != 0xa4 && !(MP_INACTIVE(s) && (addr >> 16) == 0xa6))))
            s->rd_err = 7; /* no extension, motion plus, speaker or infrared camera */
        else if ((reg ? addr & 0xff : addr) + size > 0x100)
            s->rd_err = 8;
        if (s->rd_err)
            size = 1;
        /* ask for registers the Pro does have; the reply is rewritten with what the game asked for */
        r[1] = (r[1] & 1) | 4;
        r[2] = 0xa4;
        r[3] = 0;
        r[4] = 0;
        r[5] = size >> 8;
        r[6] = size;
        break;
    }
}

static int is_pro_id(const struct slot *s, const u8 *id, u32 *encrypted)
{
    u8 t[2];
    t[0] = id[0];
    t[1] = id[1];
    *encrypted = 0;
    if (t[0] == 0x01 && t[1] == 0x20)
        return 1;
    if (!s->enc)
        return 0;
    fw_decrypt(s->handle, t, 2, 0xfe);
    *encrypted = 1;
    return t[0] == 0x01 && t[1] == 0x20;
}

/* The Pro puts its own bits where a Wii Remote has its buttons. */
static void put_buttons(u8 *r, const struct slot *s)
{
    r[1] = s->buttons;
    r[2] = s->buttons >> 8;
}

__attribute__((noinline)) static void read_reply(u8 *r, struct slot *s)
{
    u32 len = (r[3] >> 4) + 1, err = r[3] & 0x0f, off = (u32)r[4] << 8 | r[5];
    u32 pos, at, i, encrypted;

    if (!s->rd_pending)
        return;
    if (s->rd_moved == PROBE) { /* note who answered, and give the game the refusal it expects */
        s->rd_pending = 0;
        if (!err && r[6] == 0x01 && r[7] == 0x20)
            s->pro = 1;
        if (s->pro)
            put_buttons(r, s);
        r[3] = 8;
        r[4] = 0x17;
        r[5] = 0x70;
        zero(r + 6, 16);
        return;
    }
    /* position of this chunk inside the request, whether the address was rewritten or not */
    pos = s->rd_moved ? off : (u16)(off - s->rd_low);
    at = s->rd_addr + pos;

    /* A Wii Remote never fails to read its own calibration; the Pro has none. This comes before the identification. */
    if (err && !s->rd_moved && !s->rd_reg && s->rd_addr + s->rd_size <= 0x100) {
        s->pro = 1;
        if (s->rd_size > 16) { /* one reply cannot carry it: the game drops the controller (see PROBE, which avoids this) */
            s->rd_pending = 0;
            return;
        }
        len = s->rd_size;
        err = 0;
    }

    if (!s->rd_moved && s->rd_reg && (s->rd_addr >> 16) == 0xa4 && !err) { /* a controller tells what it is */
        i = 0xfe - (off & 0xff);
        if ((off & 0xff) <= 0xfe && i + 2 <= len) {
            s->pro = is_pro_id(s, r + 6 + i, &encrypted);
            if (s->pro) {
                s->pro_enc = encrypted;
                s->calibrated = 0;
            }
        }
    }

    if (pos + len >= s->rd_size || err || s->rd_err)
        s->rd_pending = 0;
    if (!s->pro)
        return;

    put_buttons(r, s);
    r[4] = at >> 8;
    r[5] = at;
    if (s->rd_err) {
        r[3] = s->rd_err;
        zero(r + 6, 16);
        return;
    }
    r[3] = (len - 1) << 4;
    for (i = 0; i < 16; i++)
        r[6 + i] = i < len ? memory(s, s->rd_reg, at + i) : 0;
    if (s->rd_reg && s->enc && !MP_PLAIN(s))
        fw_encrypt(s->handle, r + 6, len, at & 0xff);
}

#if !NOEXT
/* Pro stick (12 bit) to a Classic Controller axis: center + delta * 3 / 2^shift, clamped. */
static u32 axis(u32 raw, u32 center, u32 shift, int mid, int max)
{
    int v = mid + ((((int)raw - (int)center) * 3) >> shift);
    return v < 0 ? 0 : v > max ? max : v;
}
#endif

/* The four 12 bit axes of the Pro (LX, RX, LY, RY); the first report gives their resting position. */
static void sticks(struct slot *s, const u8 *p, u32 *raw)
{
    u32 i;
    for (i = 0; i < 4; i++)
        raw[i] = p[2 * i] | (u32)(p[2 * i + 1] & 0x0f) << 8;
    if (!s->calibrated) {
        for (i = 0; i < 4; i++)
            s->center[i] = raw[i] - 0x800 + 500 < 1000 ? raw[i] : 0x800;
        s->calibrated = 1;
    }
}

#if MODE == CLASSIC
/* Pro extension bytes to Classic Controller data in the format the game selected. */
__attribute__((noinline)) static void classic_data(struct slot *s, const u8 *p, u8 *c)
{
    u32 raw[4], i, lt, rt, x, y, rx, ry;

    sticks(s, p, raw);
    lt = p[8] & 0x20 ? 0 : 0xff; /* buttons are active low */
    rt = p[8] & 0x02 ? 0 : 0xff;
    zero(c, 9);
    if (s->fmt == 2 || s->fmt == 3) {
        u32 k = s->fmt == 2; /* format 2 has one extra byte of low bits before the triggers */
        for (i = 0; i < 4; i++)
            c[i] = axis(raw[i], s->center[i], 5, 128, 255);
        c[4 + k] = lt;
        c[5 + k] = rt;
        c[6 + k] = p[8] | 1;
        c[7 + k] = p[9];
        return;
    }
    x = axis(raw[0], s->center[0], 7, 32, 63);
    rx = axis(raw[1], s->center[1], 8, 16, 31);
    y = axis(raw[2], s->center[2], 7, 32, 63);
    ry = axis(raw[3], s->center[3], 8, 16, 31);
    lt >>= 3;
    rt >>= 3;
    c[0] = (rx >> 3) << 6 | x;
    c[1] = ((rx >> 1) & 3) << 6 | y;
    c[2] = (rx & 1) << 7 | (lt >> 3) << 5 | ry;
    c[3] = (lt & 7) << 5 | rt;
    c[4] = p[8] | 1;
    c[5] = p[9];
}
#else
#define PUSH 600 /* how far the left stick goes before it counts as the D-pad */

/*
 * For each bit of the Pro's pressed buttons (~(p[8] << 8 | p[9])), the Wii Remote button it presses (byte 0 | byte 1 << 8).
 */
#if MODE == REMOTE
/*
 * Sideways, the D-pad is turned a quarter; A is 2, B is 1, ZR is A, ZL, X and L are B; Y and R shake. The right and left
 * thumbs of a sideways remote rest on 2 and 1, and A and B are the triggers of the shoulders.
 */
#define SHAKE (OTHERM ? 0x0200 : 0x0220) /* Other M has no use for a shake: Y turns the remote upright there */
static const u16 keys[16] = {0x0002, 0x0008, 0x0800, 0x0400, 0x0100, 0,      0x0200, 0x0400,
                             0,      0,      0x0010, 0x8000, 0x1000, 0x0400, 0x0001, 0x0004};
#else
/*
 * A is A, B is B, ZL is B and ZR is A as well; Y shakes and L is 1; with a Nunchuk R is its Z and X its C. The two stick clicks
 * have the rest: the right one is 2 and the left one lets the right stick tilt the remote.
 */
#define SHAKE 0x0020
static const u16 keys[16] = {0x0008, 0x0001, 0x0800, 0,      0x0800, 0,      0x0400, 0x0400,
                             0,      0,      0x0010, 0x8000, 0x1000, 0x0200, 0x0004, 0x0002};
#endif

/* How far a stick axis leans the Wii Remote: 26 counts of the accelerometer (1 g) is all the way. */
#if MODE == MOTIONPLUS
__attribute__((noinline)) /* one copy only: the code has little room */
#endif
static int lean(u32 raw, u32 center)
{
    int t = ((int)raw - (int)center) * 3 / 128;
    return t < -26 ? -26 : t > 26 ? 26 : t;
}

/*
 * The accelerometer of the Wii Remote (3 bytes) as the right stick tilts it. What gravity does not lean sideways stays on the
 * third axis, so the pull is always 1 g and a game can read an angle from it.
 */
#if MODE == MOTIONPLUS
__attribute__((section(".text.mp_tilt")))
#endif
__attribute__((noinline)) static void tilt(const struct slot *s, const u32 *raw, u32 upright, u8 *a)
{
    int tx = lean(raw[1], s->center[1]), ty = lean(raw[3], s->center[3]), up;

#if MODE == MOTIONPLUS
    if (s->mp) { /* the stick sideways turns the remote about the vertical, which the gyroscope sees and gravity does not */
        tx = (s->mp_tr * 5 + 128) >> 8; /* rolls by the same angle (a stick sideways while the left click is held) */
        /* up and down tilts it by the same angle as the pointer (0.0429 degrees a pixel: a count of 1 g is 26 sin(angle)), to the
         * nearest count: a count that flickers between two values would be noise when the game snaps the pitch to gravity */
        ty = (s->mp_ty * 5 + 128) >> 8;
    } else if (!upright) { /* before the MotionPlus is on, it is the Nunchuk mode */
        tx = ty = 0;
    }
#elif MODE != REMOTE
    /* the remote lies still unless the left stick click is held: moving the pointer fast would tilt it by up to 1 g, which
     * Super Mario Galaxy takes for a swing and answers with a spin */
    if (!upright)
        tx = ty = 0;
#endif
    for (up = 26; up && up * up + tx * tx + ty * ty > 26 * 26; up--)
        ;
#if MODE == REMOTE
#if OTHERM
    /* held level, whatever the right stick does (it aims), or upright with the pointer end up: the long axis reads -1 g, which
     * Other M wants of the remote "held vertically" (pointer end up, buttons to the player) for its Concentration */
    (void)tx, (void)ty;
    a[0] = 0x80;
    a[1] = 0x80 - (upright ? 26 : 0);
    a[2] = 0x80 + (upright ? 0 : 26);
#else
    a[0] = 0x80 - ty; /* held sideways, the long axis (y) goes left to right */
    a[1] = 0x80 + tx;
    a[2] = 0x80 + up;
    (void)upright;
#endif
#else
    a[0] = 0x80 - tx; /* pointed at the screen, buttons up: what the Star Ball of Galaxy reads (SphereAccelSensorController) */
    a[1] = 0x80 - ty; /* the long axis reads positive towards the player: KPAD's z is the accelerometer's y */
    a[2] = 0x80 + up;
#endif
}

#if MODE == MOTIONPLUS
/*
 * What Skyward Sword does with the sensors (its source, and the 2009 SDK's KPAD and KMPLS): the cursor is the angle of the
 * MotionPlus orientation, a full screen being 25.3 degrees (0x1200). The SDK integrates the gyroscopes, and pulls the yaw to the
 * camera (a dot at 512 camera pixels is 21 degrees: 0.0429 degrees a pixel, whatever the dots say at most 17.6 degrees because the
 * frame of the SDK ends at 410 pixels) and the pitch to gravity. So the sensors must agree on the angle: a pixel of the remote
 * the stick stands for is 0.0429 degrees for the gyroscopes (3.63 counts for a degree a second, 200 reports a second assumed),
 * for gravity (26 counts of 1 g) and for the dots, which are sent only where the SDK accepts them; beyond, the gyroscopes go on.
 * Gravity follows what the stick asks for and not the filtered remote, so that its revision (3 percent a report) pulls the pitch
 * the right way at once. Only the yaw has a camera to lock it: the pitch is the gyroscope alone and gravity, so a gyroscope
 * that turns too little (more reports a second than assumed: the SDK integrates the rate for the time it measures between
 * reports) shows as a pitch that moves and returns slowly, which is what a console showed at 125 reports a second.
 */
#define GYRO 32 /* gyroscope counts for a pixel the remote turns between two reports */

/*
 * The leap of Skyward Sword: a quick move of the remote to the side, which the game finds from the gyroscope, a turn of more than
 * two turns a second (720 degrees a second) being a flag of its flick detectors (d_pad.cpp). A stick cannot be that quick, and
 * no one throws a stick at the speed it takes, so the leap is a button: with the left click held, the right stick leaning to a
 * side is a flick that way (it rolls the remote too, and the pointer stays). The game reads the newest of the samples of a
 * frame (EGG's CoreController takes the first of the 16 that KPAD gives), which is 5 milliseconds against 16 of a frame, so one
 * report would be missed twice in three: the flick lasts 7 reports of 120 pixels (2.9 turns a second), 840 pixels of yaw that
 * the pointer then comes back from. Another leap comes only after the stick is let go and 42 reports have passed. It takes how far
 * the stick leans (0 when the click is not held) and returns the move of the yaw for this report, or 0.
 */
__attribute__((noinline, section(".text.mp_flick"))) static int mp_flick(struct slot *s, int u)
{
    int c = s->mp_cd, o = u * u > 22500; /* leaning past 150 of the 275 units of the stick */

    if (o && !c)
        c = u > 0 ? 49 : -49; /* the burst is the reports at 49 down to 43 */
    s->mp_cd = c - (c > 0) + (c < 0);
    if (o && c * c < 1764)
        s->mp_cd = c > 0 ? 42 : -42; /* the stick is still out: no other leap yet */
    return c > 42 ? 120 : c < -42 ? -120 : 0;
}

/*
 * The remote that the right stick stands for. It follows the stick through a filter, quickly going out and slowly coming back
 * (a swing out and a slow return, not two swings), and the pointer, the accelerometer and the gyroscopes all come from where it
 * points, so that they agree as the sensors of a real remote do. The noise of a resting stick is not a movement.
 */
/* How far each of the yaw, the pitch and the roll goes (camera pixels, 25 degrees for the first two and 40 for the roll), and how
 * much of a stick, in sixteenths. */
__attribute__((section(".rodata.mp_reach"))) static const short mp_reach[3][2] = {{600, 35}, {580, 34}, {900, 55}};

__attribute__((noinline)) static void mp_step(struct slot *s, const u32 *raw, u32 roll)
{
    u32 i;

    for (i = 0; i < 3; i++) {
        u32 a = i == 1 ? 3 : 1; /* the stick: x for the yaw and the roll, y for the pitch */
        int t = ((int)raw[a] - (int)s->center[a]) >> 2, u = t, was = s->mp_pos[i], d, st, k, cap = mp_reach[i][0];

        if (t > -24 && t < 24)
            t = 0;
        else /* a full stick points 25 degrees away, as far as the screen goes for the game (600 pixels) */
            t = t * mp_reach[i][1] >> 4;
        t = t < -cap ? -cap : t > cap ? cap : t;
        if (i != 1 && roll == (i == 0)) /* the left click held: the stick rolls the remote (to steer a bird) and leaves the pointer */
            t = 0;
        k = i ? 0 : mp_flick(s, roll ? u : 0);
        if (i)
            (&s->mp_ty)[i - 1] = t; /* mp_ty, mp_tr */
        d = t - was;
        st = k ? k : d >> (i == 0 && t * t < was * was ? 4 : 2); /* with no camera to lock it, the pitch comes back as fast as it went */
        if (!st && d > 0)
            st = 1; /* a negative d never shifts to zero */
        s->mp_d[i] = st;
        s->mp_pos[i] = was + st;
    }
}

/*
 * The 6 bytes of the extension when a MotionPlus is on: the gyroscopes (fast range), which read how the remote turned in this
 * report (to the right the yaw reading goes down, up the pitch reading goes down too: KMPLS reads a pitch above its zero as the turn that the long axis of the accelerometer reads more for, and up reads less, so the gyroscope and gravity do not fight), and,
 * with the Nunchuk passed through (mode 5), the Nunchuk's own bytes in every other report with a few bits moved.
 */
__attribute__((noinline)) static void mp_frame(struct slot *s, u8 *c)
{
    u32 yaw = 0x2000 - s->mp_d[0] * GYRO, pitch = 0x2000 - s->mp_d[1] * GYRO, roll = 0x2000 + s->mp_d[2] * GYRO, n = c[5];

    if (s->mp == 5 && (s->mp_f ^= 1)) {
        c[5] = (n & 0x20) | (n >> 1 & 0x40) | (c[4] & 1) << 7 | (n << 1 & 0x10) | (n << 2 & 0x0c);
        c[4] |= 1;
        return;
    }
    c[0] = yaw;
    c[1] = roll;
    c[2] = pitch;
    c[3] = yaw >> 8 << 2;
    c[4] = roll >> 8 << 2 | 1;
    c[5] = pitch >> 8 << 2 | 2;
}
#endif

/*
 * Pro extension bytes to the buttons and accelerometer (5 bytes, h) of a Wii Remote and, in Nunchuk mode, the 6 bytes of the
 * Nunchuk (c).
 *
 * A shake is a triangle wave of 3 g, 16 reports long. New Super Mario Bros. Wii compares the acceleration of each frame with
 * that of the frame before and wants four changes of 0.28 g, so the value has to move from every report to the next.
 */
__attribute__((noinline)) static void remote_data(struct slot *s, const u8 *p, u8 *h, u8 *c)
{
    u32 raw[4], i, k, w = 0, shake = 0;

    sticks(s, p, raw);
    k = ~((u32)p[8] << 8 | p[9]) & 0xffff;
    if (k & SHAKE) {
        i = s->tick++ & 15;
        shake = 0x30 + 20 * (i < 8 ? i : 16 - i);
    }
#if MODE == MOTIONPLUS
    if (s->mp)
        mp_step(s, raw, !(p[10] & 2));
#endif
#if OTHERM
    tilt(s, raw, k >> 5 & 1, h + 2); /* Y turns the remote upright, pointer end up */
#else
    tilt(s, raw, !(p[10] & 2), h + 2); /* the left stick click holds the remote upright, to roll by tilting */
#endif
#if MODE == REMOTE
    if ((int)raw[2] - s->center[2] > PUSH) /* the left stick doubles as the D-pad */
        k |= 1 << 0;
    if (s->center[2] - (int)raw[2] > PUSH)
        k |= 1 << 14;
    if (s->center[0] - (int)raw[0] > PUSH)
        k |= 1 << 1;
    if ((int)raw[0] - s->center[0] > PUSH)
        k |= 1 << 15;
    if (!(p[10] & 1)) /* clicking the stick that points presses what it points at */
        w |= 0x0800;
    (void)c;
#else
    if (!(p[10] & 1)) /* the right stick click is 2 */
        w |= 0x0100;
#if MODE == UPRIGHT
    (void)c;
#else
    c[0] = axis(raw[0], s->center[0], 5, 128, 255);
    c[1] = axis(raw[2], s->center[2], 5, 128, 255);
    c[2] = c[3] = shake ? shake : 0x80;
    c[4] = shake ? shake : 0xb3;
    c[5] = 3 ^ ((k >> 9 & 1) | (k >> 3 & 1) << 1); /* Z (R) and C (X), active low */
#if MODE == MOTIONPLUS
    if (s->mp)
        mp_frame(s, c);
#endif
#endif
#endif
    for (i = 0; i < 16; i++)
        if (k >> i & 1)
            w |= keys[i];
    h[0] = w;
    h[1] = w >> 8;
    if (shake)
        h[2] = h[3] = h[4] = shake;
}
#endif

#if MODE != CLASSIC
/* How far the pointer is from the middle, in camera pixels, from an axis of the right stick (2 bytes of the Pro). */
static int reach(const u8 *axis_bytes, u32 center)
{
    int d = (int)(axis_bytes[0] | (u32)(axis_bytes[1] & 0x0f) << 8) - (int)center;
    return (d < -1100 ? -1100 : d > 1100 ? 1100 : d) >> 2;
}

/*
 * The two lights of the sensor bar as the camera (1024 x 768) would see them with the pointer where the right stick is: n is
 * 12 (position and size of each) or 10 (positions only) bytes. Aiming right makes the camera's x smaller. The game's WPAD turns
 * the y it reads into 767 - y, so what KPAD sees as y grows when aiming up and the wire's y gets smaller. The middle of the
 * screen is at wire y REST_Y (281): with the sensor bar at the bottom (BT.BAR is 0 in the SYSCONF of the console) KPAD's aiming mode
 * puts the cursor where the middle of the two dots is 0.2 of the picture height down, 767 - (767 / 1024 + 0.2) * 512 = 281.
 */
#if MODE == MOTIONPLUS
__attribute__((section(".text.mp_dots"))) /* the usual block is wanted for other code */
#endif
__attribute__((noinline)) static void dots(u8 *b, u32 n, const struct slot *s, const u8 *p)
{
    u32 x, y, i, at;

    x = reach(p + 2, s->center[1]); /* the resting position is known: a data report has been read */
    y = reach(p + 6, s->center[3]);
    if (MP_ON(s)) { /* the remote the stick stands for, as the gyroscopes and the accelerometer have it */
#if MODE == MOTIONPLUS
        x = s->mp_pos[0];
        y = s->mp_pos[1];
        if (x + 410 > 820u || y + 250 > 500u) /* beyond what the frame of the SDK accepts there is no dot: the gyroscopes go on */
            return;
#endif
    }
    /* sideways, a resting stick is a remote not aimed at the screen: Metroid: Other M changes its view when it is; and a remote
     * turned upright, pointer end up, cannot see the sensor bar either */
    if (MODE == REMOTE && ((x + 40 < 80u && y + 40 < 80u) || (OTHERM && !(p[9] & 0x20))))
        return;
    x = 512 - 67 - x;
    y = REST_Y - y;
    for (i = 0; i < 2; i++, x += 134) {
        if (n == 12) {
            at = 3 * i;
            b[at] = x;
            b[at + 1] = y;
            b[at + 2] = (y >> 8) << 6 | (x >> 8) << 4 | 3;
        } else { /* x1 y1 (high bits of both) x2 y2 */
            at = 3 * i;
            b[at] = x;
            b[at + 1] = y;
            b[2] = i ? b[2] | (y >> 8) << 2 | x >> 8 : (y >> 8) << 6 | (x >> 8) << 4;
        }
    }
}
#endif

/* Turns a 0x3D report of the Pro into the report mode the game asked for; returns its length, report ID included. */
__attribute__((noinline)) static u32 data_report(u8 *r, struct slot *s)
{
    u8 p[11], c[9], h[5];
    u32 i, mode, at, ir, ext;

    for (i = 0; i < sizeof(p); i++)
        p[i] = r[1 + i];
    if (s->pro_enc && s->enc)
        fw_decrypt(s->handle, p, sizeof(p), 0);
#if MODE == CLASSIC
    classic_data(s, p, c);
    h[0] = h[1] = 0; /* no Wii Remote button is pressed, and the remote lies flat */
    h[2] = h[3] = 0x80;
    h[4] = 0x9a;
#else
    zero(c, sizeof(c));
    remote_data(s, p, h, c);
#endif
    s->buttons = h[0] | h[1] << 8;

    mode = s->mode >= 0x30 && s->mode <= 0x3d ? s->mode : 0x3d;
    if (mode == 0x3d) {
        at = 1;
        ext = 21;
    } else {
        r[1] = h[0];
        r[2] = h[1];
        at = 3;
        if (mode == 0x31 || mode == 0x33 || mode == 0x35 || mode == 0x37) {
            r[at++] = h[2];
            r[at++] = h[3];
            r[at++] = h[4];
        }
        ir = mode == 0x33 ? 12 : mode == 0x36 || mode == 0x37 ? 10 : 0;
        for (i = 0; i < ir; i++)
            r[at + i] = 0xff; /* no dot in sight */
#if MODE != CLASSIC
        if (ir && s->ir)
            dots(r + at, ir, s, p);
#endif
        at += ir;
        ext = mode == 0x32 ? 8 : mode == 0x34 ? 19 : mode == 0x35 ? 16 : mode == 0x36 ? 9 : mode == 0x37 ? 6 : 0;
    }
    for (i = 0; i < ext; i++)
        r[at + i] = i < sizeof(c) ? c[i] : 0;
    if (s->enc && ext)
        fw_encrypt(s->handle, r + at, ext, 0);
    r[0] = mode;
    return at + ext;
}

#if MODE == MOTIONPLUS
/*
 * Turning the MotionPlus on or off drops the extension for a moment, and the game waits for it: one report of the Pro becomes a
 * status report without the extension, a few reports later another one with it. Returns whether r is a status report now.
 */
__attribute__((noinline)) static u32 mp_status(u8 *r, struct slot *s)
{
    u32 on;

    if (s->mp_ph == 1) {
        on = 0;
        s->mp_ph = 2;
    } else if (++s->mp_ph < 8) {
        return 0;
    } else {
        on = 1;
        s->mp_ph = 0;
        s->mp_cs = 2; /* the MotionPlus is preparing the challenge */
        s->mp_x = 30;
    }
    r[0] = 0x20;
    put_buttons(r, s);
    r[3] = s->leds | on << 1 | s->spk << 2 | s->ir << 3;
    r[6] = 0xc0; /* the two bytes between are not looked at */
    return 1;
}
#endif

/* Rewrites one input report in place; returns the new length (report ID included) or 0 when it did not change. */
#if MODE == MOTIONPLUS
__attribute__((section(".text.mp_translate_in"))) /* a block of its own: the usual one is too small now */
#endif
__attribute__((noinline)) static u32 translate_in(u8 *r, struct slot *s)
{
    u32 i;

    if (r[0] == 0x21) {
        read_reply(r, s);
        return 0;
    }
    if (!s->pro)
        return 0;
    if (r[0] == 0x20) { /* status: extension or not, plus the speaker and camera the game thinks it enabled */
        put_buttons(r, s);
        r[3] = (r[3] & 0xf1) | (NOEXT ? 0 : 2) | s->spk << 2 | s->ir << 3;
    } else if (r[0] == 0x22) {
        put_buttons(r, s);
        if (r[3] == 0x11 && s->nacks) {
            r[3] = s->acks[0];
            s->nacks--;
            for (i = 0; i < s->nacks; i++)
                s->acks[i] = s->acks[i + 1];
            r[4] = 0;
        } else if (r[3] == 0x16) {
            r[4] = 0;
        }
    } else if (r[0] == 0x3d) {
#if MODE == MOTIONPLUS
        if (s->mp_ph && mp_status(r, s))
            return 7;
        if (s->mp_x && !--s->mp_x)
            s->mp_cs = s->mp_cs == 2 ? 0x0e : 0x1a;
#endif
        return data_report(r, s);
    }
    return 0;
}

/*
 * Called for every finished USB transfer of the Bluetooth chip, before the game gets it. ``xfer`` is the firmware's transfer
 * record: length at +6, buffer at +8.
 */
void procon_in(u8 *xfer)
{
    u8 *buf = *(u8 **)(xfer + 8);
    u32 len = *(u16 *)(xfer + 6), acl, n;

    /* HCI Connection Complete or Disconnection Complete: forget what that handle was */
    if (((buf[0] == 0x03 && buf[1] == 0x0b) || (buf[0] == 0x05 && buf[1] == 0x04)) && buf[2] == 0) {
        release(buf[3]);
        return;
    }
    if (buf[8] != 0xa1 || buf[9] < 0x20 || buf[9] > 0x3f)
        return;
    acl = buf[2] | (u32)buf[3] << 8;
    /* only whole reports: the layouts are read and written in full, so the length can only shrink */
    n = buf[9] == 0x20 ? 7 : buf[9] == 0x22 ? 5 : 22;
    if ((buf[1] & 0x30) == 0x20 && acl + 4 == len && acl >= n + 5) {
        n = translate_in(buf + 9, find(buf[0]));
        if (n) { /* HID header 0xA1 + report, then the L2CAP, ACL and transfer lengths */
            buf[2] = n + 5;
            buf[3] = 0;
            buf[4] = n + 1;
            buf[5] = 0;
            *(u16 *)(xfer + 6) = len = n + 9;
        }
        fw_sync_after_write(buf, len);
    }
    fw_report_activity(buf + 9, buf[0]);
}

/*
 * Called for every bulk transfer of the game that carries what looks like an output report; replaces the firmware's own
 * activity hook. ``transfer + 0xc`` points at the ioctlv vectors of the request: endpoint, length, data. The same call is
 * made for read requests, whose buffer may still hold an old report, so only the OUT endpoint is translated.
 */
u32 procon_out(u8 *report, u32 handle, u32 emulating, const u8 *transfer)
{
    u8 *const *vectors = *(u8 *const *const *)(transfer + 0xc);
    if (!emulating && *vectors[0] == 0x02) {
        u8 *buf = report - 9;
        u32 acl = buf[2] | (u32)buf[3] << 8, need = report[0] == 0x16 || report[0] == 0x17 ? 7 : report[0] == 0x12 ? 3 : 2;
        if (acl >= need + 5) {
            translate_out(report, find(handle));
            fw_sync_after_write(buf, 4 + acl);
        }
    }
    return fw_output_activity(report, handle, emulating);
}
