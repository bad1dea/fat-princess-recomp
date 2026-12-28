# Fat Princess, native port

A native port of Fat Princess (PS3, PSN release) for Windows, Linux and macOS, with an iOS build. The game's code is
translated ahead of time into C++ and compiled into a normal program, so there is no emulator running. Graphics go
through Vulkan (Metal on Apple devices, through MoltenVK).

It is not affiliated with or endorsed by Sony or the game's developers. The project contains no game
files, art or firmware. `tools/lift_patches.py` quotes a few lines of translated code to find the places it changes, and
the tools use the publicly known PS3 package keys.

## Getting it running

There is no ready-made program to download, because a built one contains code translated from the game. The setup builds
it on your computer from your own copy. Keep the result to yourself.

1. Download "Source code (zip)" from the [releases page](https://github.com/bad1dea/fat-princess-recomp/releases) and
   unpack it somewhere with a short path, for example `C:\fatprincess`. You need about 8 GB free, plus several more for
   Visual Studio on Windows.
2. Make a folder called `import` in it and put your game's `.pkg` and `.rap` files there (see "What you need").
3. Windows: double-click `setup.bat`. Linux: run `bash setup.sh` in a terminal.

The setup asks before it installs the compilers it needs and whether to set up online play, then translates, compiles and starts the game. Compiling takes
a few minutes on a fast PC and half an hour or more on a slow one. If something is missing it says what; fix it and run
it again, finished steps are skipped.

The game ends up in the `play` folder. Start `fp_native` there from then on. For a Steam Deck, run the setup on another
Linux PC and copy the `play` folder over (not tried yet).

## What works

- Linux and Windows: the game plays offline and online, with up to four local players.
- macOS: builds, not tested yet, and the setup does not cover it.
- iPhone: runs on an iPhone 14 Pro at 30 frames per second in most scenes.
- Online play goes through our own server and needs a free account (see below).

## What you need

- Your own copy of the Fat Princess package for the US PSN release (title NPUA80139): the game `.pkg` and its
  licence `.rap`. If you own the optional expansion, its `.pkg` and `.rap` go in too. Other regions do not work.
- The package must be the complete version 2.0 (382,607,984 bytes). The older 1.x package (344,853,792 bytes) has a
  different executable and is refused.
- Keep the original name of each `.rap`; the program finds the licence by it. The content ids are
  `NPUA80139_00-FATPRINCESS00001` (game) and `NPUA80139_00-FATPRINCESSEXP01` (expansion).
- A graphics card with Vulkan support.

## Playing

- F1 opens the settings menu, F3 shows the frame rate.
- Arrow keys move, Enter is Start, Tab is Select, Z, X, A and S are the face buttons. Controllers work without setup.
- Settings are saved in `settings.ini` next to the program.

## Online play

Online play runs on our own server, not Sony's, and needs a free account. The setup asks "Set up online play?"; answer
`y` and it fills in the settings, so you can go straight to step 3. To do it by hand, or if you answered no:

1. Close the game. Open `settings.ini` in the `play` folder with a text editor (if it is not there, create it).
2. Set these lines. Change a line if it is already there, add it if not:

   ```
   online=ON
   server=play.srsly.cool:36100
   join_url=https://join.srsly.cool/join
   ```

3. Start the game and choose Play With Others. If you are not signed in, the account page opens:
   - Register / Reset opens <https://join.srsly.cool/join> in your browser. Pick a name and a password, enter your
     email address and click the link in the message we send. One account per email address.
   - Sign In With Code shows a QR code and a short code. Scan it, or open <https://join.srsly.cool/link> on any device,
     sign in there and approve. The game signs in by itself.

| Setting | What it is |
|---|---|
| `online` | `ON` or `OFF`. `OFF` never connects |
| `server` | the game server, as `host:port` |
| `join_url` | the page Register / Reset opens |
| `p2p_port` | the port for direct connections between players, 3658 unless you change it |

"Cannot reach the server" means the `server` line is missing or wrong, or port 36100 (TCP and UDP) is blocked on your
network. You can also change the address in the game: F1, then ONLINE.

Cheats and the debug tools are switched off while online play is on.

## Building by hand

What the setup does, step by step.

1. Install Python 3.9 or later and git, then:

   ```
   git clone https://github.com/bad1dea/fat-princess-recomp.git
   cd fat-princess-recomp
   python3 -m pip install capstone pycryptodome
   ```

2. Translate your copy (about a minute). The package must be version 2.0, see "What you need":

   ```
   python3 tools/build_lift.py --pkg GAME.pkg --rap UP9000-NPUA80139_00-FATPRINCESS00001.rap
   ```

3. Compile. On Linux (this is the list for Ubuntu 24.04; other systems have the same packages under similar names):

   ```
   sudo apt install cmake ninja-build clang llvm libsdl2-dev libvulkan-dev zlib1g-dev glslang-dev glslang-tools spirv-tools
   cmake -S . -B build/native -G Ninja -DCMAKE_BUILD_TYPE=Release -DFP_BUILD_GAME=ON -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DFP_DEBUG_MENU=OFF
   cmake --build build/native --target MyGameRecomp
   ```

   The program is `fp_native`; `find build -name fp_native` shows where. On Windows use `python` instead of `python3`
   above, install Visual Studio 2022 with "Desktop development with C++", and run
   `powershell -ExecutionPolicy Bypass -File tools\windows\build_vs.ps1`. The result is in
   `dist\fat-princess-windows-vs`.

4. Copy the program into a folder of its own and put the `.pkg` and `.rap` files in a folder called `import`
   next to it. The first start unpacks the game.

## If something goes wrong

The log is not kept by default. To keep it for a bug report, add `keep_log=ON` to `settings.ini`, run the game again
and send the `play.log` it leaves. After a crash the game also sends the end of the log to the server you were
connected to.

## Folders

| | |
|---|---|
| `import/` | the package and licence files you supplied |
| `game/` | the unpacked game, made on first start. It is your copy, do not share this folder |
| `elf/` | the game executable, decrypted on first start |
| `data/` | save data and the game's file system, made on first run |
| `shader-cache/` | compiled shaders, so later starts are smooth |
