#!/usr/bin/env python3
"""Rewrite stack-frame accesses in the lifted PPU sources into direct loads and stores.

Every lifted function saves and restores its callee-saved registers through vm_write64/vm_read64
on r1-relative addresses (391,660 of the 393,853 64-bit stores in the Fat Princess lift), and each
one was a call with address, null-page, SPU reservation and watch checks. A stack slot needs none
of those, so `vm_write64(ctx->gpr[1] + off, v)` becomes VM_STK_ST64(ctx, off, v) (and the 32-bit
stores, and the loads), which compile to a byte-swapped mov.

Usage: stack_fastpath.py LIFT_DIR [--no-backup]     (default private/lift/game; idempotent)
Keeps a one-time backup in LIFT_DIR/../game-orig.tar.zst. The VM_STK_* macros live in ppu_recomp.h;
the script adds them when missing. PPU_WWATCH/PPU_WVAL do not see these accesses.
"""
import re, subprocess, sys
from pathlib import Path

lift = Path(sys.argv[1] if len(sys.argv) > 1 else 'private/lift/game').resolve()
backup = lift.parent / (lift.name + '-orig.tar.zst')
if '--no-backup' not in sys.argv and not backup.exists():
    subprocess.run(['tar', '--zstd', '-cf', str(backup), '-C', str(lift.parent), lift.name], check=True)

MACROS = '''
/* Stack-frame accesses, rewritten from the vm_write and vm_read calls by tools/stack_fastpath.py: r1-relative slots are
 * ordinary mapped memory, so no null-page, raw-SPU, reservation or watch checks. */
#define VM_STK_EA(ctx, off) ((uint32_t)((ctx)->gpr[1] + (int64_t)(off)))
#define VM_STK_ST64(ctx, off, v) __atomic_store_n((uint64_t*)(vm_base + VM_STK_EA(ctx, off)), __builtin_bswap64((uint64_t)(v)), __ATOMIC_RELAXED)
#define VM_STK_ST32(ctx, off, v) __atomic_store_n((uint32_t*)(vm_base + VM_STK_EA(ctx, off)), __builtin_bswap32((uint32_t)(v)), __ATOMIC_RELAXED)
#define VM_STK_LD64(ctx, off) ((uint64_t)__builtin_bswap64(__atomic_load_n((const uint64_t*)(vm_base + VM_STK_EA(ctx, off)), __ATOMIC_RELAXED)))
#define VM_STK_LD32(ctx, off) ((uint32_t)__builtin_bswap32(__atomic_load_n((const uint32_t*)(vm_base + VM_STK_EA(ctx, off)), __ATOMIC_RELAXED)))
#define VM_STKR_ST64(sp, off, v) __atomic_store_n((uint64_t*)(vm_base + (uint32_t)((sp) + (int64_t)(off))), __builtin_bswap64((uint64_t)(v)), __ATOMIC_RELAXED)
#define VM_STKR_ST32(sp, off, v) __atomic_store_n((uint32_t*)(vm_base + (uint32_t)((sp) + (int64_t)(off))), __builtin_bswap32((uint32_t)(v)), __ATOMIC_RELAXED)
#define VM_STKR_LD64(sp, off) ((uint64_t)__builtin_bswap64(__atomic_load_n((const uint64_t*)(vm_base + (uint32_t)((sp) + (int64_t)(off))), __ATOMIC_RELAXED)))
#define VM_STKR_LD32(sp, off) ((uint32_t)__builtin_bswap32(__atomic_load_n((const uint32_t*)(vm_base + (uint32_t)((sp) + (int64_t)(off))), __ATOMIC_RELAXED)))
'''
header = lift / 'ppu_recomp.h'
text = header.read_text()
if 'VM_STK_ST64' not in text:
    anchor = '#ifndef PPU_NO_INLINE_LOADS\n'
    assert anchor in text, 'unexpected ppu_recomp.h'
    header.write_text(text.replace(anchor, MACROS + anchor, 1))
elif 'VM_STKR_ST64' not in text:
    anchor = '#ifndef PPU_NO_INLINE_LOADS\n'
    header.write_text(text.replace(anchor, MACROS[MACROS.index('#define VM_STKR_ST64'):] + anchor, 1))

OFF = r'(-?0x[0-9A-Fa-f]+|-?\d+)'
rules = [
    (re.compile(r'vm_write64\(ctx->gpr\[1\] \+ ' + OFF + r', (.+?)\);'), r'VM_STK_ST64(ctx, \1, \2);'),
    (re.compile(r'vm_write32\(ctx->gpr\[1\] \+ ' + OFF + r', (.+?)\);'), r'VM_STK_ST32(ctx, \1, \2);'),
    (re.compile(r'= vm_read64\(ctx->gpr\[1\] \+ ' + OFF + r'\);'), r'= VM_STK_LD64(ctx, \1);'),
    (re.compile(r'= vm_read32\(ctx->gpr\[1\] \+ ' + OFF + r'\);'), r'= VM_STK_LD32(ctx, \1);'),
]
total = [0] * len(rules)
for path in sorted(lift.glob('ppu_recomp_*.cpp')):
    src = path.read_text()
    out = src
    for i, (rx, repl) in enumerate(rules):
        out, n = rx.subn(repl, out)
        total[i] += n
    if out != src:
        path.write_text(out)
print('rewrote st64=%d st32=%d ld64=%d ld32=%d' % tuple(total))
