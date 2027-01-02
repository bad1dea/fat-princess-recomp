// PS5 start-up: what desktop_launch.cpp does on a PC, for a title on the console.
//
// The game folder is /data/fatprincess (the title folder /app0 is read-only): game/, elf/retail-game-verified.elf and
// firmware/ go there over FTP, as on the other platforms. Standard error and output go to klog. The title never calls
// exit(): the link wraps exit() into the shell's close (catchReturnFromMain in ps5_platform.c).
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <sys/stat.h>
#include <unistd.h>

#include "ps5_platform.h"
#include <ps5platform/fp.h>

extern "C" void catchReturnFromMain(int status);
extern "C" void fp_settings_startup(void);
extern "C" void fp_apply_script_patches(void);
extern "C" void fp_desktop_prepare(int* argc, char*** argv);
#ifdef FP_DEBUG_MENU
#include "ps5_profile.h"
#endif

namespace {
const char* const kDir = "/data/fatprincess";

void put(const char* key, const std::string& value) { setenv(key, value.c_str(), 0); }

bool is_file(const std::string& p) { struct stat st; return stat(p.c_str(), &st) == 0 && S_ISREG(st.st_mode); }
bool is_dir(const std::string& p) { struct stat st; return stat(p.c_str(), &st) == 0 && S_ISDIR(st.st_mode); }
void make_dir(const std::string& p) { if (mkdir(p.c_str(), 0777) != 0 && errno != EEXIST) say("mkdir %s: %s", p.c_str(), strerror(errno)); }


[[noreturn]] void stop(const std::string& text) {
    say("%s", text.c_str());
    catchReturnFromMain(1);
    for (;;) pause();
}
}  // namespace

// The linker sends every exit() here (--wrap=exit): a title that exits is reported as a crash.
extern "C" [[noreturn]] void __wrap_exit(int status) {
    catchReturnFromMain(status);
    for (;;) pause();
}

// The game's pads: scePad through ps5_platform.c. Player 0's call reads every player's samples.
extern "C" int fp_ps5_pad_read(int player, unsigned* buttons, unsigned char axes[6]) {
    static bool opened = false;
    if (!opened) { opened = true; say("pad: open %d", pad_open() ? 1 : 0); }
    if (player == 0) { struct pad p; pad_poll(&p); }
    struct pad_reading r;
    if (!pad_player_raw(player, &r)) return 0;
    *buttons = r.buttons & ~PAD_INTERCEPTED;
    axes[0] = r.left_x; axes[1] = r.left_y; axes[2] = r.right_x; axes[3] = r.right_y; axes[4] = r.l2; axes[5] = r.r2;
    return 1;
}

extern "C" void fp_restart_game(void) {
    say("restart asked: not supported on the PS5 yet; the change applies at the next start");
}

