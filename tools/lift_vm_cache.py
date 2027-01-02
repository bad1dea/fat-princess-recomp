#!/usr/bin/env python3
"""Make the lifted code's guest-memory accessors cheap. usage: lift_vm_cache.py <lift dir>   (idempotent)"""
import sys
from pathlib import Path
header = Path(sys.argv[1]).resolve() / "ppu_recomp.h"
# The lifted code reads vm_base, its inline-access limit and the gcm ref-poll word on every guest load and store. They never change
# once guest code runs, so: the ref-poll word is a constant (ppu_hle_inject_base keeps its initial 0x20000000; src/patches.cpp checks
# it at startup), and the base and limit are const-qualified globals that src/vm_cache.cpp fills in before the first guest
# instruction. Declared const here, the compiler may keep them in registers across guest stores, with no out-of-line calls.
text = header.read_text()
VM_OLD = [
 "__attribute__((const, noinline)) static uint8_t* vm_base_c(void) { return vm_base; }",
 "__attribute__((const, noinline)) static uint32_t vm_ref_ea_c(void) { return ppu_hle_inject_base + 0x2008u; }",
]
LIM_START = "__attribute__((const, noinline)) static uint64_t vm_inl_limit_c(void)\n{"
if VM_OLD[0] in text and LIM_START in text:
    text = text.replace(VM_OLD[0], '#ifdef __cplusplus\nextern "C" {\n#endif\nextern uint8_t* const g_fp_vm_base; extern const uint64_t g_fp_inl_limit;\n#ifdef __cplusplus\n}\n#endif\n'
                        'static inline uint8_t* vm_base_c(void) { return g_fp_vm_base; }', 1)
    i = text.index(LIM_START); j = text.index("\n}\n", i) + 3
    text = text[:i] + "static inline uint64_t vm_inl_limit_c(void) { return g_fp_inl_limit; }\n" + text[j:]
    text = text.replace(VM_OLD[1], "static inline uint32_t vm_ref_ea_c(void) { return 0x20002008u; }", 1)
    header.write_text(text)
# Loads without the range and alignment tests. Everything those sent out of line reads the same guest memory there; only the gcm
# ref-poll word needs the call (reading it moves the fence on). The rest was for diagnostics that watch reads and for raw SPU
# mailboxes, which this game does not use: -DFP_LOAD_CHECKS brings the tests back. An unaligned type compiles to the same single
# load on x86 and ARM, so an aligned access is still one atomic read, as on Cell.
LOADS = "/* fp: loads without checks */"
text = header.read_text()
if LOADS not in text and "static inline uint8_t vm_read8_inl(uint64_t a)" in text:
    i = text.index("static inline uint8_t vm_read8_inl(uint64_t a)")
    j = text.index("\n}\n", text.index("static inline uint64_t vm_read64_inl(uint64_t a)")) + 3
    new = LOADS + "\n" + """typedef uint16_t __attribute__((aligned(1))) fp_u16u; typedef uint32_t __attribute__((aligned(1))) fp_u32u; typedef uint64_t __attribute__((aligned(1))) fp_u64u;
static inline uint8_t vm_read8_inl(uint64_t a) { return *(const volatile uint8_t*)(vm_base_c() + (uint32_t)a); }
static inline uint16_t vm_read16_inl(uint64_t a) { return __builtin_bswap16(*(const volatile fp_u16u*)(vm_base_c() + (uint32_t)a)); }
static inline uint32_t vm_read32_inl(uint64_t a)
{
    if (__builtin_expect((uint32_t)a == vm_ref_ea_c(), 0)) return vm_read32(a);
    return __builtin_bswap32(*(const volatile fp_u32u*)(vm_base_c() + (uint32_t)a));
}
static inline uint64_t vm_read64_inl(uint64_t a) { return __builtin_bswap64(*(const volatile fp_u64u*)(vm_base_c() + (uint32_t)a)); }
"""
    text = text[:i] + "#ifdef FP_LOAD_CHECKS\n" + text[i:j] + "#else\n" + new + "#endif\n" + text[j:]
    header.write_text(text)
print("lift_vm_cache:", "patched" if "g_fp_vm_base" in header.read_text() else "NOT patched")
