#!/usr/bin/env python3
"""Translate your own copy of the game into the C++ sources the build needs (private/lift).

Usage: python3 tools/build_lift.py --pkg GAME.pkg --rap UP9000-NPUA80139_00-FATPRINCESS00001.rap

GAME.pkg is the US release (NPUA80139) at version 2.0: the complete 2.0 package, or the 2.0 update package. The older
1.x package holds a different executable and is refused. Both inputs are only read.

Needs Python 3.9+, git, `pip install capstone pycryptodome`, and an internet connection for two public repositories at
pinned commits: ps3recomp (the translator and runtime) and RPCS3 (its key_vault source file, for the format's keys).
Nothing from the game is downloaded. Everything written under private/ comes from your copy: do not share it.
"""
import argparse
import concurrent.futures
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK = ROOT / 'third_party/ps3recomp'
TOOLS = FRAMEWORK / 'tools'
PRIV = ROOT / 'private'
DONE = PRIV / 'lift'           # what the build reads; only there once every step has finished
LIFT = PRIV / 'lift.partial'

PS3RECOMP_URL = 'https://github.com/sp00nznet/ps3recomp.git'
PS3RECOMP_COMMIT = '39a36296511c445707adabcd312f0b740cfbd694'
VAULT_URL = 'https://raw.githubusercontent.com/RPCS3/rpcs3/bd179ffd2329f70de6949247aadfc2e7c9f621e1/rpcs3/Crypto/'
VAULT = {'key_vault.cpp': 'a2947ff6b681258c198552ec6344e16685e2df649018206daa3f41a0a1aadbd7',
         'key_vault.h': 'd5d0cede74c7900bb23ca8d60066194648ed4b976eaee60315c0bcbed7dc2aaf'}
CONTENT_ID = 'NPUA80139_00-FATPRINCESS00001'
ELF_SHA256 = '872e7c6d3428a12c82a20e92bc94698a6231e540ebe12d50018cda9e60450be7'
CODE_END = '0xa83f4c'   # end of the executable section of that ELF

# SPU modules the game copies to other local-store addresses at run time: image, address, extra entries, group id.
OVERLAYS = [
    ('aux_return', 'spu_0006_at_00ADBF00', '0x36600', ['0x36670'], 7001),
    ('mixer', 'spu_0005_at_00AD9D00', '0x36b80', ['0x36b90', '0x37a40'], 7001),
    ('third', 'spu_0002_at_00AD8500', '0x38b80', ['0x38b90', '0x38ed8'], 7001),
    ('bank2_36600', 'spu_0004_at_00AD9580', '0x36600', ['0x36670'], 7002),
    ('bank2_36b00', 'spu_0001_at_00AD7880', '0x36b00', ['0x36b70'], 7002),
    ('bank2_37500', 'spu_0003_at_00AD8E00', '0x37500', ['0x37850'], 7002),
]
# PhysX image: one function is only reached through a pointer, so its entry is given by hand.
PHYSX = 'spu_d6aef497b4199b83bccc79ed01d5ad05c273545c4c60a8536589364f5f60038a'


def remove(path):
    def writable(func, p, _):   # git marks its object files read-only, which Windows refuses to delete
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if path.exists():
        shutil.rmtree(path, onerror=writable)


def run(name, *cmd):
    log = PRIV / 'log' / (name + '.log')
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('w') as f:
        code = subprocess.run([str(c) for c in cmd], cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                              env=dict(os.environ, PYTHONUTF8='1')).returncode
    if code:
        sys.exit(f'{name} failed; end of {log}:\n' + '\n'.join(log.read_text(errors="replace").splitlines()[-15:]))
    print('  ' + name, flush=True)


def py(name, script, *args):
    run(name, sys.executable, script, *args)


def framework():
    if FRAMEWORK.exists():
        print('  ps3recomp already in third_party/, left as it is')
        return
    FRAMEWORK.parent.mkdir(exist_ok=True)
    tmp = FRAMEWORK.with_name('ps3recomp.partial')
    remove(tmp)   # left over from an interrupted run
    git = ['git', '-C', str(tmp), '-c', 'core.autocrlf=false']
    subprocess.run(['git', '-c', 'core.autocrlf=false', 'clone', '-q', PS3RECOMP_URL, str(tmp)], check=True)
    subprocess.run(git + ['checkout', '-q', PS3RECOMP_COMMIT], check=True)
    # The patch list and its order live in the CI step, so there is one copy of them.
    action = (ROOT / '.github/actions/prepare/action.yml').read_text()
    patches = re.findall(r'git apply \S+ \.\./\.\./(patches/\S+\.diff)', action)
    if not patches:
        sys.exit('no framework patches found in .github/actions/prepare/action.yml')
    for p in patches:
        subprocess.run(git + ['apply', '--whitespace=nowarn', str(ROOT / p)], check=True)
    tmp.rename(FRAMEWORK)
    print(f'  ps3recomp with {len(patches)} patches')


def vault():
    for name, want in VAULT.items():
        dst = PRIV / ('rpcs3-' + name)
        if not dst.exists():
            with urllib.request.urlopen(VAULT_URL + name, timeout=60) as r:
                data = r.read()
            if hashlib.sha256(data).hexdigest() != want:
                sys.exit(f'{name}: downloaded file does not have the expected hash')
            dst.write_bytes(data)
        elif hashlib.sha256(dst.read_bytes()).hexdigest() != want:
            sys.exit(f'{dst} is not the expected version: delete it and start again.')


