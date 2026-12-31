#!/usr/bin/env python3
"""Apply the static patches to the lifted PPU sources (private/lift/game). Idempotent; run after stack_fastpath.py.

Patches swap statements in the lifted C. Optional patches use FP_PATCH(n), set from FP_CHEATS;
core corrections apply unconditionally. Anchors must match exactly once.
Usage: lift_patches.py [LIFT_DIR] [--only NAME]   (--only: a later correction, on a lift that has the rest already)
"""
import sys
from pathlib import Path

# name, bit, file, guest address, original statement, replacement
PATCHES = [
    ("clantag4", None, "ppu_recomp_009.cpp", "func_0014FA18 (four-character player tag request and result capacity)",
     "        vm_write32(ctx->gpr[31] + 0x644, ctx->gpr[30]);\n        VM_STK_ST32(ctx, 0x78, ctx->gpr[30]);\n",
     "        vm_write32(ctx->gpr[31] + 0x644, 4);\n        VM_STK_ST32(ctx, 0x78, 4);\n"),
    ("debugbindings", 0, "ppu_recomp_021.cpp", "func_002E7F50 (controller binding parser, '!Retail' token)",
     "        if (((ctx->cr >> 1) & 1)) goto loc_002E8088;\n        vm_write8(ctx->gpr[20] + 0x68, ctx->gpr[30]);\n",
     "        if (((ctx->cr >> 1) & 1)) goto loc_002E8088;\n        vm_write8(ctx->gpr[20] + 0x68, FP_PATCH(0) ? 1 : ctx->gpr[30]);\n"),
    # Not gated: voice chat plays peers' voice itself (cellVoice FPV2 datagrams), so the scoreboard's Mute
    # ("scoring MuteUser", func_008F5EE8) has to reach it. The record is the player's network record from
    # func_002FB6D8; cellVoice finds the sender's PSN name in it.
    ("voicemute", 31, "ppu_recomp_066.cpp", "func_008F5EE8 (scoring MuteUser: record, then CVoiceChat mute toggle)",
     "        ctx->gpr[29] = vm_read16(ctx->gpr[9] + -0x3DA8);\n",
     "        ctx->gpr[29] = vm_read16(ctx->gpr[9] + -0x3DA8);\n        g_fp_mute_rec = (uint32_t)(ctx->gpr[9] - 0x10000);\n"),
    ("voicemute", 31, "ppu_recomp_066.cpp", "func_008F5EE8 (the toggle itself)",
     "        ctx->lr = 0x008F6CB4; func_0041E328(ctx); DRAIN_TRAMPOLINE(ctx);\n",
     "        fp_voice_game_mute(g_fp_mute_rec, (int)(ctx->gpr[4] & 1));\n        ctx->lr = 0x008F6CB4; func_0041E328(ctx); DRAIN_TRAMPOLINE(ctx);\n"),
    # Not gated: func_00122D30 (local co-op slots) formats "menucmd CoopShowStartP<n>" for every free slot, whether or
    # not a pad is on that port, every frame. fp_coop_prompt_filter (cellPad.c) turns Show into Hide past LOCAL PLAYERS.
    # fp_console_inject (FP_CMD_FILE, headless tests) runs one more command there; sp+0x80 is the 0x7D-byte command buffer.
    ("coopprompt", 30, "ppu_recomp_007.cpp", "func_00122D30 (runs the assembled CoopShow/HideStartP command)",
     "        ctx->lr = 0x001235B8; func_001DE460(ctx); DRAIN_TRAMPOLINE(ctx);\n",
     "        fp_coop_prompt_filter((uint32_t)ctx->gpr[3]);\n        ctx->lr = 0x001235B8; func_001DE460(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "        if (fp_console_inject((uint32_t)(ctx->gpr[1] + 0x80), 0x7C)) {\n"
     "            ctx->gpr[3] = (uint32_t)(ctx->gpr[1] + 0x80);\n"
     "            { uint32_t tmp = vm_read32(ctx->gpr[2] + -0x42EC); float ftmp; memcpy(&ftmp, &tmp, 4); ctx->fpr[1] = ftmp; }\n"
     "            ctx->gpr[5] = 0; ctx->gpr[6] = 0;\n"
     "            ctx->lr = 0x001235B8; func_001DE460(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "        }\n"),
    # The local AI must consume its virtual packet even with a pad attached. On guests, the original loop also
    # clears virtual mode before choosing physical input. Route just this slot to the existing virtual consumer.
    ("guestai", 29, "ppu_recomp_021.cpp", "func_002EB6C8 (prefer local AI virtual input on every net role)",
     "loc_002EB888:\n        ctx->gpr[0] = vm_read8(ctx->gpr[29] + 0x0);\n        ctx->gpr[31] = (int64_t)(int32_t)ctx->gpr[30];\n",
     "loc_002EB888:\n        ctx->gpr[0] = vm_read8(ctx->gpr[29] + 0x0);\n        ctx->gpr[31] = (int64_t)(int32_t)ctx->gpr[30];\n"
     "        if (FP_PATCH(29) && ctx->gpr[31] == vm_read32(0xF01804 + 0x24) &&\n"
     "            vm_read8(vm_read32(ctx->gpr[2] + 0x448C) + (uint32_t)ctx->gpr[31] * 0x1A8 + 9)) goto loc_002EB998;\n"),
    # FP_CHEATS=guestai: "net set aiEnabled 1" + "player toggleai on" also work on an online guest (notes/ai-toggle-re.md).
    # func_00020570 skips the behaviour object when byte 0xD6F660 (net role 0, a guest) is set, and func_000272E8 runs
    # AI think only off that role; the patch drops the first check and runs think for the local player on a guest.
    ("guestai", 29, "ppu_recomp_000.cpp", "func_00020570 (no behaviour object on a guest)",
     "loc_0002061C:\n        ctx->gpr[9] = vm_read32(ctx->gpr[2] + -0x7EB8);\n        ctx->gpr[0] = vm_read8(ctx->gpr[9] + 0x0);\n",
     "loc_0002061C:\n        ctx->gpr[9] = vm_read32(ctx->gpr[2] + -0x7EB8);\n        ctx->gpr[0] = FP_PATCH(29) ? 0 : vm_read8(ctx->gpr[9] + 0x0);\n"),
    ("guestai", 29, "ppu_recomp_000.cpp", "func_000272E8 (AI think for the local player on a guest)",
     "loc_00027444:\n        ctx->gpr[0] = vm_read8(ctx->gpr[29] + 0x20);\n",
     "loc_00027444:\n"
     "        if (FP_PATCH(29) && vm_read8(0xD6F660) && !vm_read8(0xF01804 + 0x31)) {\n"
     "            const uint32_t b = vm_read32(0xD1ACB8 + 8), e = vm_read32(0xD1ACB8 + 0xC);\n"
     "            const int32_t i = (int32_t)vm_read32(0xF01804 + 0x24);\n"
     "            if (b && e >= b && (e - b) % 4 == 0 && (e - b) / 4 <= 128 && i >= 0 && (uint32_t)i < (e - b) / 4) {\n"
     "                const uint32_t p = vm_read32(b + (uint32_t)i * 4);\n"
     "                if (p && vm_read8(p + 0x1549) && vm_read8(p + 0x154A) && !vm_read8(p + 0x154B) && vm_read32(p + 0x157C)) {\n"
     "                    const uint64_t r29 = ctx->gpr[29], r2 = ctx->gpr[2];\n"
     "                    ctx->gpr[3] = p; ctx->fpr[1] = ctx->fpr[31];\n"
     "                    ctx->lr = 0x00027444; func_0001C9A8(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "                    ctx->gpr[29] = r29; ctx->gpr[2] = r2;\n"
     "                }\n"
     "            }\n"
     "        }\n"
     "        ctx->gpr[0] = vm_read8(ctx->gpr[29] + 0x20);\n"),
    ("guestai", 29, "ppu_recomp_000.cpp", "func_0001E1C8 (let local AI play while free camera owns the physical pad)",
     "loc_0001E418:\n        ctx->gpr[9] = vm_read32(ctx->gpr[2] + -0x7EA8);\n",
     "loc_0001E418:\n"
     "        if (FP_PATCH(29) && vm_read8(ctx->gpr[31] + 0x1549)) goto loc_0001E2E0;\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[2] + -0x7EA8);\n"),
    ("guestai", 29, "ppu_recomp_005.cpp", "func_000C8E98 (local AI still has a human display name)",
     "        ctx->gpr[3] = ppc_rldicl(ctx->gpr[3], 0, 32);\n        ctx->gpr[0] = vm_read8(ctx->gpr[3] + 0x1549);\n        ctx->gpr[9] = vm_read32(ctx->gpr[3] + 0xB4);\n",
     "        ctx->gpr[3] = ppc_rldicl(ctx->gpr[3], 0, 32);\n"
     "        ctx->gpr[0] = (FP_PATCH(29) && vm_read8(ctx->gpr[3] + 0x1548) &&\n"
     "            vm_read32(ctx->gpr[3] + 0xA8) == vm_read32(0xF01804 + 0x24)) ? 0 : vm_read8(ctx->gpr[3] + 0x1549);\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[3] + 0xB4);\n"),
    ("guestai", 29, "ppu_recomp_005.cpp", "func_000C8E98 (rebuild an empty cached local name)",
     "        ctx->gpr[0] = vm_read8(ctx->gpr[3] + 0x1A4);\n        ctx->gpr[26] = ctx->gpr[3] | ctx->gpr[3];\n",
     "        ctx->gpr[0] = vm_read8(ctx->gpr[3] + 0x1A4);\n"
     "        if (FP_PATCH(29) && vm_read32(ctx->gpr[3]) == vm_read32(0xF01804 + 0x24) &&\n"
     "            vm_read32(ctx->gpr[3] + 0x188 + 0x14) == 0 && vm_read32(ctx->gpr[3] + 0x24 + 0x14) != 0) ctx->gpr[0] = 0;\n"
     "        ctx->gpr[26] = ctx->gpr[3] | ctx->gpr[3];\n"),
    ("debugbindings", 0, "ppu_recomp_021.cpp", "func_002EA400 (second '!Retail' site)",
     "        if (((ctx->cr >> 1) & 1)) goto loc_002E94B0;\n        vm_write8(ctx->gpr[22] + 0x68, ctx->gpr[31]);\n",
     "        if (((ctx->cr >> 1) & 1)) goto loc_002E94B0;\n        vm_write8(ctx->gpr[22] + 0x68, FP_PATCH(0) ? 1 : ctx->gpr[31]);\n"),
    # Route experiments are independent of the director and default off.
    ("aidirector", 28, "ppu_recomp_000.cpp", "func_0001C9A8 (surface check after combat facing gate, 0001D06C)",
     "        { uint32_t tmp = vm_read32(ctx->gpr[2] + -0x7B94); float ftmp; memcpy(&ftmp, &tmp, 4); ctx->fpr[31] = ftmp; }\n",
     "        if (fp_ai_surface_combat(ctx)) goto loc_0001CCB0;\n"
     "        { uint32_t tmp = vm_read32(ctx->gpr[2] + -0x7B94); float ftmp; memcpy(&ftmp, &tmp, 4); ctx->fpr[31] = ftmp; }\n"),
    ("aidirector", 28, "ppu_recomp_000.cpp", "func_0001C9A8 (path request shortcut permission, 0001D9EC)",
     "        ctx->gpr[7] = vm_read8(ctx->gpr[31] + 0x1634);\n",
     "        ctx->gpr[7] = fp_ai_route_request_flags((uint32_t)ctx->gpr[31], vm_read8(ctx->gpr[31] + 0x1634));\n"),
    ("aidirector", 28, "ppu_recomp_000.cpp", "func_0001C9A8 (failed route fallback, 0001D980)",
     "loc_0001D980:\n",
     "loc_0001D980:\n        if (fp_ai_route_hold((uint32_t)ctx->gpr[31])) goto loc_0001CCB0;\n"),
    ("aidirector", 28, "ppu_recomp_015.cpp", "func_00213860 (ground support after raised ray, 00213A80)",
     "        ctx->lr = 0x00213A80; func_00313A40(ctx); DRAIN_TRAMPOLINE(ctx);\n",
     "        ctx->lr = 0x00213A80; func_00313A40(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "        ctx->gpr[3] = fp_ai_ground_shortcut(ctx);\n"),
    ("aidirector", 28, "ppu_recomp_000.cpp", "func_0001C9A8 (flooded steering target, 0001D6DC)",
     "loc_0001D6DC:\n",
     "loc_0001D6DC:\n        if (fp_ai_route_flooded_target(ctx)) goto loc_0001D990;\n"),
    ("aidirector", 28, "ppu_recomp_015.cpp", "func_00213860 (flooded graph result, 002139E0)",
     "        ctx->lr = 0x002139E0; func_00213238(ctx); DRAIN_TRAMPOLINE(ctx);\n",
     "        ctx->lr = 0x002139E0; func_00213238(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "        ctx->gpr[3] = fp_ai_graph_water_route(ctx);\n"),
    # Not gated: func_0047FFA8 tops up the pool the physics jobs take memory from. CellSlabMemoryManager and the PhysX
    # thread can run it at the same time; both then fill the same empty slot, so the pool counts more free entries than its
    # bitmap has. Once the real ones are gone the jobs search for ever and the game freezes. One thread at a time: the second
    # finds the pool full and returns.
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_0047FC18 (before it: the lock and atomic helpers)",
     "void func_0047FC18(ppu_context* __restrict ctx) {\n",
     "#include <mutex>\n"
     "static std::mutex g_pool_refill;\n"
     "static uint32_t pool_load(ppu_context* ctx, uint32_t ea) { ctx->reserve_addr = ea; return vm_read32(ea); } // ppu_stwcx32 fails without the reservation\n"
     "static bool pool_store(ppu_context* ctx, uint32_t ea, uint32_t was, uint32_t now) { const bool ok = ppu_stwcx32(ea, was, now); ctx->reserve_addr = 0; return ok; }\n"
     "static bool pool_take(ppu_context* ctx, uint32_t ea) { for (;;) { const uint32_t v = pool_load(ctx, ea); if (!(v & 0x7FFFFFFFu)) return false; if (pool_store(ctx, ea, v, v - 1)) return true; } }\n"
     "static void pool_give(ppu_context* ctx, uint32_t ea) { for (;;) { const uint32_t v = pool_load(ctx, ea); if (pool_store(ctx, ea, v, v + 1)) return; } }\n"
     "static bool pool_claim(ppu_context* ctx, uint32_t pool, uint32_t block, uint32_t word, uint32_t bit) {\n"
     "        if (!pool_take(ctx, pool)) return false;\n"
     "        if (!pool_take(ctx, block + 8)) { pool_give(ctx, pool); return false; }\n"
     "        for (;;) { const uint32_t v = pool_load(ctx, word); if (v & bit) break; if (pool_store(ctx, word, v, v | bit)) return true; }\n"
     "        pool_give(ctx, block + 8); pool_give(ctx, pool); return false;\n"
     "}\n"
     "void func_0047FC18(ppu_context* __restrict ctx) {\n"),
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_0047FFA8 (refill of the physics memory pool)",
     "void func_0047FFA8(ppu_context* __restrict ctx) {\n",
     "void func_0047FFA8(ppu_context* __restrict ctx) {\n"
     "        const std::lock_guard<std::mutex> pool_refill_lock(g_pool_refill);\n"),
    # The two trims undo a refill. They lowered the same counters and set the same bitmap words with a plain read and write
    # while the jobs and the refill change them atomically, so updates got lost and the free count drifted from the bitmap.
    # Reserve one free entry, then claim its bit; an entry a job took meanwhile is skipped.
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_0047FC18 (trim: claim the entry before its memory is freed)",
     "        ctx->gpr[0] = vm_read32(ctx->gpr[24] + 0x8);\n"
     "        ctx->gpr[26] = ctx->gpr[26] + (int64_t)(-1);\n"
     "        ctx->gpr[0] = ctx->gpr[9] | ctx->gpr[0];\n"
     "        vm_write32(ctx->gpr[24] + 0x8, ctx->gpr[0]);\n",
     "        if (!pool_claim(ctx, vm_read32(ctx->gpr[20]), (uint32_t)ctx->gpr[29], (uint32_t)ctx->gpr[24] + 8, (uint32_t)ctx->gpr[9])) goto loc_0047FCD0;\n"
     "        ctx->gpr[26] = ctx->gpr[26] + (int64_t)(-1);\n"),
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_0047FC18 (trim: the counters)",
     "        ctx->gpr[11] = vm_read32(ctx->gpr[29] + 0x4);\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[29] + 0x8);\n"
     "        ctx->gpr[11] = ctx->gpr[11] + (int64_t)(-1);\n"
     "        ctx->gpr[9] = ctx->gpr[9] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[29] + 0x4, ctx->gpr[11]);\n"
     "        vm_write32(ctx->gpr[29] + 0x8, ctx->gpr[9]);\n"
     "        ctx->gpr[10] = vm_read32(ctx->gpr[20] + 0x0);\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[10] + 0x0);\n"
     "        ctx->gpr[9] = ctx->gpr[9] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[10] + 0x0, ctx->gpr[9]);\n"
     "        ctx->gpr[11] = vm_read32(ctx->gpr[27] + 0x4);\n"
     "        ctx->gpr[11] = ctx->gpr[11] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[27] + 0x4, ctx->gpr[11]);\n",
     "        pool_take(ctx, (uint32_t)ctx->gpr[29] + 4);\n"
     "        { const std::lock_guard<std::mutex> pool_count_lock(g_pool_refill); vm_write32(ctx->gpr[27] + 0x4, vm_read32(ctx->gpr[27] + 0x4) - 1); }\n"),
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_00481F58 (trim: claim the entry before its memory is freed)",
     "        ctx->gpr[0] = vm_read32(ctx->gpr[24] + 0x8);\n"
     "        ctx->gpr[27] = ctx->gpr[27] + (int64_t)(-1);\n"
     "        ctx->gpr[0] = ctx->gpr[9] | ctx->gpr[0];\n"
     "        vm_write32(ctx->gpr[24] + 0x8, ctx->gpr[0]);\n",
     "        if (!pool_claim(ctx, vm_read32(ctx->gpr[20]), (uint32_t)ctx->gpr[29], (uint32_t)ctx->gpr[24] + 8, (uint32_t)ctx->gpr[9])) goto loc_004820A8;\n"
     "        ctx->gpr[27] = ctx->gpr[27] + (int64_t)(-1);\n"),
    ("poolrefill", None, "ppu_recomp_033.cpp", "func_00481F58 (trim: the counters)",
     "        ctx->gpr[11] = vm_read32(ctx->gpr[29] + 0x4);\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[29] + 0x8);\n"
     "        ctx->gpr[11] = ctx->gpr[11] + (int64_t)(-1);\n"
     "        ctx->gpr[9] = ctx->gpr[9] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[29] + 0x4, ctx->gpr[11]);\n"
     "        vm_write32(ctx->gpr[29] + 0x8, ctx->gpr[9]);\n"
     "        ctx->gpr[10] = vm_read32(ctx->gpr[20] + 0x0);\n"
     "        ctx->gpr[9] = vm_read32(ctx->gpr[10] + 0x0);\n"
     "        ctx->gpr[9] = ctx->gpr[9] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[10] + 0x0, ctx->gpr[9]);\n"
     "        ctx->gpr[11] = vm_read32(ctx->gpr[25] + 0x4);\n"
     "        ctx->gpr[11] = ctx->gpr[11] + (int64_t)(-1);\n"
     "        vm_write32(ctx->gpr[25] + 0x4, ctx->gpr[11]);\n",
     "        pool_take(ctx, (uint32_t)ctx->gpr[29] + 4);\n"
     "        { const std::lock_guard<std::mutex> pool_count_lock(g_pool_refill); vm_write32(ctx->gpr[25] + 0x4, vm_read32(ctx->gpr[25] + 0x4) - 1); }\n"),
    # Not gated: the game's `echo` console command is a bare return in retail. The native menu pages added to
    # Twiddly Knobs (tools/make_menu_patch.py, src/menu_bridge.cpp) run `echo fp <verb> ...`; fp_menu_echo acts on
    # those and queues `sym set` replies, which are run through the console (func_001DE460, as the coopprompt patch
    # does) from guest memory the bridge owns (the console runs them later, so each needs its own text). Other echo lines do nothing, as before.
    ("menubridge", None, "ppu_recomp_068.cpp", "func_009413C0 (Cmd_echo)",
     "void func_009413C0(ppu_context* __restrict ctx) {\n        return;\n",
     "void func_009413C0(ppu_context* __restrict ctx) {\n"
     "        extern void fp_menu_echo(ppu_context*); extern int fp_menu_reply(ppu_context*, uint32_t*);\n"
     "        fp_menu_echo(ctx);\n"
     "        { const uint64_t keep_lr = ctx->lr, keep_r3 = ctx->gpr[3], keep_r4 = ctx->gpr[4], keep_r5 = ctx->gpr[5], keep_r6 = ctx->gpr[6];\n"
     "          uint32_t text = 0;\n"
     "          while (fp_menu_reply(ctx, &text)) {\n"
     "            ctx->gpr[3] = text;\n"
     "            { uint32_t tmp = vm_read32(ctx->gpr[2] + -0x42EC); float ftmp; memcpy(&ftmp, &tmp, 4); ctx->fpr[1] = ftmp; }\n"
     "            ctx->gpr[4] = keep_r4; ctx->gpr[5] = keep_r5; ctx->gpr[6] = keep_r6;\n"
     "            ctx->lr = 0x009413C4; func_001DE460(ctx); DRAIN_TRAMPOLINE(ctx);\n"
     "          }\n"
     "          ctx->lr = keep_lr; ctx->gpr[3] = keep_r3; ctx->gpr[4] = keep_r4; ctx->gpr[5] = keep_r5; ctx->gpr[6] = keep_r6; }\n"
     "        return;\n"),
]
NAMES = sorted({p[0]: p[1] for p in PATCHES if p[1] is not None}.items(), key=lambda kv: kv[1])
MACRO = '''
/* Runtime-selected patches, see tools/lift_patches.py. g_fp_patch is filled from FP_CHEATS by src/host.cpp. */
#ifdef __cplusplus
extern "C" unsigned char g_fp_patch[32];   /* C linkage: the MSVC ABI mangles variables too */
#else
extern unsigned char g_fp_patch[32];
#endif
#define FP_PATCH(n) (g_fp_patch[n])
#ifdef __cplusplus
extern "C" uint32_t g_fp_mute_rec;
extern "C" void fp_voice_game_mute(uint32_t record, int on);
extern "C" void fp_coop_prompt_filter(uint32_t cmd);
extern "C" int fp_console_inject(uint32_t buf, uint32_t cap);
extern "C" unsigned fp_ai_route_request_flags(uint32_t player, unsigned original);
extern "C" int fp_ai_route_hold(uint32_t player);
extern "C" unsigned fp_ai_ground_shortcut(ppu_context* ctx);
extern "C" unsigned fp_ai_graph_water_route(ppu_context* ctx);
extern "C" int fp_ai_route_flooded_target(ppu_context* ctx);
extern "C" int fp_ai_surface_combat(ppu_context* ctx);
#endif
'''
args = sys.argv[1:]
only = args.pop(args.index("--only") + 1) if "--only" in args else None
if only:
    args.remove("--only")
    if only not in {p[0] for p in PATCHES}:
        sys.exit(f"no patch named {only}")
