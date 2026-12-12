#!/bin/bash
# bash app/build_audio.sh arm64|x86_64 [工作目录]
# 只构建 TuneFree 导出音频、写标签和嵌入封面需要的独立 ffmpeg。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ARCH="${1:?请指定 arm64 或 x86_64}"
case "$ARCH" in
  arm64) TARGET=aarch64; SIMD=--enable-neon ;;
  x86_64) TARGET=x86_64; SIMD=--disable-x86asm ;;
  *) echo "不支持的架构：$ARCH" >&2; exit 1 ;;
esac
ROOT="${2:-$HERE/../.build/audio}"
mkdir -p "$ROOT/sources"
cd "$ROOT"
ROOT="$PWD"
export MACOSX_DEPLOYMENT_TARGET=14.0
export SDKROOT="${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}"
JOBS="${BUILD_JOBS:-$(sysctl -n hw.ncpu)}"

fetch() {
  local file="$ROOT/sources/$1" url="$2" sha="$3"
  if [ ! -f "$file" ]; then
    curl --proto '=https' --proto-redir '=https' -fLsS --retry 3 "$url" -o "$file.part"
    mv "$file.part" "$file"
  fi
  if [ "$(shasum -a 256 "$file" | awk '{print $1}')" != "$sha" ]; then
    echo "源码校验失败：$file" >&2
    exit 1
  fi
}
fetch pkgconf-3.0.11.tar.xz https://distfiles.ariadne.space/pkgconf/pkgconf-3.0.11.tar.xz \
  d0cd841bc8e55b9da888106c00dc256d05b7d1d8e5a46f4be4eb4c5125bd2dc4
fetch lame-4.0.tar.gz https://downloads.sourceforge.net/project/lame/lame/4.0/lame-4.0.tar.gz \
  3df5124d5ad3a98312ffd7ba6a9b36230e4f8a3e66d3ce0f425e336c32d216eb
fetch ffmpeg-9.0.2.tar.xz https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz \
  8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e

# 仅在脚本、架构或编译环境变化时重编。
KEY="$( { cat "$HERE/build_audio.sh"; echo "$ARCH $SDKROOT"; clang --version; } | shasum -a 256 | awk '{print $1}')"
DEST="$ROOT/$ARCH"
if [ -x "$DEST/ffmpeg" ] && [ -f "$DEST/key" ] && [ "$(cat "$DEST/key")" = "$KEY" ]; then
  echo "复用精简 ffmpeg ($ARCH)"
  exit 0
fi
WORK="$(mktemp -d "$ROOT/build-$ARCH.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"
mkdir pkg lame ffmpeg
tar -xf "$ROOT/sources/pkgconf-3.0.11.tar.xz" -C pkg --strip-components 1
tar -xf "$ROOT/sources/lame-4.0.tar.gz" -C lame --strip-components 1
tar -xf "$ROOT/sources/ffmpeg-9.0.2.tar.xz" -C ffmpeg --strip-components 1

# pkgconf 只在编译机运行，不打入应用。
(cd pkg && ./configure --prefix="$WORK/tools" --disable-shared --enable-static && make -j"$JOBS" && make install)
export PKG_CONFIG="$WORK/tools/bin/pkgconf"
export PATH="$WORK/tools/bin:$PATH"
FLAGS="-arch $ARCH -mmacosx-version-min=14.0"
(
  cd lame
  CC=clang CFLAGS="$FLAGS -O2 -std=gnu17 -Wno-implicit-function-declaration" LDFLAGS="$FLAGS" \
    ac_cv_prog_cc_c23=no ./configure --host="$TARGET-apple-darwin" --prefix="$WORK/prefix" \
    --disable-frontend --disable-decoder --disable-shared --enable-static --disable-debug --disable-dependency-tracking
  make -j"$JOBS"
  make install
)
(
  cd ffmpeg
  ./configure --arch="$TARGET" --cc=clang --target-os=darwin --enable-cross-compile "$SIMD" \
    --extra-cflags="$FLAGS -I../prefix/include" --extra-ldflags="$FLAGS -L../prefix/lib -Wl,-dead_strip" \
    --disable-everything --disable-programs --enable-ffmpeg --disable-doc --disable-debug \
    --disable-autodetect --disable-network --disable-avdevice --disable-swscale --enable-small \
    --enable-static --disable-shared --enable-zlib --enable-libmp3lame --enable-protocol=file,pipe \
    --enable-demuxer=flac,ogg,mp3,image2,image_jpeg_pipe,image_png_pipe,mjpeg --enable-muxer=mp3,flac \
    --enable-decoder=flac,vorbis,opus,mp3,mp3float,mjpeg,png --enable-encoder=libmp3lame \
    --enable-parser=flac,vorbis,opus,mpegaudio,mjpeg,png \
    --enable-filter=aresample,anull,aformat,atrim,channelmap,pan,format,null
  make -j"$JOBS" ffmpeg
)
lipo -verify_arch "$ARCH" ffmpeg/ffmpeg
otool -L ffmpeg/ffmpeg | awk 'NR>1 && $1 !~ /^\/(System\/Library|usr\/lib)\// {print "非系统依赖：" $1; exit 1}'
mkdir -p "$DEST/licenses"
cp ffmpeg/COPYING.LGPLv2.1 "$DEST/licenses/FFmpeg-COPYING"
cp lame/COPYING "$DEST/licenses/LAME-COPYING"
cp lame/LICENSE "$DEST/licenses/LAME-LICENSE"
printf '%s\n' 'FFmpeg 9.0.2 https://ffmpeg.org/' 'LAME 4.0 https://lame.sourceforge.io/' \
  'Source archives and build script: https://github.com/Dora-z/TuneFree_Mac/releases' > "$DEST/licenses/Audio.txt"
cp ffmpeg/ffmpeg "$DEST/ffmpeg"
echo "$KEY" > "$DEST/key"