extern "C" void fp_desktop_prepare(int* argc, char*** argv) {
    // A title starts flush-to-zero / denormals-are-zero (MXCSR 0x9fe0); the PS3's PPU and every PC keep denormals.
    // Threads inherit their creator's state, and this runs before the game starts any.
    ps5_fp_ieee();
    platform_init("FatPrincess");
    dup2(2, 1);   // printf too
    setvbuf(stdout, nullptr, _IOLBF, 0);
    const std::string d = kDir;
    say("game folder %s", kDir);
    make_dir(d);
    // /data takes no symbolic links: the game folder lives where the PS3 path points (dev_hdd0/game/NPUA80139).
    // A game/ uploaded next to elf/ (the desktop layout) is moved there once.
    const std::string game = d + "/data/dev_hdd0/game/NPUA80139";
    make_dir(d + "/data");
    make_dir(d + "/data/dev_hdd0");
    make_dir(d + "/data/dev_hdd0/game");
    make_dir(d + "/firmware");
    make_dir(d + "/shader-cache");
    if (!is_dir(game) && is_dir(d + "/game")) {
        const int r = rename((d + "/game").c_str(), game.c_str());
        say("moved game/ to %s: %s", game.c_str(), r == 0 ? "ok" : strerror(errno));
    }
    for (const std::string& f : {game + "/PARAM.SFO", game + "/USRDIR/GAME.self", d + "/elf/retail-game-verified.elf"})
        if (!is_file(f)) stop("missing " + f + ": copy the game files there over FTP");
    put("PS3_VFS_ROOT", d + "/data");
    put("PS3_HDD0_ROOT", d + "/data/dev_hdd0");
    put("PS3_NET_SOCKETS", "1");
    put("SPURS_SYNTHETIC_CHAIN_EVENTS", "0");
    put("GCM_PRESENT_BARRIER", "1");
    put("GCM_SEMA_ACQUIRE", "0");
    put("SPU_MFC_LOOKUP_CACHE", "1");
    put("RSX_RENDERPASS_BATCH", "1");
    put("RSX_DRAW_BATCH", "1");
    put("PS3_VERBOSE", "0");
    put("FP_SHADER_CACHE_DIR", d + "/shader-cache");
    put("FP_STATS", "0");
    put("PS3_DEV_FLASH", d + "/firmware");
    put("PS3_BOOT_PATH", "/dev_hdd0/game/NPUA80139/USRDIR/GAME.self");
    put("PS3_TITLE", "Fat Princess - Native");
    put("PS3RECOMP_VK_WINDOW", "1");
    put("PS3RECOMP_VK_GUEST_PROGRAMS", "1");
    put("AUDIO_RATE", "1");
    put("FP_GAME_DIR", game + "/USRDIR");
    put("FP_CONFIG", d + "/settings.ini");
    put("PS3_NO_GUEST_PTR_TRAP", "1");   // reserves the low 4 GB of address space: not on the console
#ifdef FP_DEBUG_MENU
    // Extra settings for tests (dev builds only): env.txt in the game folder, one KEY=VALUE per line (these win).
    if (FILE* f = std::fopen((d + "/env.txt").c_str(), "r")) {
        char line[512];
        while (std::fgets(line, sizeof line, f)) {
            line[strcspn(line, "\r\n")] = 0;
            char* eq = std::strchr(line, '=');
            if (line[0] == '#' || !eq) continue;
            *eq = 0;
            setenv(line, eq + 1, 1);
            say("env %s=%s", line, eq + 1);
        }
        std::fclose(f);
    }
    ps5_profile::start();   // FP_LOG_FILE, FP_PROF
#endif
    // The constructors that load settings and build addons/patch.qrk (Fat Options, script patches) ran before this,
    // with no game folder known. Run them again now, as the iOS launcher does.
    fp_settings_startup();
    fp_apply_script_patches();
    if (*argc < 2) {
        static std::string elf = d + "/elf/retail-game-verified.elf";
        static char arg0[] = "/app0/eboot.bin";
        static char* args[3] = {arg0, elf.data(), nullptr};
        *argc = 2;
        *argv = args;
    }
}

// libc functions the console's libc does not export, bound by the link (--defsym NAME=fp_ps5_NAME in tools/ps5_link.sh;
// a title that defined libc's own names would export them, which the eboot converter refuses).
#include <ctime>
extern "C" void* fp_ps5_sbrk(intptr_t increment) {   // only read for the program break (the guest-pointer trap, off here)
    if (increment) { errno = ENOMEM; return reinterpret_cast<void*>(-1); }
    static char marker;
    return &marker;
}
extern "C" time_t fp_ps5_timegm(struct tm* tm) {   // days from the civil date, UTC (Howard Hinnant's algorithm)
    long long y = tm->tm_year + 1900LL, m = tm->tm_mon + 1;
    y -= m <= 2;
    const long long era = (y >= 0 ? y : y - 399) / 400, yoe = y - era * 400;
    const long long doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + tm->tm_mday - 1;
    const long long days = era * 146097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719468;
    return static_cast<time_t>(days * 86400 + tm->tm_hour * 3600 + tm->tm_min * 60 + tm->tm_sec);
}
extern "C" FILE* fp_ps5_tmpfile(void) {
    static unsigned n;
    char path[96];
    std::snprintf(path, sizeof path, "%s/tmp-%u-%u", kDir, (unsigned)getpid(), n++);
    FILE* f = std::fopen(path, "w+b");
    if (f) unlink(path);
    return f;
}
extern "C" int fp_ps5____mb_cur_max(void) { return 1; }
extern "C" int fp_ps5_isatty(int) { errno = ENOTTY; return 0; }
extern "C" long fp_ps5_pathconf(const char*, int) { return 255; }   // NAME_MAX / PATH_MAX callers: a safe answer
