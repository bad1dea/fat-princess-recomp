#include "button_icons.h"
#include "game_art.h"
#include "osk_panel.h"
#include "trophy_icons.h"
#define STBTT_STATIC
#define STB_TRUETYPE_IMPLEMENTATION
#include "../third_party/ps3recomp/libs/font/stb_truetype.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <map>
#include <mutex>
#include <set>

// rsx_draw_engine.c: called with the guest bytes of every texture handed to the GPU.
extern "C" void (*g_rsx_texture_upload_hook)(uint32_t format, uint32_t width, uint32_t height, const uint8_t* texels);

namespace fp {
namespace {
constexpr int kOver = 4;             // samples per texel and axis
constexpr size_t kGtfHeader = 128;

// The characters are the same in every font, but only FatFingers has the last ones as buttons: in FatFingersOutlined
// those code points are shields and arrows.
struct ButtonChar { unsigned code; IconButton button; bool fatfingers_only; };
constexpr ButtonChar kChars[] = {
    {0x2666, kIconCross, false}, {0x25CB, kIconCircle, false}, {0x25A1, kIconSquare, false}, {0x2206, kIconTriangle, false},
    {0x2665, kIconL1, false}, {0x2660, kIconR1, false}, {0x25B2, kIconUp, false}, {0x25BA, kIconRight, false},
    {0x25BC, kIconDown, false}, {0x25C4, kIconLeft, false}, {0x2640, kIconL2, true}, {0x2642, kIconR2, true},
    {0x263A, kIconL3, true}, {0x263B, kIconR3, true},
};
const char* const kFonts[] = {"fatfingers", "fatfingersoutlined", "boopee", "calibri"};

struct Rgb { float r, g, b; };
constexpr Rgb kInk{.04f, .04f, .05f};

// A picture drawn at kOver samples per texel, straight alpha. Shapes are signed distances in texels.
struct Picture {
    int w, h;
    std::vector<float> px;   // r g b a
    Picture(int width, int height) : w(width * kOver), h(height * kOver), px(size_t(w) * h * 4) {}
    void blend(int x, int y, Rgb c, float a) {
        float* p = &px[(size_t(y) * w + x) * 4];
        const float out = a + p[3] * (1 - a);
        if (out <= 0) return;
        const float s[3] = {c.r, c.g, c.b};
        for (int k = 0; k < 3; ++k) p[k] = (s[k] * a + p[k] * p[3] * (1 - a)) / out;
        p[3] = out;
    }
    template <class Distance, class Colour> void fill(Distance distance, Colour colour) {
        for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
            const float fx = (x + .5f) / kOver, fy = (y + .5f) / kOver, d = distance(fx, fy);
            if (d < .125f) blend(x, y, colour(fx, fy), std::clamp(.5f - d * kOver, 0.f, 1.f));
        }
    }
    std::vector<uint8_t> texels() const {
        std::vector<uint8_t> out(size_t(w / kOver) * (h / kOver) * 4);
        for (int y = 0; y < h / kOver; ++y) for (int x = 0; x < w / kOver; ++x) {
            float sum[4] = {};
            for (int j = 0; j < kOver; ++j) for (int i = 0; i < kOver; ++i) {
                const float* p = &px[(size_t(y * kOver + j) * w + x * kOver + i) * 4];
                for (int k = 0; k < 3; ++k) sum[k] += p[k] * p[3];
                sum[3] += p[3];
            }
            uint8_t* o = &out[(size_t(y) * (w / kOver) + x) * 4];
            for (int k = 0; k < 3; ++k) o[k] = uint8_t(std::lround(255 * std::clamp(sum[3] > 0 ? sum[k] / sum[3] : 0.f, 0.f, 1.f)));
            o[3] = uint8_t(std::lround(255 * sum[3] / (kOver * kOver)));
        }
        return out;
    }
};

struct Box { float x0, y0, x1, y1; };
float round_box(float x, float y, const Box& b, float radius) {
    const float qx = std::fabs(x - (b.x0 + b.x1) / 2) - (b.x1 - b.x0) / 2 + radius, qy = std::fabs(y - (b.y0 + b.y1) / 2) - (b.y1 - b.y0) / 2 + radius;
    return std::min(std::max(qx, qy), 0.f) + std::hypot(std::max(qx, 0.f), std::max(qy, 0.f)) - radius;
}

const stbtt_fontinfo& label_font() {
    static const stbtt_fontinfo info = [] { stbtt_fontinfo f{}; stbtt_InitFont(&f, ui_font_data(), 0); return f; }();
    return info;
}

// Text centred in a box: as tall as `height` (capitals), smaller when it would not fit the width.
void draw_label(Picture& pic, const std::string& text, const Box& box, float height, Rgb colour) {
    const stbtt_fontinfo& font = label_font();
    int x0, y0, x1, y1;
    stbtt_GetCodepointBox(&font, 'H', &x0, &y0, &x1, &y1);
    const float cap = float(y1);
    float advance = 0;
    for (size_t i = 0; i < text.size(); ++i) {
        int a, l; stbtt_GetCodepointHMetrics(&font, uint8_t(text[i]), &a, &l);
        advance += float(a) + (i + 1 < text.size() ? float(stbtt_GetCodepointKernAdvance(&font, uint8_t(text[i]), uint8_t(text[i + 1]))) : 0.f);
    }
    if (advance <= 0 || cap <= 0) return;
    // Long names are narrowed first (down to 70 %) and only then made smaller.
    const float bold = .028f * height, room = box.x1 - box.x0 - 2 * bold;
    float sy = height / cap, sx = std::min(sy, room / advance);
    if (sx < sy * .7f) sy = sx / .7f;
    float pen = (box.x0 + box.x1) / 2 - advance * sx / 2;
    const float baseline = (box.y0 + box.y1) / 2 + cap * sy / 2;
    for (size_t i = 0; i < text.size(); ++i) {
        const int c = uint8_t(text[i]);
        int gw, gh, ox, oy;
        unsigned char* mask = stbtt_GetCodepointBitmap(&font, sx * kOver, sy * kOver, c, &gw, &gh, &ox, &oy);
        // The interface font has one weight; drawing it a few samples wide makes it read as bold.
        const int spread = std::max(1, int(std::lround(bold * kOver)));
        if (mask) for (int y = 0; y < gh; ++y) for (int x = -spread; x < gw + spread; ++x) {
            int m = 0;
            for (int k = -spread; k <= spread; ++k) if (x + k >= 0 && x + k < gw) m = std::max<int>(m, mask[y * gw + x + k]);
            const int px = int(std::lround(pen * kOver)) + ox + x, py = int(std::lround(baseline * kOver)) + oy + y;
            if (m && px >= 0 && py >= 0 && px < pic.w && py < pic.h) pic.blend(px, py, colour, m / 255.f);
        }
        stbtt_FreeBitmap(mask, nullptr);
        int a, l; stbtt_GetCodepointHMetrics(&font, c, &a, &l);
        pen += (float(a) + (i + 1 < text.size() ? float(stbtt_GetCodepointKernAdvance(&font, c, uint8_t(text[i + 1]))) : 0.f)) * sx;
    }
}

// Arrow keys are named by words in the settings; the cap shows an arrow.
bool draw_arrow(Picture& pic, const std::string& label, const Box& b, Rgb colour) {
    float dx = 0, dy = 0;
    if (label == "UP") dy = -1; else if (label == "DOWN") dy = 1; else if (label == "LEFT") dx = -1; else if (label == "RIGHT") dx = 1; else return false;
    const float cx = (b.x0 + b.x1) / 2, cy = (b.y0 + b.y1) / 2, r = std::min(b.x1 - b.x0, b.y1 - b.y0) * .36f;
    pic.fill([=](float x, float y) {
        const float along = (x - cx) * dx + (y - cy) * dy, across = std::fabs((x - cx) * dy - (y - cy) * dx);
        const float head = std::max(-along, (along + across - r) * .7071f);             // triangle, tip at r
        const float shaft = std::max(across - r * .3f, std::max(along, -along - r));
        return std::min(head, shaft);
    }, [=](float, float) { return colour; });
    return true;
}

void draw_icon(Picture& pic, IconButton button, IconStyle style, const std::string& label, const Box& ink) {
    const auto grey = [&](float light, float dark) {
        return [=](float, float y) { const float t = std::clamp((y - ink.y0) / (ink.y1 - ink.y0), 0.f, 1.f), v = light + (dark - light) * t; return Rgb{v, v, v * 1.02f}; };
    };
    const auto ink_colour = [](float, float) { return kInk; };
    const Box inner{ink.x0 + 2, ink.y0 + 2, ink.x1 - 2, ink.y1 - 2};
    if (style == IconStyle::Keyboard) {   // a light key cap with a darker front edge
        const Box cap{inner.x0, inner.y0, inner.x1, inner.y1 - 6};
        pic.fill([&](float x, float y) { return round_box(x, y, ink, 9); }, ink_colour);
        pic.fill([&](float x, float y) { return round_box(x, y, inner, 7); }, [](float, float) { return Rgb{.62f, .60f, .56f}; });
        pic.fill([&](float x, float y) { return round_box(x, y, cap, 7); }, [](float, float) { return Rgb{.96f, .94f, .90f}; });
        const Box text{cap.x0 + 3, cap.y0 + 2, cap.x1 - 3, cap.y1 - 2};
        if (!draw_arrow(pic, label, text, kInk)) draw_label(pic, label, text, (cap.y1 - cap.y0) * (label.size() == 1 ? .62f : .46f), kInk);
        return;
    }
    const bool face = button <= kIconTriangle, stick = button == kIconL3 || button == kIconR3;
    if (face || stick) {
        const float cx = (ink.x0 + ink.x1) / 2, cy = (ink.y0 + ink.y1) / 2, r = std::min(ink.x1 - ink.x0, ink.y1 - ink.y0) / 2;
        pic.fill([=](float x, float y) { return std::hypot(x - cx, y - cy) - r; }, ink_colour);
        pic.fill([=](float x, float y) { return std::hypot(x - cx, y - cy) - r + 2; }, grey(.36f, .17f));
        Rgb colour{.93f, .93f, .93f};
        if (face && style == IconStyle::Xbox) {
            if (label == "A") colour = {.45f, .83f, .27f};
            else if (label == "B") colour = {.96f, .33f, .30f};
            else if (label == "X") colour = {.36f, .62f, 1.f};
            else if (label == "Y") colour = {1.f, .80f, .20f};
        }
        const float half = r * (face ? .62f : .68f);
        draw_label(pic, label, {cx - half, cy - half, cx + half, cy + half}, r * (face ? 1.05f : .72f), colour);
        return;
    }
    const float radius = (ink.y1 - ink.y0) * .3f;   // bumpers and triggers
    pic.fill([&](float x, float y) { return round_box(x, y, ink, radius); }, ink_colour);
    pic.fill([&](float x, float y) { return round_box(x, y, inner, radius - 2); }, grey(.36f, .17f));
    draw_label(pic, label, {inner.x0 + 4, inner.y0, inner.x1 - 4, inner.y1}, (inner.y1 - inner.y0) * .52f, {.93f, .93f, .93f});
}

// ---- the fonts in the game's memory --------------------------------------------------------------------------------
struct FontTexture {
    std::string name;
    int w = 0, h = 0;
    std::string texels;                                // as shipped
    std::vector<size_t> samples;                       // blocks of lettering that tell this font from anything else
    std::set<size_t> cells;                            // blocks that hold button pictures
    // The picture blocks in order of place, neighbours joined into runs, each run's bytes one after the other: checked
    // several times a second, so a run is one comparison instead of a walk through a tree.
    struct Run { size_t at, from, bytes; };
    std::vector<Run> runs;
    std::string wanted;                                // those blocks as they should be now
    std::string before;                                // and as they were painted until the last change
    std::set<uint8_t*> places;
    bool holds(const uint8_t* at) const {
        for (size_t o : samples) if (std::memcmp(at + o, texels.data() + o, 16) != 0) return false;
        return true;
    }
    // The game may free a font and give part of its memory to something else, which the lettering alone would not show:
    // paint only while every picture block still holds the game's own picture or one of ours.
    bool paint(uint8_t* at) const {
        if (!holds(at)) return false;
        bool stale = false;
        for (const Run& r : runs) {
            if (std::memcmp(at + r.at, &wanted[r.from], r.bytes) == 0) continue;
            stale = true;
            for (size_t o = 0; o < r.bytes; o += 16) {
                const uint8_t* now = at + r.at + o;
                if (std::memcmp(now, &wanted[r.from + o], 16) != 0 && std::memcmp(now, texels.data() + r.at + o, 16) != 0 &&
                    (before.empty() || std::memcmp(now, &before[r.from + o], 16) != 0)) return false;
            }
        }
        if (stale) for (const Run& r : runs) std::memcpy(at + r.at, &wanted[r.from], r.bytes);
        return true;
    }
};

std::vector<std::pair<unsigned, IconButton>> font_chars(const std::string& font) {
    std::vector<std::pair<unsigned, IconButton>> out;
    for (const auto& c : kChars) if (!c.fatfingers_only || font == "fatfingers") out.emplace_back(c.code, c.button);
    return out;
}

std::vector<FontTexture>& fonts() {
    static std::vector<FontTexture> list = [] {
        std::vector<FontTexture> out;
        for (const char* name : kFonts) {
            const ArtFont* art = art_font(name);
            FontTexture f;
            std::string raw;
            if (!art || !art_text_member(std::string("data/textures/fonts/") + name + ".gtf", raw)) continue;
            f.name = name; f.w = art->atlas.w; f.h = art->atlas.h;
            const size_t bytes = size_t(f.w) * f.h;   // DXT5: a byte per texel
            if ((f.w | f.h) % 4 || raw.size() < kGtfHeader + bytes || uint8_t(raw[24]) != 0x88) continue;
            f.texels = raw.substr(kGtfHeader, bytes);
            for (const auto& c : font_chars(name)) {
                const auto g = art->glyphs.find(c.first);
                if (g == art->glyphs.end()) continue;
                for (int y = g->second.y / 4; y <= (g->second.y + g->second.h - 1) / 4 && y < f.h / 4; ++y)
                    for (int x = g->second.x / 4; x <= (g->second.x + g->second.w - 1) / 4 && x < f.w / 4; ++x) f.cells.insert((size_t(y) * (f.w / 4) + x) * 16);
            }
            std::vector<size_t> lettering;
            for (size_t o = 0; o < bytes; o += 16) {
                std::set<char> kinds(f.texels.begin() + long(o), f.texels.begin() + long(o) + 16);
                if (kinds.size() > 9 && !f.cells.count(o)) lettering.push_back(o);
            }
            for (size_t i = 0; i < 32 && lettering.size() >= 32; ++i) f.samples.push_back(lettering[i * lettering.size() / 32]);
            size_t from = 0;
            for (size_t o : f.cells) {
                if (!f.runs.empty() && f.runs.back().at + f.runs.back().bytes == o) f.runs.back().bytes += 16; else f.runs.push_back({o, from, 16});
                from += 16;
            }
            if (!f.samples.empty() && !f.cells.empty()) out.push_back(std::move(f));
        }
        return out;
    }();
    return list;
}

std::mutex seen_lock;
std::set<uint8_t*> seen;   // textures of a font's size and format the renderer read since the last frame

void on_texture_upload(uint32_t format, uint32_t width, uint32_t height, const uint8_t* texels) {
    // 0x88 is DXT5; bits 5 and 6 of the format only say how it is addressed.
    if ((format & 0x9F) != 0x88 || height != 256 || (width != 1024 && width != 512)) return;
    std::lock_guard<std::mutex> lock(seen_lock);
    if (seen.size() < 256) seen.insert(const_cast<uint8_t*>(texels));
}
}  // namespace

