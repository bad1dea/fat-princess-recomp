#!/usr/bin/env python3
"""Give the lifted functions C linkage. usage: lift_c_linkage.py <lift dir>   (idempotent)

The lifted units are C++, so every func_XXXXXXXX gets a mangled name, and the two C++ ABIs mangle differently: the
Itanium ABI (Linux, macOS, iOS, Android, PS5) writes _Z13func_002D5A00P11ppu_context, the Microsoft ABI (Windows,
clang-cl) ?func_002D5A00@@YAXPEAUppu_context@@@Z. A clang PGO profile names functions by that symbol, so one recorded on
Linux matched nothing on Windows. Declared extern "C" in ppu_recomp.h, every function is plain func_XXXXXXXX on every
platform (a definition takes the linkage of its earlier declaration), and one profile serves all clang builds."""
import sys
from pathlib import Path

d = Path(sys.argv[1]).resolve()
h = d / "ppu_recomp.h"
MARK = "/* fp: lifted functions with C linkage */"
text = h.read_text()
if MARK in text:
    print("lift_c_linkage: already patched")
    sys.exit(0)
lines = text.split("\n")
idx = [i for i, l in enumerate(lines) if l.startswith("void func_") and l.endswith("(ppu_context* ctx);")]
if not idx:
    sys.exit("lift_c_linkage: no function declarations found in ppu_recomp.h")
first, last = idx[0], idx[-1]
if last - first + 1 != len(idx):
    sys.exit("lift_c_linkage: the declarations are not one block; review the header layout")
lines.insert(last + 1, "#ifdef __cplusplus\n}\n#endif")
lines.insert(first, MARK + "\n#ifdef __cplusplus\nextern \"C\" {\n#endif")
h.write_text("\n".join(lines))
print(f"lift_c_linkage: {len(idx)} declarations")
