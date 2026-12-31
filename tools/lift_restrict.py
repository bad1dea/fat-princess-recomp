#!/usr/bin/env python3
"""Let the compiler keep guest registers in host registers. usage: lift_restrict.py <lift dir> [--unmark]   (idempotent)

Run after stack_fastpath.py and before lift_patches.py and lift_vm_cache.py. Two changes to the lifted PPU code:
  * the context parameter of every lifted function becomes __restrict. Functions that use a lwarx/stwcx. reservation
    are left alone: the runtime reads the reservation through another pointer, so the compiler may drop the write that
    makes it. arm64 builds and clang 22 on Windows then hung in the game's first atomic loop;
  * the inline memory accessors in ppu_recomp.h read vm_base through an accessor and use volatile accesses in place of
    __atomic builtins (same single aligned load or store, but they optimise better).
--unmark only takes __restrict off the reservation functions of a lift that was made before they were left alone.
"""
import re
import sys
from pathlib import Path

lift = Path(sys.argv[1]).resolve()
RESERVATION = re.compile(r'reserv|lwarx|ldarx|stwcx|stdcx')

if '--unmark' in sys.argv:
    MARKED = re.compile(r'^((?:extern "C" )?void func_\w+\(ppu_context\* )__restrict (ctx\) \{\n)(.*?)^\}', re.M | re.S)
    count = 0

    def unmark(m):
        global count
        if not RESERVATION.search(m[3]):
            return m[0]
        count += 1
        return m[0].replace('__restrict ', '', 1)

    for path in sorted(lift.glob('ppu_recomp_*.cpp')):
        src = path.read_text()
        out = MARKED.sub(unmark, src)
        if out != src:
            path.write_text(out)
    print(f'lift_restrict: __restrict taken off {count} functions with reservations')
    sys.exit()

header = lift / 'ppu_recomp.h'
text = header.read_text()


def swap(old, new):
    global text
    if text.count(old) != 1:
        sys.exit(f'lift_restrict: expected once in ppu_recomp.h, found {text.count(old)} times: {old[:70]}')
    text = text.replace(old, new)


if 'vm_base_c(' not in text:
    head, sep, body = text.partition('extern uint8_t* vm_base;\n')
    body, end, tail = body.partition('#ifndef PPU_NO_INLINE_LOADS\n')
    if not sep or not end:
        sys.exit('lift_restrict: unexpected ppu_recomp.h')
    body = re.sub(r'\bvm_base\b', 'vm_base_c()', body)
    text = head + sep + body + end + tail
    swap('__atomic_load_n((const T*)_p, __ATOMIC_RELAXED)', '(*(const volatile T*)_p)')
    swap('__atomic_store_n((T*)_p, _v, __ATOMIC_RELAXED)', '(*(volatile T*)_p = _v)')
    swap('__atomic_load_n(vm_base_c() + ea, __ATOMIC_RELAXED)', '(*(const volatile uint8_t*)(vm_base_c() + ea))')
    text = re.sub(r'__atomic_load_n\(\(const (uint\d+_t)\*\)(\(vm_base_c\(\) \+ ea\)), __ATOMIC_RELAXED\)', r'(*(const volatile \1*)\2)', text)
    text = re.sub(r'__atomic_load_n\(\(const (uint\d+_t)\*\)(\(vm_base_c\(\) \+ .+\)), __ATOMIC_RELAXED\)(\)+)$', r'(*(const volatile \1*)\2)\3', text, flags=re.M)
    text = re.sub(r'__atomic_store_n\(\((uint\d+_t)\*\)(\(vm_base_c\(\) \+ .+\)), (__builtin_bswap\d+\(.+\)), __ATOMIC_RELAXED\)$', r'(*(volatile \1*)\2 = \3)', text, flags=re.M)
    if '__atomic_' in text[text.index('extern uint8_t* vm_base;'):text.index('#ifndef PPU_NO_INLINE_LOADS')]:
        sys.exit('lift_restrict: an accessor in ppu_recomp.h was not converted')
    swap('extern uint8_t* vm_base;\n', '''extern uint8_t* vm_base;
#ifdef __cplusplus
}
#endif
/* vm_base never changes once guest code runs; see vm_inl_limit_c below for why it goes through a const accessor. */
__attribute__((const, noinline)) static uint8_t* vm_base_c(void) { return vm_base; }
#ifdef __cplusplus
extern "C" {
#endif
''')
    swap('static inline int vm_inl_ok(uint32_t ea, uint32_t n)\n', '''/* vm_base and the inline-load limits are fixed before any guest code runs. Read through const accessors so the
 * compiler loads them once per function: every guest store is a char* store that could alias a plain global, which
 * made each access reload vm_base and re-test four globals (~12 instructions per load). */
/* One past the last byte an inline access may touch, minus 0x10000 (0 while a read diagnostic is armed). */
__attribute__((const, noinline)) static uint64_t vm_inl_limit_c(void)
{
    const uint64_t end = (ppu_vm_size && ppu_vm_size < 0xE0000000u) ? ppu_vm_size : 0xE0000000u;
    return vm_inline_ok ? end - 0x10000u : 0;
}
__attribute__((const, noinline)) static uint32_t vm_ref_ea_c(void) { return ppu_hle_inject_base + 0x2008u; }
static inline int vm_inl_ok(uint32_t ea, uint32_t n)
''')
    swap('''    return __builtin_expect(vm_inline_ok, 1) && ea >= 0x10000u && ea < 0xE0000000u &&
           ea != ppu_hle_inject_base + 0x2008u &&
           (ppu_vm_size == 0 || (uint64_t)ea + n <= ppu_vm_size);
''', '''    /* the null page, the raw-SPU windows, the end of the mapping and the gcm ref-poll word go out of line */
    return __builtin_expect((uint64_t)(uint32_t)(ea - 0x10000u) + n <= vm_inl_limit_c() && ea != vm_ref_ea_c(), 1);
''')
    header.write_text(text)

FUNC = re.compile(r'^void (func_\w+)\(ppu_context\* ctx\) \{\n(.*?)^\}', re.M | re.S)
done = kept = 0


def one(m):
    global done, kept
    if RESERVATION.search(m[2]):
        kept += 1
        return m[0]
    done += 1
    return m[0].replace('(ppu_context* ctx) {', '(ppu_context* __restrict ctx) {', 1)


for path in sorted(lift.glob('ppu_recomp_*.cpp')):
    src = path.read_text()
    out = FUNC.sub(one, src)
    if out != src:
        path.write_text(out)
print(f'lift_restrict: {done} functions, {kept} with reservations left alone')
