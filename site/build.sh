#!/usr/bin/env bash
# Builds the GitHub Pages site into the directory given as $1 (default: public).
# Needs pandoc, ffmpeg, numpy, scipy and Pillow. Used by .github/workflows/static.yml; also runnable locally: make site
set -euo pipefail
OUT="${1:-public}"
cd "$(dirname "$0")/.."

rm -rf "$OUT"
mkdir -p "$OUT/assets/images" "$OUT/assets/art" "$OUT/fonts"
cp site/style.css site/dsp.js site/views.js site/deck.js "$OUT/"
cp site/fonts/* "$OUT/fonts/"
python3 site/build_data.py "$OUT"        # data.js, the record shelf and the sound effects, all out of the package itself
python3 site/build_pages.py "$OUT"       # index.html, the gallery and web-sized pictures

# the docs page has the header already, and uses the pictures that are on the site
HEAD="$(mktemp)"
echo '<link rel="icon" href="assets/images/daneq-icon.png">' > "$HEAD"
sed -E -e '1{/^!\[DanEQ\]/d;}' -e 's#https://raw.githubusercontent.com/fourzerosix/DanEQ/main/assets/images/(daneq-2[^)]*)\.png#assets/images/\1.webp#g' \
  -e 's#\[!\[([^]]*)\]\(https://raw.githubusercontent.com/fourzerosix/DanEQ/main/assets/art/([a-z-]+)\.jpg\)\]\([^)]*\)#[![\1](assets/art/\2.webp)](assets/art/\2.jpg)#g' README.md |
pandoc -f gfm -s -H "$HEAD" --toc --toc-depth=2 \
  --metadata title="DanEQ documentation" --metadata lang=en \
  -c style.css -B site/nav.html -o "$OUT/docs.html"
pandoc CHANGELOG.md -f gfm -s -H "$HEAD" \
  --metadata title="DanEQ changelog" --metadata lang=en \
  -c style.css -B site/nav.html -o "$OUT/changelog.html"
rm -f "$HEAD"

cp LICENSE "$OUT/LICENSE.txt"
touch "$OUT/.nojekyll"
echo "Built the site in ${OUT}/ ($(du -sh "$OUT" | cut -f1))"
