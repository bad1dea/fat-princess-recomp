#!/usr/bin/env bash
# Linux setup: installs the build tools if they are missing (asks first), then builds and starts the game.
# Put your .pkg and .rap files in the import folder, then run:  ./setup.sh      Options: see tools/setup.py; -y does not ask
# anything and leaves online play alone unless --online is given.
set -euo pipefail
cd "$(dirname "$0")"
yes=0; args=()
for a in "$@"; do if [ "$a" = -y ]; then yes=1; args=(--no-online "${args[@]}"); else args+=("$a"); fi; done
[ "$(uname -s)" = Linux ] || { echo "This script is for Linux. On Windows run setup.bat."; exit 1; }

. /etc/os-release
if [ "${ID:-}" = steamos ] && [ ! -e /run/.containerenv ]; then
	echo "SteamOS does not keep compilers installed by its package manager. Run this on another Linux PC, then copy the"
	echo "play folder to the Deck and start fp_native there."
	exit 1
fi
case " ${ID:-} ${ID_LIKE:-} " in
	*" ubuntu "*|*" debian "*) pkgs=(cmake ninja-build clang llvm git python3 python3-venv libsdl2-dev libvulkan-dev zlib1g-dev glslang-dev glslang-tools spirv-tools)
		have() { [ "$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null)" = installed ]; }; install=(apt-get install -y) ;;
	*" fedora "*) pkgs=(cmake ninja-build clang llvm git python3 SDL2-devel vulkan-loader-devel vulkan-headers zlib-devel glslang-devel spirv-tools-devel)
		have() { rpm -q --whatprovides "$1" >/dev/null 2>&1; }; install=(dnf install -y) ;;
	*" arch "*) pkgs=(cmake ninja clang llvm git python sdl2-compat vulkan-headers vulkan-icd-loader zlib glslang spirv-tools)
		have() { pacman -T "$1" >/dev/null 2>&1; }; install=(pacman -S --needed --noconfirm) ;;
	*) pkgs=()
		echo "Unknown Linux distribution: install the tools listed in the README yourself. Carrying on." ;;
esac
missing=()
for p in "${pkgs[@]}"; do have "$p" || missing+=("$p"); done
if [ ${#missing[@]} -gt 0 ]; then
	sudo=(); [ "$(id -u)" = 0 ] || sudo=(sudo)
	echo "These packages are needed: ${missing[*]}"
	if [ $yes = 0 ]; then
		read -r -p "Install them now with: ${sudo[*]} ${install[*]} ... ? [y/N] " answer
		[[ "$answer" =~ ^[Yy] ]] || { echo "Nothing installed."; exit 1; }
	fi
	[ "${install[0]}" != apt-get ] || "${sudo[@]}" apt-get update
	"${sudo[@]}" "${install[@]}" "${missing[@]}"
fi
exec python3 tools/setup.py "${args[@]}"
