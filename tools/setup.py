#!/usr/bin/env python3
"""Build Fat Princess from your own copy and start it. Run setup.sh (Linux) or setup.bat (Windows), which call this.

Put the game's .pkg and .rap files in the import folder first. Every step that is already done is skipped, so after a
failure you can fix the cause and run it again.

  --check      only check the tools and fetch the framework; needs no game files
  --no-start   build, but do not start the game
  --online     fill in the online settings without asking; --no-online leaves them alone
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / 'import'
PLAY = ROOT / 'play'
LIFT = ROOT / 'private/lift'
VENV = ROOT / 'build/venv'
WINDOWS = os.name == 'nt'
EXE = 'fp_native.exe' if WINDOWS else 'fp_native'
GAME = 'NPUA80139_00-FATPRINCESS00001'
EXPANSION = 'NPUA80139_00-FATPRINCESSEXP01'
FULL_SIZE = 382607984
ONLINE = {'online': 'ON', 'server': 'play.srsly.cool:36100', 'join_url': 'https://join.srsly.cool/join'}


def step(text):
    print(f'\n== {text}', flush=True)


def stop(text):
    sys.exit(f'\nSTOPPED: {text}')


def run(what, *cmd):
    env = dict(os.environ, PYTHONUTF8='1')
    if subprocess.run([str(c) for c in cmd], cwd=ROOT, env=env).returncode:
        stop(f'{what} failed. The reason is in the lines above. Fix it and run the setup again; finished steps are skipped.')


def content_id(pkg):
    with pkg.open('rb') as f:
        head = f.read(0x60)
    return head[0x30:0x60].split(b'\0')[0].decode('ascii', 'replace') if head[:4] == b'\x7fPKG' else ''


def find_files():
    """The game's package and licence from import/, plus the expansion's when they are there."""
    IMPORT.mkdir(exist_ok=True)
    files = [f for f in sorted(IMPORT.iterdir()) if f.is_file()]
    pkgs = [(f, content_id(f)) for f in files if f.suffix.lower() == '.pkg']
    raps = {f.stem.split('-', 1)[-1].upper(): f for f in files if f.suffix.lower() == '.rap'}
    where = f'\n\nFolder: {IMPORT}\nThe README lists the exact files under "What you need".'
    base = [f for f, cid in pkgs if cid.endswith(GAME)]
    full = [f for f in base if f.stat().st_size == FULL_SIZE]
    if not base:
        other = ', '.join(f'{f.name} ({cid or "not a PS3 package"})' for f, cid in pkgs)
        stop('Your copy of the game is not in the import folder: put the US release .pkg (NPUA80139) there.'
             + (f'\nFound only: {other}' if other else '') + where)
    if not full:
        stop(f'{base[0].name} is not the complete version 2.0 package ({FULL_SIZE:,} bytes; this one has '
             f'{base[0].stat().st_size:,}).' + where)
    if GAME not in raps:
        stop(f'The licence file is missing: UP9000-{GAME}.rap. Keep its original name.' + where)
    use = [full[0], raps[GAME]]
    expansion = [f for f, cid in pkgs if cid.endswith(EXPANSION)]
    if expansion and EXPANSION in raps:
        use += [expansion[0], raps[EXPANSION]]
    elif expansion:
        print(f'  The expansion is left out: UP9000-{EXPANSION}.rap is missing.')
    for f in use:
        print(f'  {f.name}')
    return use


def python_env():
    py = VENV / ('Scripts/python.exe' if WINDOWS else 'bin/python3')
    if not py.exists():
        shutil.rmtree(VENV, ignore_errors=True)
        venv.create(VENV, with_pip=True)
    if subprocess.run([str(py), '-c', 'import capstone, Crypto.Cipher.AES'], stderr=subprocess.DEVNULL).returncode:
        run('Installing the Python packages', py, '-m', 'pip', 'install', '-q', '--disable-pip-version-check',
            'capstone', 'pycryptodome')
    return py


def jobs():
    n = os.cpu_count() or 1
    try:   # about 1 GB per compile job, so a machine with little memory does not run out
        n = min(n, max(1, os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') >> 30))
    except (AttributeError, ValueError, OSError):
        pass
    return n


def compile_game():
    if WINDOWS:
        run('Compiling', 'powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ROOT / 'tools/windows/build_vs.ps1')
        found = list((ROOT / 'dist').glob('fat-princess-windows*-vs/' + EXE))
    else:
        out = ROOT / 'build/native'
        run('Configuring', 'cmake', '-S', ROOT, '-B', out, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', '-DFP_BUILD_GAME=ON',
            '-DCMAKE_C_COMPILER=clang', '-DCMAKE_CXX_COMPILER=clang++', '-DFP_DEBUG_MENU=OFF')
        run('Compiling', 'cmake', '--build', out, '--target', 'MyGameRecomp', '-j', jobs())
        found = [f for f in out.rglob(EXE) if f.is_file()]
    if not found:
        stop(f'The compiler finished but {EXE} was not found.')
    return max(found, key=lambda f: f.stat().st_mtime)


def same(a, b):
    def digest(p):
        h = hashlib.sha256()
        with p.open('rb') as f:
            while block := f.read(1 << 20):
                h.update(block)
        return h.digest()
    return b.is_file() and a.stat().st_size == b.stat().st_size and digest(a) == digest(b)


def install(program, files):
    (PLAY / 'import').mkdir(parents=True, exist_ok=True)
    shutil.copy2(program, PLAY / EXE)
    if not (PLAY / 'elf/retail-game-verified.elf').exists():   # not set up by the game yet
        for f in files:
            if not same(f, PLAY / 'import' / f.name):
                shutil.copy2(f, PLAY / 'import' / f.name)


def read_settings():
    path = PLAY / 'settings.ini'
    return path.read_text(encoding='utf-8', errors='surrogateescape').splitlines() if path.is_file() else []


def want_online(choice):
    """Whether to fill in the online settings. A server that is already set is never replaced."""
    if any(line.startswith('server=') and line[7:].strip() for line in read_settings()):
        print('  Online play: a server is already set in settings.ini, left as it is.')
        return False
    if choice is not None:
        return choice
    if not sys.stdin.isatty():
        return False
    print(f'\nOnline play uses the server {ONLINE["server"]} and needs a free account, which you make in the game.')
    try:
        return input('Set up online play? [y/N] ').strip().lower() in ('y', 'yes')
    except EOFError:
        return False


def write_online():
    lines = [line for line in read_settings() if line.split('=', 1)[0] not in ONLINE]
    lines += [f'{key}={value}' for key, value in ONLINE.items()]
    new = PLAY / 'settings.ini.new'
    new.write_text('\n'.join(lines) + '\n', encoding='utf-8', errors='surrogateescape')
    new.replace(PLAY / 'settings.ini')
    print('  Online play is set up: choose Play With Others in the game to register or sign in.')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--check', action='store_true')
    p.add_argument('--no-start', action='store_true')
    p.add_argument('--online', action=argparse.BooleanOptionalAction)
    a = p.parse_args()
    if sys.version_info < (3, 9):
        stop('Python 3.9 or later is needed.')
    if a.check:
        step('Checking the tools')
        run('Fetching the framework', python_env(), ROOT / 'tools/build_lift.py', '--fetch-only')
        print('\nThe tools are ready.')
        return
    step('Looking for your copy of the game')
    files = find_files()
    online = want_online(a.online)   # asked now, so the long part runs unattended
    if shutil.disk_usage(ROOT).free < 8 << 30:
        stop('Not enough disk space: about 8 GB is needed while building.')
    step('Translating the game (about a minute)')
    if LIFT.exists():
        print('  already done')
    else:
        run('Translating', python_env(), ROOT / 'tools/build_lift.py', '--pkg', files[0], '--rap', files[1])
    step('Compiling (a few minutes on a fast PC, half an hour or more on a slow one)')
    program = compile_game()
    step('Installing')
    install(program, files)
    if online:
        write_online()
    print(f'  {PLAY / EXE}\n\nDone. To play again later, start {PLAY / EXE}')
    if not a.no_start:
        step('Starting the game (the first start unpacks it, which takes a few seconds)')
        subprocess.Popen([str(PLAY / EXE)], cwd=PLAY)


if __name__ == '__main__':
    main()
