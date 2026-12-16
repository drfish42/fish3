#!/bin/bash
# Copy the Tk dependency closure (python3-tk, Tcl/Tk, Xft/fontconfig) and the
# DejaVu fonts into an overlay tree. Used by installer images and, since
# Dec 2026, the Live image (Fish³ clock screens).
set -Eeuo pipefail
output=$1
for package in python3.13-tk libtk8.6 libtcl8.6; do
    while IFS= read -r file; do
        [[ ( $file == /usr/lib/* || $file == /usr/share/tcltk/* || $file == /usr/share/doc/*/copyright ) && ( -f $file || -L $file ) ]] || continue
        cp -a --parents "$file" "$output"
    done < <(dpkg-query -L "$package")
done
while read -r file; do
    [[ $file == /lib/* || $file == /usr/lib/* ]] || continue
    install -D -m 644 "$file" "$output/usr${file#/usr}"
done < <(ldd /usr/lib/python3.13/lib-dynload/_tkinter*.so | awk '/=> \// {print $3}' |
    grep -E '/lib(Xss|Xft|Xrender|fontconfig|freetype|brotli|png)' | sort -u)
test -f "$output/usr/lib/python3.13/tkinter/__init__.py"
compgen -G "$output/usr/lib/python3.13/lib-dynload/_tkinter*.so" >/dev/null
test -f "$output/usr/share/tcltk/tcl8.6/init.tcl"
test -f "$output/usr/share/tcltk/tk8.6/tk.tcl"
for file in /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf; do
    if [[ -f $file ]]; then install -D -m 644 "$file" "$output$file"; fi
done
# Carry the notice matching the builder fonts, including generated menu subsets.
if [[ -f /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf || -f /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf ]]; then
    install -D -m 644 /usr/share/doc/fonts-dejavu-core/copyright \
        "$output/usr/share/doc/fish3/fonts-dejavu-core/copyright"
fi
