#!/bin/bash
set -euo pipefail

mode=$1
out=$2

case "$mode" in
  fuzz) flags="-O1 -g -fsanitize=address,fuzzer-no-link" ; link="-fsanitize=address,fuzzer" ;;
  cov)  flags="-O1 -g -fprofile-instr-generate -fcoverage-mapping -fsanitize=address,fuzzer-no-link" ; link="-fprofile-instr-generate -fsanitize=address,fuzzer" ;;
  *) echo "usage: $0 fuzz|cov OUT_DIR" >&2 ; exit 2 ;;
esac

build=$(mktemp -d)
cp -r /src/libpng/. "$build"
cd "$build"

sed -e "s/option STDIO/option STDIO disabled/" \
    -e "s/option WARNING /option WARNING disabled/" \
    -e "s/option WRITE enables WRITE_INT_FUNCTIONS/option WRITE disabled/" \
    scripts/pnglibconf.dfa > scripts/pnglibconf.dfa.tmp
mv scripts/pnglibconf.dfa.tmp scripts/pnglibconf.dfa

autoreconf -f -i >/dev/null 2>&1
CFLAGS="$flags" CXXFLAGS="$flags" ./configure --with-libpng-prefix=OSS_FUZZ_ >/dev/null
make -j"$(nproc)" libpng16.la >/dev/null

mkdir -p "$out"
$CXX $flags $link -std=c++11 -I. contrib/oss-fuzz/libpng_read_fuzzer.cc \
    -o "$out/libpng_read_fuzzer" .libs/libpng16.a -lz
cp contrib/oss-fuzz/png.dict "$out/"

if [ "$mode" = fuzz ]; then
  mkdir -p /out/seed_corpus
  find /src/libpng -name '*.png' | while read -r f; do
    cp "$f" "/out/seed_corpus/$(printf '%s' "$f" | md5sum | cut -c1-16).png"
  done
fi

mkdir -p /out/src
cp -r "$build"/*.c "$build"/*.h /out/src/ 2>/dev/null || true
echo "built $mode -> $out/libpng_read_fuzzer"