std::string key_icon_label(std::string s) {
    for (char& c : s) if (c >= 'a' && c <= 'z') c = char(c - 32);
    static const std::map<std::string, std::string> shorter = {
        {"RETURN", "ENTER"}, {"ESCAPE", "ESC"}, {"BACKSPACE", "BKSP"}, {"LEFT SHIFT", "SHIFT"}, {"RIGHT SHIFT", "SHIFT"},
        {"LEFT CTRL", "CTRL"}, {"RIGHT CTRL", "CTRL"}, {"LEFT ALT", "ALT"}, {"RIGHT ALT", "ALT"}, {"LEFT GUI", "WIN"}, {"RIGHT GUI", "WIN"},
        {"CAPSLOCK", "CAPS"}, {"PAGEUP", "PGUP"}, {"PAGEDOWN", "PGDN"}, {"INSERT", "INS"}, {"DELETE", "DEL"}, {"PRINTSCREEN", "PRT"},
        {"SCROLLLOCK", "SCRL"}, {"NUMLOCKCLEAR", "NUM"}, {"KEYPAD ENTER", "ENTER"},
    };
    const auto it = shorter.find(s);
    if (it != shorter.end()) return it->second;
    if (s.rfind("KEYPAD ", 0) == 0) return "KP" + s.substr(7);
    return s;
}