lift = Path(args[0] if args else "private/lift/game").resolve()
header = lift / "ppu_recomp.h"
text = header.read_text()
anchor = "#ifndef PPU_NO_INLINE_LOADS\n"
if "FP_PATCH" not in text:
    header.write_text(text.replace(anchor, MACRO + anchor, 1))
elif "fp_voice_game_mute" not in text:
    header.write_text(text.replace(anchor, MACRO[MACRO.index("#ifdef __cplusplus\nextern \"C\" uint32_t"):] + anchor, 1))
elif "fp_coop_prompt_filter" not in text:
    header.write_text(text.replace(anchor, '#ifdef __cplusplus\nextern "C" void fp_coop_prompt_filter(uint32_t cmd);\nextern "C" int fp_console_inject(uint32_t buf, uint32_t cap);\n#endif\n' + anchor, 1))
elif "fp_console_inject" not in text:
    header.write_text(text.replace(anchor, '#ifdef __cplusplus\nextern "C" int fp_console_inject(uint32_t buf, uint32_t cap);\n#endif\n' + anchor, 1))
text=header.read_text()
if 'fp_ai_route_request_flags' not in text:
    header.write_text(text.replace(anchor,
        '#ifdef __cplusplus\nextern "C" unsigned fp_ai_route_request_flags(uint32_t, unsigned);\n'
        'extern "C" int fp_ai_route_hold(uint32_t);\nextern "C" unsigned fp_ai_ground_shortcut(ppu_context*);\n#endif\n'+anchor,1))
