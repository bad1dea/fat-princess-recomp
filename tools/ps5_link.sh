#!/usr/bin/env bash
# Link the game for the PS5 and lay out the title folder (called by CMake as the PS5 link rule).
#
#   ps5_link.sh VULKAN_DIR SDK_DIR PS5_DIR TITLE_DIR TARGET OBJECTS... LIBRARIES...
#
# The recipe is PS5_VulkanTemplate's ps5/tools/link-title.sh: RADV whole, PS5_Vulkan's link recipe (platform heap,
# libc stand-ins), the native tool's eboot conversion and fake signing. Libraries come as CMake hands them: archive
# paths and -l names (SDL2's: iconv, samplerate and the Sce* system modules).
set -euo pipefail
[[ -n ${LINK_TRACE:-} ]] && set -x
vulkan=$1 sdk=$2 ps5=$3 title=$4 target=$5
shift 5
objects=() archives=() libnames=()
for a in "$@"; do
    case $a in
        *.o | *.obj) objects+=("$a") ;;
        */libz.a) ;;   # RADV's archive carries zlib
        *.a) archives+=("$a") ;;
        -l*) libnames+=("${a#-l}") ;;
        -Wl,* | -L* | -pthread) ;;
        *) [[ -f $a ]] && archives+=("$a") ;;
    esac
done
pacbrew="$vulkan/.deps/pacbrew/v0.40.2/sysroot/user/homebrew/lib"
archive="$vulkan/.deps/native/radv-release/lib/libvulkan_radeon.ps5.a"
tool="$vulkan/build/host/ps5-native-tool"
native="$vulkan/tooling/native"
param="$ps5/sce_sys/param.json"
work="$(dirname "$target")/ps5-link"
export PS5_CLANG=${PS5_CLANG:-$(command -v clang)}
mkdir -p "$work/obj" "$work/stubs"
cc() { PS5_PAYLOAD_SDK="$sdk" sh "$vulkan/tooling/prospero-clang18" "$@"; }

# System modules are linked from the SDK's stubs; static ones (iconv, samplerate) from PacBrew.
extra=()
for name in "${libnames[@]}"; do
    if [[ -f $sdk/target/lib/lib$name.so ]]; then :
    elif [[ -f $pacbrew/lib$name.a ]]; then extra+=("$pacbrew/lib$name.a")
    elif [[ -f $sdk/target/lib/lib$name.a ]]; then :
    else echo "ps5_link.sh: no library for -l$name (skipped)" >&2; fi
done

cc -std=c++20 -O2 -fno-exceptions -fno-rtti -c "$native/app_crt.cpp" -o "$work/obj/app_crt.o"
stub() {
    local library=$1 source=$2
    cc -std=c11 -O2 -fPIC -c "$vulkan/$source" -o "$work/obj/${library}_stub.o"
    "$sdk/bin/prospero-lld" --shared -soname "${library}.prx" -o "$work/stubs/${library}.so" "$work/obj/${library}_stub.o"
}
stub libSceAgc vendor/ps5/sdk/stubs/agc_canary_link_stub.c
stub libSceAgcDriver vendor/ps5/sdk/stubs/agc_driver_canary_link_stub.c

# Bound names that a system module also names would be exported; keep them inside the title.
printf '{\n    local:\n        isatty;\n        pathconf;\n        __wrap_clock_gettime;\n        __wrap_gettimeofday;\n        __wrap_sceVideoOutSubmitFlip;\n};\n' > "$work/fp-local.map"
source "$vulkan/tools/radv-link.sh"
radv_link_recipe "$vulkan" "$sdk" "$archive" || exit 2
if grep -q " T ps5_localeconv$" <<<"$("$sdk/bin/llvm-nm" --defined-only "$sdk/target/lib/libps5platform.a" 2>/dev/null)" &&
        [[ " ${radv_link_flags[*]} " != *" --defsym=localeconv=ps5_localeconv "* ]]; then
    printf '{\n    local:\n        localeconv;\n};\n' > "$work/localeconv-local.map"
    radv_link_flags+=(--defsym=localeconv=ps5_localeconv --version-script "$work/localeconv-local.map")
fi
"$sdk/bin/prospero-lld" "${radv_linker_script[@]}" --eh-frame-hdr "${radv_link_flags[@]}" --wrap=exit --wrap=clock_gettime --wrap=gettimeofday --wrap=__emutls_get_address --wrap=sceVideoOutSubmitFlip \
    --defsym=sbrk=fp_ps5_sbrk --defsym=timegm=fp_ps5_timegm --defsym=tmpfile=fp_ps5_tmpfile --defsym=___mb_cur_max=fp_ps5____mb_cur_max --defsym=isatty=fp_ps5_isatty --defsym=pathconf=fp_ps5_pathconf \
    --version-script "$native/app-symbols.map" --version-script "$work/fp-local.map" --exclude-libs=ALL \
    -e _start -o "$work/llvm-pie.elf" \
    "$work/obj/app_crt.o" "${objects[@]}" \
    --start-group "${archives[@]}" "${extra[@]}" --end-group \
    "$work/stubs/libSceAgc.so" "$work/stubs/libSceAgcDriver.so" \
    "${radv_link_inputs[@]}" \
    --as-needed "$sdk"/target/lib/*.so
null_imports=$(comm -23 \
    <("$sdk/bin/llvm-nm" -D --undefined-only "$work/llvm-pie.elf" | awk '$1 == "U" { sub(/@.*/, "", $2); print $2 }' | sort -u) \
    <(for library in "$sdk"/target/lib/*.so "$work/stubs/libSceAgc.so" "$work/stubs/libSceAgcDriver.so"; do
        case ${library##*/} in libkernel_sys.so | libScePosixForWebKit.so) continue ;; esac
        "$sdk/bin/llvm-nm" -D --defined-only "$library" 2>/dev/null | awk '{ print $NF }'
    done | sort -u))
if [[ -n $null_imports ]]; then
    echo "ps5_link.sh: imports no system module exports (null at run time): ${null_imports//$'\n'/ }" >&2
    [[ -n ${PS5_ALLOW_NULL_IMPORTS:-} ]] || exit 1
fi
"$tool" link --in "$work/llvm-pie.elf" --out "$work/eboot.elf.new" \
    --stub-dir "$sdk/target/lib" --stub "$work/stubs/libSceAgc.so" \
    --stub "$work/stubs/libSceAgcDriver.so" --module-sdk 0x02000009 \
    --companion-sdk 0x08050001 --file-name eboot.elf
mkdir -p "$title/sce_sys" "$title/sce_module"
"$tool" self --sign --in "$work/eboot.elf.new" --out "$title/eboot.bin" --magic 0x1D3D154F
"$tool" self --inspect --file "$title/eboot.bin" > /dev/null
cp "$param" "$title/sce_sys/param.json"
for asset in icon0.png pic0.dds pic1.dds snd0.at9; do   # icon; selection and launch backgrounds (4K BC7); selection music (ATRAC9)
    [[ -f $ps5/sce_sys/$asset ]] && cp "$ps5/sce_sys/$asset" "$title/sce_sys/$asset"
done
(cd "$vulkan/runtime" && sha256sum --check --strict --quiet libc.prx.sha256)
cp "$vulkan/runtime/libc.prx" "$title/sce_module/libc.prx"
mv "$work/eboot.elf.new" "$target"
printf '==> %s (eboot.bin %s bytes)\n' "$title" "$(stat -c %s "$title/eboot.bin")"