std::vector<FontBlock> button_icon_blocks(const std::string& name, const ButtonIcons& icons) {
    std::vector<FontBlock> out;
    const ArtFont* art = art_font(name);
    if (!art || icons.style == IconStyle::PlayStation) return out;
    const int W = art->atlas.w, H = art->atlas.h;
    std::vector<uint8_t> atlas = art->atlas.rgba;
    std::set<std::pair<int, int>> blocks;
    for (const auto& c : font_chars(name)) {
        const auto found = art->glyphs.find(c.first);
        const std::string& label = icons.labels[c.second];
        if (found == art->glyphs.end() || label.empty()) continue;
        const ArtGlyph& g = found->second;
        if (g.x < 0 || g.y < 0 || g.x + g.w > W || g.y + g.h > H) continue;
        // The game's picture sets the size and place of ours within the character's box.
        Box ink{float(g.w), float(g.h), 0, 0};
        for (int y = 0; y < g.h; ++y) for (int x = 0; x < g.w; ++x) if (art->atlas.rgba[(size_t(g.y + y) * W + g.x + x) * 4 + 3] > 100) {
            ink.x0 = std::min(ink.x0, float(x)); ink.y0 = std::min(ink.y0, float(y)); ink.x1 = std::max(ink.x1, float(x + 1)); ink.y1 = std::max(ink.y1, float(y + 1));
        }
        if (ink.x1 - ink.x0 < 16 || ink.y1 - ink.y0 < 16) continue;
        if (icons.style == IconStyle::Keyboard && label.size() > 1) { ink.x0 = std::min(ink.x0, 1.f); ink.x1 = std::max(ink.x1, float(g.w - 1)); }
        Picture pic(g.w, g.h);
        draw_icon(pic, c.second, icons.style, label, ink);
        const std::vector<uint8_t> px = pic.texels();
        for (int y = 0; y < g.h; ++y) std::memcpy(&atlas[(size_t(g.y + y) * W + g.x) * 4], &px[size_t(y) * g.w * 4], size_t(g.w) * 4);
        for (int y = g.y / 4; y <= (g.y + g.h - 1) / 4; ++y) for (int x = g.x / 4; x <= (g.x + g.w - 1) / 4; ++x) blocks.emplace(y, x);
    }
    for (const auto& b : blocks) {
        FontBlock block{(size_t(b.first) * (W / 4) + b.second) * 16, {}};
        dxt5_block(&atlas[(size_t(b.first) * 4 * W + size_t(b.second) * 4) * 4], W * 4, block.data.data());
        out.push_back(block);
    }
    return out;
}

