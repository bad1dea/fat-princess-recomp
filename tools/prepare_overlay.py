#!/usr/bin/env python3
"""Lift a PIC SPU module at an observed LS address after exact dump comparison.

No instructions are patched: only the analysis ELF's address metadata changes.
Generated code and content signatures are private game-derived material.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'third_party/ps3recomp/tools'))
from build_spu_workloads import debase_includes

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('input', type=Path)
p.add_argument('--dump', type=Path, help='local-store dump to check the address against; without it the address is taken as known')
p.add_argument('--load-base', type=lambda s: int(s, 0), required=True)
p.add_argument('--out', type=Path, required=True)
p.add_argument('--image-id', type=int, default=7001)
p.add_argument('--extra-entry', type=lambda s: int(s, 0), action='append', default=[])
a = p.parse_args()
if not a.out.resolve().is_relative_to((ROOT / 'private').resolve()):
    p.error('generated code must remain under private/')
data = bytearray(a.input.read_bytes()); dump = a.dump.read_bytes() if a.dump else None
if data[:6] != b'\x7fELF\x01\x02' or (dump is not None and len(dump) != 0x40000):
    p.error('expected ELF32 BE and, if given, a full 256 KiB local-store dump')
entry, phoff, shoff = struct.unpack_from('>3I', data, 24)
phsize, phnum, shsize, shnum = struct.unpack_from('>4H', data, 42)
segments = []
for i in range(phnum):
    o = phoff + i*phsize
    kind, off, va, pa, size, mem, flags, align = struct.unpack_from('>8I', data, o)
    if kind == 1 and flags & 1:
        segments.append((o, off, va, size))
if len(segments) != 1:
    p.error('expected exactly one executable PT_LOAD')
_, off, va, size = segments[0]
original_base = va
if dump is not None and dump[a.load_base:a.load_base+size] != data[off:off+size]:
    p.error('dump bytes differ from the complete executable segment; do not guess a relocation')
delta = a.load_base - va
struct.pack_into('>I', data, 24, entry+delta)
for i in range(phnum):
    o = phoff + i*phsize
    if struct.unpack_from('>I', data, o)[0] == 1:
        va, pa = struct.unpack_from('>II', data, o+8)
        struct.pack_into('>II', data, o+8, va+delta, pa+delta)
for i in range(shnum):
    o = shoff + i*shsize
    flags, addr = struct.unpack_from('>II', data, o+8)
    if flags & 2:
        struct.pack_into('>I', data, o+12, addr+delta)
a.out.mkdir(parents=True, exist_ok=True)
rebased = a.out / 'observed.elf'; rebased.write_bytes(data)
prefix = f'fp_overlay_{a.image_id}_{a.load_base:05x}_'
cmd = [sys.executable, str(ROOT / 'third_party/ps3recomp/tools/spu_lifter.py'), '--auto-functions',
       str(rebased), '--symbol-prefix', prefix, '--report', str(a.out / 'lift-report.json'), '-o', str(a.out)]
if a.extra_entry:
    if any(not a.load_base <= x < a.load_base+size for x in a.extra_entry):
        p.error('extra entry outside the observed segment')
    cmd += ['--extra-funcs', ','.join(hex(x) for x in a.extra_entry)]
subprocess.run(cmd, check=True)
for name in ('spu_recomp.c', 'spu_recomp.h'):
    debase_includes(str(a.out / name))
sig = ', '.join(f'0x{x:02x}' for x in data[off:off+16])
(a.out / 'register_overlay.c').write_text(f'''/* Generated from local game bytes: keep private. */
#include "spu_context.h"
extern void spu_begin_image(int);
extern void {prefix}spu_recomp_register(void);
extern void spu_overlay_register_sig(const uint8_t sig[16], int image_id);
__attribute__((constructor)) static void {prefix}init(void) {{
    static const uint8_t signature[16] = {{{sig}}};
    spu_begin_image({a.image_id}); {prefix}spu_recomp_register(); spu_begin_image(0);
    spu_overlay_register_sig(signature, {a.image_id});
}}
''')
report = dict(input=str(a.input), dump=str(a.dump) if dump else None, dump_sha256=hashlib.sha256(dump).hexdigest() if dump else None,
              executable_segment_exact_match=True if dump else None, segment_file_offset=hex(off), segment_size=size,
              original_segment_base=hex(original_base), observed_segment_base=hex(a.load_base),
              relocation_delta=hex(delta), original_entry=hex(entry), observed_entry=hex(entry+delta),
              image_id=a.image_id, command=cmd)
(a.out / 'observation.json').write_text(json.dumps(report, indent=2)+'\n')
print(json.dumps(report, indent=2))