text=header.read_text()
if 'fp_ai_graph_water_route' not in text:
    header.write_text(text.replace(anchor,
        '#ifdef __cplusplus\nextern "C" unsigned fp_ai_graph_water_route(ppu_context*);\n#endif\n'+anchor,1))
text=header.read_text()
if 'fp_ai_route_flooded_target' not in text:
    header.write_text(text.replace(anchor,
        '#ifdef __cplusplus\nextern "C" int fp_ai_route_flooded_target(ppu_context*);\n#endif\n'+anchor,1))
text=header.read_text()
if 'fp_ai_surface_combat' not in text:
    header.write_text(text.replace(anchor,
        '#ifdef __cplusplus\nextern "C" int fp_ai_surface_combat(ppu_context*);\n#endif\n'+anchor,1))
done = 0
for name, bit, fname, where, old, new in PATCHES:
    if only and name != only:
        continue
    path = lift / fname
    src = path.read_text()
    if new in src:
        continue
    # lift_restrict.py leaves __restrict off some functions, and which ones differs between lifts.
    if src.count(old) == 0 and "(ppu_context* __restrict ctx)" in old:
        old, new = (t.replace("(ppu_context* __restrict ctx)", "(ppu_context* ctx)") for t in (old, new))
        if new in src:
            continue
    if name == "guestai" and "func_000272E8" in where:
        legacy = new.replace(
            "FP_PATCH(29) && vm_read8(0xD6F660) && !vm_read8(0xF01804 + 0x31)",
            "FP_PATCH(29) && vm_read8(0xD6F660)"
        ).replace(
            "b && e >= b && (e - b) % 4 == 0 && (e - b) / 4 <= 128 && i >= 0 && (uint32_t)i < (e - b) / 4",
            "b && i >= 0 && i < (int32_t)((e - b) >> 2)"
        ).replace(
            "vm_read8(p + 0x1549) && vm_read8(p + 0x154A) && !vm_read8(p + 0x154B)",
            "vm_read8(p + 0x1549)"
        )
        if src.count(legacy) == 1:
            path.write_text(src.replace(legacy, new, 1))
            done += 1
            continue
    if src.count(old) != 1:
        sys.exit(f"patch {name} ({where}): anchor found {src.count(old)} times in {fname}")
    path.write_text(src.replace(old, new, 1))
    done += 1
print(f"applied {done} patch(es); names: " + ", ".join(f"{n}={b}" for n, b in NAMES))