def executable(pkg, rap):
    if CONTENT_ID.encode() not in pkg.open('rb').read(4096):
        sys.exit(f'{pkg.name} is not the US release (content id {CONTENT_ID}).')
    if rap.stat().st_size != 16:
        sys.exit(f'{rap.name}: a .rap file is exactly 16 bytes.')
    work = PRIV / 'work'
    remove(work)
    (work / 'raps').mkdir(parents=True)
    shutil.copyfile(rap, work / 'raps' / f'UP9000-{CONTENT_ID}.rap')
    py('unpack', TOOLS / 'pkg_extract.py', pkg, work / 'pkg')
    selfs = list((work / 'pkg').rglob('GAME.self'))
    if len(selfs) != 1:
        sys.exit('GAME.self not found in the package. You need version 2.0; the 1.x package does not work.')
    elf = work / 'game.elf'
    py('decrypt', ROOT / 'tools/decrypt_self.py', selfs[0], elf, '--rap-dir', work / 'raps')
    if hashlib.sha256(elf.read_bytes()).hexdigest() != ELF_SHA256:
        sys.exit('This is a different version of the game. You need the US release at version 2.0.')
    return work, elf


def translate(work, elf, jobs):
    game, spu = LIFT / 'game', LIFT / 'spu'
    an = work / 'analysis'
    py('analyse', TOOLS / 'ppu_loader.py', elf, '-o', an)
    py('spu-images', TOOLS / 'extract_spu_images.py', elf, '-o', work / 'spu')
    remove(LIFT)
    LIFT.mkdir(parents=True)

    def ppu():
        py('ppu', TOOLS / 'ppu_lifter.py', elf, '--functions', an / 'game.functions.json', '--hle-stubs',
           an / 'game.imports.json', '--code-end', CODE_END, '--output', game, '--jobs', jobs, '--chunk-lines', 40000)

    def spu_all():
        spu.mkdir()
        py('spu', TOOLS / 'build_spu_workloads.py', '--input', elf, '--lifted', spu, '--out', spu / 'spu_workloads.c',
           '--constructor')
        d = spu / PHYSX
        py('spu-physx', TOOLS / 'spu_lifter.py', work / 'spu/spu_0017_at_00B8C200.elf', '--offset', '0x100', '--base',
           '0x3000', '--length', '0x1d9b0', '--functions', d / 'functions.json', '--symbol-prefix', PHYSX + '_',
           '--extra-funcs', '0x17ac8', '-o', d)
        sys.path.insert(0, str(TOOLS))
        from build_spu_workloads import debase_includes
        for name in ('spu_recomp.c', 'spu_recomp.h'):
            debase_includes(str(d / name))

    def overlays():
        for name, image, base, entries, group in OVERLAYS:
            extra = [x for e in entries for x in ('--extra-entry', e)]
            py('overlay-' + name, ROOT / 'tools/prepare_overlay.py', work / 'spu' / (image + '.elf'), '--load-base', base,
               '--image-id', group, '--out', LIFT / 'overlays' / name, *extra)

    with concurrent.futures.ThreadPoolExecutor() as pool:
        for f in [pool.submit(t) for t in (ppu, spu_all, overlays)]:
            f.result()

    # Order matters: the later passes match text the earlier ones write.
    py('stack-access', ROOT / 'tools/stack_fastpath.py', game, '--no-backup')
    py('restrict', ROOT / 'tools/lift_restrict.py', game)
    py('game-patches', ROOT / 'tools/lift_patches.py', game)
    py('memory-access', ROOT / 'tools/lift_vm_cache.py', game)
    py('menu-bridge', ROOT / 'tools/apply_menu_bridge.py', LIFT)
    py('c-linkage', ROOT / 'tools/lift_c_linkage.py', game)
    py('importer-keys', ROOT / 'tools/make_keys_inc.py', LIFT / 'fp_keys.inc')
    LIFT.rename(DONE)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--pkg', type=Path)
    p.add_argument('--rap', type=Path)
    p.add_argument('--fetch-only', action='store_true', help='only fetch the tools; needs no game files')
    p.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 1))
    a = p.parse_args()
    if not a.fetch_only and not (a.pkg and a.rap):
        p.error('--pkg and --rap are needed')
    for f in (a.pkg, a.rap):
        if f and not f.is_file():
            p.error(f'{f} not found')
    try:
        import capstone, Crypto.Cipher.AES  # noqa: F401
    except ImportError as e:
        sys.exit(f'{e}. Run: {sys.executable} -m pip install capstone pycryptodome')
    if DONE.exists() and not a.fetch_only:
        sys.exit(f'{DONE} already exists. Move or delete it to translate again.')
    PRIV.mkdir(exist_ok=True)
    print('Getting the tools')
    framework()
    vault()
    if a.fetch_only:
        return
    print('Reading your copy')
    work, elf = executable(a.pkg.resolve(), a.rap.resolve())
    print('Translating (about a minute)')
    translate(work, elf, a.jobs)
    shutil.rmtree(work)
    print(f'Done: {DONE}\nNext: the build commands for your system in README.md')


if __name__ == '__main__':
    main()
