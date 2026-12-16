#!/bin/bash
# Preserve the stock x64 loader; associate the IA32 loader with precisely one
# matching ISO/ESP pair on a single enumerated disk.
set -Eeuo pipefail
iso=$1
out=$2
id=$3
[[ $id =~ ^[a-f0-9]{12}$ ]]
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
xorriso -osirrox on -indev "$iso" -extract /boot/grub/efi.img "$work/original.esp"
mkdir "$work/esp-files"
mcopy -s -i "$work/original.esp" '::*' "$work/esp-files/"
touch "$out/FTISO-$id.TAG" "$work/FTESP-$id.TAG"
cat > "$work/loader.cfg" <<'GRUB'
terminal_output console
insmod regexp
insmod part_gpt
insmod part_msdos
insmod fat
insmod iso9660
insmod configfile
insmod linux
if [ -f (memdisk)/boot/grub/fonts/unicode.pf2 ]; then
    loadfont (memdisk)/boot/grub/fonts/unicode.pf2
fi
function ft_find_pair {
    set ft_candidate=
    for ft_part in "$1" "$1,msdos1" "$1,gpt1"; do
        if [ -f "($ft_part)/FTISO-TOKEN.TAG" ] -a -f "($ft_part)/boot/grub/grub.cfg" ]; then
            if [ -z "$ft_candidate" ]; then set ft_candidate=$ft_part; fi
        fi
    done
    if [ -z "$ft_candidate" ]; then return; fi
    for ft_esp in "$1,msdos2" "$1,gpt2"; do
        if [ ! -f "($ft_esp)/FTESP-TOKEN.TAG" ]; then continue; fi
        if [ -n "$ft_selected" ]; then set ft_ambiguous=1; fi
        set ft_selected=$ft_candidate
        break
    done
}
set ft_selected=
set ft_ambiguous=
if regexp --set=1:ft_firmware_disk '^\(((hd|cd)[0-9]+)(,.*)?\)/' "$cmdpath"; then
    ft_find_pair "$ft_firmware_disk"
else
    # GRUB may omit cmdpath for a hybrid USB. Require two matching
    # build-specific markers on the same disk and reject any second pair.
    for ft_kind in hd cd; do
        for ft_index in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
            ft_find_pair "${ft_kind}${ft_index}"
        done
    done
fi
if [ -n "$ft_selected" -a -z "$ft_ambiguous" ]; then
    set root=$ft_selected
    configfile /boot/grub/grub.cfg
fi
echo "Fishtank: unable to verify a unique boot medium."
halt
GRUB
sed -i "s/TOKEN/$id/g" "$work/loader.cfg"
grub-script-check "$work/loader.cfg"
grub-mkstandalone -O i386-efi --locales="" --fonts=unicode \
    --modules="part_gpt part_msdos fat iso9660 regexp configfile normal serial halt linux font" \
    -o "$work/BOOTIA32.EFI" "boot/grub/grub.cfg=$work/loader.cfg"
truncate -s 64M "$out/dual.esp"
mkfs.fat -F 32 -n FISHTANKEFI "$out/dual.esp"
mcopy -s -i "$out/dual.esp" "$work/esp-files"/* ::
mcopy -i "$out/dual.esp" "$work/BOOTIA32.EFI" ::/EFI/BOOT/
mcopy -i "$out/dual.esp" "$work/FTESP-$id.TAG" ::
mcopy -i "$work/original.esp" ::/EFI/BOOT/BOOTX64.EFI "$work/original-x64.efi"
mcopy -i "$out/dual.esp" ::/EFI/BOOT/BOOTX64.EFI "$work/copied-x64.efi"
cmp "$work/original-x64.efi" "$work/copied-x64.efi"
echo DUAL_EFI_ESP_BUILT