void button_icons_frame() {
    static bool hooked = false, painted = false;
    static ButtonIcons current;
    if (!hooked) { hooked = true; g_rsx_texture_upload_hook = on_texture_upload; }
    std::set<uint8_t*> fresh;
    { std::lock_guard<std::mutex> lock(seen_lock); fresh.swap(seen); }
    static unsigned tick = 0;
    bool changed = false;
    if (tick++ % 15 == 0 || !painted) {
        const ButtonIcons now = settings_button_icons();
        if (!painted || !(now == current)) {
            for (auto& f : fonts()) {
                f.before.swap(f.wanted);
                f.wanted.clear();
                for (const FontTexture::Run& r : f.runs) f.wanted.append(f.texels, r.at, r.bytes);
                for (const auto& b : button_icon_blocks(f.name, now))
                    for (const FontTexture::Run& r : f.runs) if (b.offset >= r.at && b.offset < r.at + r.bytes) std::memcpy(&f.wanted[r.from + (b.offset - r.at)], b.data.data(), 16);
            }
            static const char* const names[] = {"PlayStation", "Xbox", "Nintendo", "keyboard"};
            std::fprintf(stderr, "[fp-icons] button pictures: %s\n", names[int(now.style)]);
            current = now; painted = changed = true;
        }
    }
    // A font the game loads again shows up in `fresh`; otherwise a look every few frames is enough. Comparing every picture
    // block of every font on every frame was 2% of the whole game's processor time.
    if (!changed && fresh.empty() && tick % 8) return;
    for (auto& f : fonts()) {
        for (uint8_t* at : fresh) if (!f.places.count(at) && f.holds(at)) {
            f.places.insert(at);
            std::fprintf(stderr, "[fp-icons] %s is in use\n", f.name.c_str());
        }
        for (auto it = f.places.begin(); it != f.places.end();) {
            if (f.paint(*it)) ++it; else it = f.places.erase(it);   // the game put something else there
        }
    }
}
}  // namespace fp
