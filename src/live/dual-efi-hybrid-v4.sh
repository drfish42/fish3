#!/bin/bash
# Disposable actual hybrid layout. Both EFI architectures must enter the same
# generated menu and honor only partition 4 of their own boot disk. No owner IO.
set -Eeuo pipefail
iso=$1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
trap 'echo "DUAL_EFI_FAILED_LINE=$LINENO"' ERR
xorriso -osirrox on -indev "$iso" -extract /boot/grub/efi.img original.esp -extract /boot/grub/grub.cfg original.cfg
bash /src/live/dual-efi-esp-v4.sh "$iso" "$work" 887766554433
python3 /src/live/graphics-grub-v4.py original.cfg selected.cfg
# Observe menu choice, not a full guest boot. The earlier mixed-EFI kernel
# fixture independently proved the frozen amd64 kernel enters Linux on IA32.
awk '
    /^[[:space:]]*linux(efi)?[[:space:]]+\/live\// {
        if ($0 ~ /amdgpu\.cik_support=1/) print "    echo FT_BOOT_AMDGPU"
        else print "    echo FT_BOOT_STANDARD"
        next
    }
    /^[[:space:]]*initrd(efi)?[[:space:]]+\/live\// { print "    halt"; next }
    { print }
' selected.cfg > test.cfg
cat >> test.cfg <<'GRUB'
serial --unit=0 --speed=115200
terminal_output serial
echo FT_COMMON_MENU_ROOT=$root FT_DEFAULT=$default
ls
GRUB
grub-script-check test.cfg
truncate -s 2M state.raw
truncate -s 128M config.fat
mkfs.fat -F 32 -n FISHTANKCFG config.fat
xorriso -abort_on FAILURE -indev "$iso" -outdev test.img -boot_image any replay \
    -map "$work/dual.esp" /boot/grub/efi.img \
    -map "$work/test.cfg" /boot/grub/grub.cfg \
    -map "$work/FTISO-887766554433.TAG" /FTISO-887766554433.TAG \
    -append_partition 3 0x83 "$work/state.raw" -append_partition 4 0x0c "$work/config.fat" -commit -end
xorriso -indev test.img -report_system_area plain > layout.txt
cat layout.txt
read -r esp_offset esp_size < <(awk '/GPT start and size/ && $6==2 {print $7,$8}' layout.txt)
read -r offset size < <(awk '/GPT start and size/ && $6==4 {print $7,$8}' layout.txt)
test "$esp_size" = 131072
test "$size" = 262144
dd if=test.img of=actual.esp bs=512 skip="$esp_offset" count="$esp_size" status=none
cmp dual.esp actual.esp
mcopy -i actual.esp ::/EFI/BOOT/BOOTIA32.EFI actual-ia32.efi
mcopy -i dual.esp ::/EFI/BOOT/BOOTIA32.EFI expected-ia32.efi
cmp expected-ia32.efi actual-ia32.efi
echo DUAL_EFI_HYBRID_ESP_PASS
boot() {
    local arch=$1 name=$2 expected=$3 code vars status=0
    local -a extra=()
    if [[ $expected == AMBIGUOUS ]]; then
        extra=(-drive if=none,id=clone,format=raw,file=duplicate.img,readonly=on -device usb-storage,drive=clone,bootindex=2,removable=on)
    fi
    if [[ $arch == ia32 ]]; then
        code=/usr/share/OVMF/OVMF32_CODE_4M.fd
        vars=/usr/share/OVMF/OVMF32_VARS_4M.fd
    else
        code=/usr/share/OVMF/OVMF_CODE_4M.fd
        vars=/usr/share/OVMF/OVMF_VARS_4M.fd
    fi
    cp "$vars" vars.fd
    timeout 45 qemu-system-x86_64 -accel tcg -machine q35 -m 512 -display none \
        -nic none -monitor none -serial "file:$name.log" -no-reboot \
        -drive if=pflash,format=raw,readonly=on,file="$code" \
        -drive if=pflash,format=raw,file=vars.fd \
        -device qemu-xhci -drive if=none,id=live,format=raw,file=test.img,readonly=on \
        -device usb-storage,drive=live,bootindex=1,removable=on "${extra[@]}" || status=$?
    tr '\r' '\n' < "$name.log" | sed -E 's/\x1b\[[0-9;?]*[a-zA-Z]//g' | awk '/FT_|error:|memdisk|unable to verify/ {print substr($0,1,350)}'
    test "$status" = 0
    if [[ $expected == AMBIGUOUS ]]; then
        grep -Fq "unable to verify a unique boot medium" "$name.log"
        ! grep -Fq FT_COMMON_MENU_ROOT= "$name.log"
        echo DUAL_EFI_AMBIGUOUS_PAIR_REJECTED
        return
    fi
    grep -Fq FT_COMMON_MENU_ROOT= "$name.log"
    grep -Fq "FT_BOOT_$expected" "$name.log"
    echo "DUAL_EFI_MENU_PASS $arch $expected"
}
boot x64 x64_standard STANDARD
boot ia32 ia32_standard STANDARD
: > amdgpu.enable
mcopy -i config.fat amdgpu.enable ::amdgpu.enable
dd if=config.fat of=test.img bs=512 seek="$offset" count="$size" conv=notrunc status=none
boot x64 x64_marker AMDGPU
boot ia32 ia32_marker AMDGPU
cp --sparse=always test.img duplicate.img
boot ia32 ia32_clone AMBIGUOUS
echo DUAL_EFI_HYBRID_MENU_PASS
