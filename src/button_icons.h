#pragma once
// The button pictures in the game's own text ("press X to join") as the buttons of the controller in use, or as the
// keyboard keys bound to them. The game draws them as characters of its fonts; this repaints those characters in the
// font textures while the game runs, so a new controller, key or setting shows without a restart.
#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace fp {
enum IconButton { kIconCross, kIconCircle, kIconSquare, kIconTriangle, kIconL1, kIconR1, kIconL2, kIconR2, kIconL3, kIconR3,
                  kIconUp, kIconRight, kIconDown, kIconLeft, kIconCount };
enum class IconStyle { PlayStation, Xbox, Nintendo, Keyboard };   // PlayStation: the game's own pictures
struct ButtonIcons {
    IconStyle style = IconStyle::PlayStation;
    std::array<std::string, kIconCount> labels;   // what each picture says; empty keeps the game's own
    bool operator==(const ButtonIcons& o) const { return style == o.style && labels == o.labels; }
};
ButtonIcons settings_button_icons();              // settings.cpp: from BUTTON PROMPTS, the controllers and the key bindings
std::string key_icon_label(std::string sdl_name);  // "Left Shift" -> "SHIFT": short enough for a key cap

struct FontBlock { size_t offset; std::array<uint8_t, 16> data; };   // one DXT5 block, offset from the first texel byte
// The blocks of a font texture (a game font name such as "fatfingers") that hold button pictures, repainted.
std::vector<FontBlock> button_icon_blocks(const std::string& font, const ButtonIcons& icons);
// Every host frame: repaints the fonts the renderer has uploaded when the icons changed or the game loaded a font again.
void button_icons_frame();
}
