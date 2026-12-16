#!/bin/bash
# Engineering fixture: package the qualified appliance on disposable NVMe.
# The operator-facing writer and upgrade-media paths remain separate.
set -Eeuo pipefail
source_image=$1
out=$2
frozen=$3
package_only=${INSTALL_PACKAGE_ONLY:-0}
mkdir -p "$out"
cd "$out"
source_sha=${INSTALL_SOURCE_SHA:-f857f98311325a8711856425df21d2988d7557913ec4196ff1fe8ed7e34375cd}
printf '%s  %s\n' "$source_sha" "$source_image" | sha256sum -c -
mkdir -p os/releases incoming patch/usr/local/lib/fishtank-squared
slot="$PWD/incoming"
for name in vmlinuz initrd.img filesystem.squashfs zz-fishtank-demo.squashfs; do
    xorriso -osirrox on -indev "$source_image" -extract "/live/$name" "$slot/$name"
done
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 ]]; then
    bash /src/installer/reuse-base-firmware.sh "$slot/filesystem.squashfs" "$slot/zz-fishtank-demo.squashfs"
fi
# The candidate appends a gzip firmware member after the frozen zstd
# initramfs. Check the original archive only after matching its exact bytes.
xorriso -osirrox on -indev "$frozen" -extract /live/initrd.img "$PWD/frozen-initrd"
cmp -n "$(stat -c %s frozen-initrd)" frozen-initrd "$slot/initrd.img"
# Gut Tux Live boots the original archive. Rebuild the installed-only early
# AMD member from the same verified firmware package used by the Live builder.
if cmp -s frozen-initrd "$slot/initrd.img"; then
    (cd /graphics && sha256sum -c SHA256SUMS)
    debs=(/graphics/debs/firmware-amd-graphics_*.deb)
    test "${#debs[@]}" -eq 1
    dpkg-deb -x "${debs[0]}" early-source
    firmware=usr/lib/firmware
    test -d "early-source/$firmware/amdgpu"
    mkdir -p "early-amd/$firmware"
    cp -a "early-source/$firmware/amdgpu" "early-amd/$firmware/"
    (cd early-amd && find usr -print0 | cpio --null --quiet -o -H newc | gzip -1) >> "$slot/initrd.img"
    test "$(stat -c %s "$slot/initrd.img")" -gt "$(stat -c %s frozen-initrd)"
    echo GUT_TUX_INSTALLED_INITRD_FIRMWARE_RESTORED
fi
lsinitramfs frozen-initrd > initrd-files.txt
missing_modules=0
for module in mmc_core mmc_block sdhci sdhci_acpi; do
    filename=${module//_/[-_]}
    if grep -Eq "/${filename}\.ko(\.[[:alnum:]]+)?$" initrd-files.txt; then
        printf 'INSTALL_AUTHENTIC_INITRD_MODULE=%s\n' "$module"
    else
        printf 'INSTALL_AUTHENTIC_INITRD_MODULE_MISSING=%s\n' "$module"
        missing_modules=1
    fi
done
lib=patch/usr/local/lib/fishtank-squared
if [[ $package_only == 0 ]]; then
mkdir -p patch/etc/systemd/system/multi-user.target.wants patch/etc/systemd/system
cat > patch/etc/systemd/system/fishtank-install-diagnostic.service <<'UNIT'
[Unit]
Description=Disposable installed medium diagnostic
After=fishtank-config.service getty@tty1.service
[Service]
Type=oneshot
ExecStart=/usr/local/lib/fishtank-squared/installed-diagnostic.sh boot
RemainAfterExit=yes
ExecStop=/usr/local/lib/fishtank-squared/installed-diagnostic.sh shutdown
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
UNIT
cat > "$lib/installed-diagnostic.sh" <<'DIAG'
#!/bin/bash
printf '\nINSTALL_DIAGNOSTIC=%s\n' "$1"
cat /run/fishtank-config-status
printf 'INSTALL_EFI_SIZE=%s\n' "$(cat /sys/firmware/efi/fw_platform_size)"
sed -nE 's@^.*live-media-path=([^ ]+).*$@INSTALL_LIVE_GENERATION=\1@p' /proc/cmdline
findmnt -rn -t ext4,vfat -o TARGET,MAJ:MIN,FSTYPE,OPTIONS
python3 -I /usr/local/lib/fishtank-squared/registration-transport-v4.py census
for unit in getty@tty1.service systemd-user-sessions.service; do
    printf 'INSTALL_UNIT=%s\n' "$unit"
    systemctl show "$unit" -p LoadState -p ActiveState -p SubState -p Result -p ExecMainStatus
    journalctl -b -u "$unit" -n 12 --no-pager -o cat || true
done
printf 'INSTALL_DESKTOP_PROCESSES\n'
ps -eo tty,user,comm | grep -E 'TTY|tty1|Xorg|openbox|wine' || true
for log in /var/log/Xorg.0.log /home/aquarium/.local/share/xorg/Xorg.0.log; do
    if [[ -r $log ]]; then grep -E '\(EE\)|Connected|Using VT' "$log" | tail -18 || true; fi
done
DIAG
chmod 755 "$lib/installed-diagnostic.sh"
ln -s ../fishtank-install-diagnostic.service patch/etc/systemd/system/multi-user.target.wants/
fi

cp /src/live/registration-transport-v4.py "$lib/"
install -m 755 /src/live/export-config-log-v4-commercial.sh "$lib/export-config-log.sh"
install -d patch/usr/local/lib/fishtank-deployment
install -m 644 /src/installer/{releases,publish_deployment}.py patch/usr/local/lib/fishtank-deployment/
cp /src/installer/mount-installed-config.sh "$lib/mount-config.sh"
chmod 755 "$lib/mount-config.sh"
for name in session-supervisor-v4.py provision-v4-preview.sh session-v4-commercial-entry.sh; do
    source="/src/live/$name"
    file=$name
    if [[ $file == session-v4-commercial-entry.sh ]]; then file=session.sh; fi
    sed 's/CONFIG_SAME_USB_READONLY_MOUNT_PASS/CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS/g' "$source" > "$lib/$file"
    chmod --reference="$source" "$lib/$file"
done
# Wait for systemd's proof before the desktop touches persistent state.
sed -i '/^bash "\$lib\/log-session.sh" &$/d
         /^if \[\[ -r \/run\/fishtank-config-status \]\]; then$/i \
[[ $current == CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS ]] || exit 64\n\
bash "$lib/log-session.sh" &' "$lib/session.sh"
grep -Fq '[[ $current == CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS ]] || exit 64' "$lib/session.sh"
bash -n "$lib/session.sh"
# The source entry is stored as 0644 in Git. startx executes the appliance
# copy directly, so its overlay must retain the shipped mode of 0755.
chmod 755 "$lib/session.sh"
# The Settings app (Ctrl+Alt+F) ships on Live (Dec 2026) and on every install;
# the patch keeps installs on the current copy. Distribution media alone get
# the owner-supplied MA3 setup screens (distribution-setup marker).
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 || ${INSTALL_ONLY:-0} == 1 ]]; then
    bash /src/installer/prototype-overlay.sh patch
fi
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 || ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    touch patch/usr/local/lib/fishtank-squared/distribution-setup
fi
mksquashfs patch "$slot/zzz-fishtank-installed.squashfs" -noappend -all-root -processors 2 -mem 128M -comp xz -no-progress
unsquashfs -ll "$slot/zzz-fishtank-installed.squashfs" usr/local/lib/fishtank-squared/session.sh |
    grep -E '^-rwxr-xr-x .*[/]session\.sh$'
xorriso -indev "$source_image" -report_system_area plain > usb-layout.txt
read -r source_state source_state_size < <(awk '/GPT start and size/ && $6==3 {print $7,$8}' usb-layout.txt)
read -r source_cfg source_cfg_size < <(awk '/GPT start and size/ && $6==4 {print $7,$8}' usb-layout.txt)
test "$source_state_size" = 4194304
test "$source_cfg_size" = 262144
dd if="$source_image" of=state.ext4 bs=512 skip="$source_state" count="$source_state_size" conv=sparse status=none
if [[ ${INSTALL_DISTRIBUTION:-0} == 1 || ${GUT_TUX_INSTALLER:-0} == 1 ]]; then
    test "$package_only" = 1
    state_dir=/home/aquarium/.local/share/fishtank-squared
    debugfs -R "stat $state_dir/install-transaction.txt" state.ext4 2>&1 | grep -F 'File not found'
    for folder in system32 syswow64; do
        debugfs -R "ls $state_dir/prefix/drive_c/windows/$folder" state.ext4 > runtime-list.txt
        ! grep -Eiq 'MarineAquarium3|SereneScreen' runtime-list.txt || exit 1
    done
    bash /src/installer/make-distribution-config.sh config.fat
else
    dd if="$source_image" of=config.fat bs=512 skip="$source_cfg" count="$source_cfg_size" conv=sparse status=none
    test "$(mtype -i config.fat ::license.txt | wc -c)" = 0
fi
if [[ $package_only == 0 ]]; then
    printf '[provisioning]\r\naccept_eula=true\r\nregistration=demo\r\n[preferences]\r\ncrystal=digital_clock\r\nfish=one_each\r\nrotation=normal\r\ndisplay_mask=circle\r\ndisplay_mask_size=85\r\n' > synthetic.ini
    mcopy -o -i config.fat synthetic.ini ::settings.ini
fi
esp_guid=96be0af3-9c3e-44ae-9445-70c986913a8b
os_guid=004e22f0-eee8-47d9-a62c-957c2ab7aca4
state_guid=f34260c9-b61e-40df-9b16-75c67c1eaed0
cfg_guid=aed63c22-1dec-4602-bd4d-a04b63878a99
os_uuid=c4a61fe8-d584-49bf-b3dd-f5a04bf136ff
state_label=ft-${state_guid%%-*}
tune2fs -L "$state_label" state.ext4
PYTHONPATH=/src/installer python3 - "$os_uuid" "$esp_guid" "$os_guid" "$state_guid" "$cfg_guid" "$state_label" "$package_only" <<'PY_BOOT'
import hashlib
import json
from pathlib import Path
import sys

from installed_grub import generation, menu
from releases import INSTALLED_OVERLAY, MANIFEST, PAYLOAD, STATE_ABI

filesystem, esp_id, os_id, state_id, config_id, state_label, package_only = sys.argv[1:]
incoming = Path("incoming")
files = {}
for name in (*PAYLOAD, INSTALLED_OVERLAY):
    path = incoming / name
    with path.open("rb") as file:
        files[name] = {"size": path.stat().st_size, "sha256": hashlib.file_digest(file, "sha256").hexdigest()}
metadata = json.dumps({"schema": 1, "state_abi": STATE_ABI, "files": files}, sort_keys=True).encode()
release = hashlib.sha256(metadata).hexdigest()
(incoming / MANIFEST).write_bytes(metadata)
partitions = {"efi": esp_id, "releases": os_id, "state": state_id, "config": config_id}
commands = generation(release, partitions, state_label)
if package_only == "0":
    commands = commands.replace(" quiet ", " console=ttyS0,115200 console=tty0 ", 1)
(incoming / "boot.cfg").write_text(commands)
root = Path("os")
incoming.rename(root / "releases" / release)
(root / "active").symlink_to("releases/" + release)
layout = {"schema": 1, "state_abi": STATE_ABI, "identity": filesystem, "partitions": partitions}
(root / "fishtank-install.json").write_text(json.dumps(layout))
terminal = "serial --speed=115200\nterminal_output console serial\n" if package_only == "0" else ""
Path("grub.cfg").write_text(terminal + menu(filesystem))
print("INSTALL_AUTHENTIC_RELEASE=" + release)
PY_BOOT
grub-script-check grub.cfg
grub-script-check os/active/boot.cfg
truncate -s 64M esp.fat
mkfs.fat -F 32 esp.fat
mmd -i esp.fat ::/EFI ::/EFI/BOOT
for firmware in x64 ia32; do
    case $firmware in
        x64) platform=x86_64-efi; loader=BOOTX64.EFI ;;
        ia32) platform=i386-efi; loader=BOOTIA32.EFI ;;
    esac
    if [[ $firmware == x64 && ${INSTALL_SIGNED_BOOT:-0} == 1 ]]; then
        # Secure Boot (2026-12-04): Debian's Microsoft-signed shim chainloads
        # Debian's signed monolithic GRUB, which verifies the Debian-signed
        # kernel. The same menu is read from \EFI\debian (the signed image's
        # prefix) and \EFI\BOOT ($cmdpath). No IA32 signed shim exists, so
        # 32-bit UEFI keeps the standalone loader below.
        shim=/usr/lib/shim/shimx64.efi.signed
        grub=/usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed
        mm=/usr/lib/shim/mmx64.efi.signed
        test -f "$shim" && test -f "$grub"
        cp "$shim" BOOTX64.EFI
        cp "$grub" grubx64.efi
        grep -v '^insmod ' grub.cfg > signed-grub.cfg
        grub-script-check signed-grub.cfg
        mmd -i esp.fat ::/EFI/debian
        mcopy -i esp.fat BOOTX64.EFI grubx64.efi ::/EFI/BOOT/
        mcopy -i esp.fat signed-grub.cfg ::/EFI/BOOT/grub.cfg
        mcopy -i esp.fat signed-grub.cfg ::/EFI/debian/grub.cfg
        if [[ -f $mm ]]; then cp "$mm" mmx64.efi; mcopy -i esp.fat mmx64.efi ::/EFI/BOOT/; fi
        printf 'INSTALL_SIGNED_BOOT_CHAIN=%s\n' "$(sha256sum BOOTX64.EFI grubx64.efi | awk '{print substr($1,1,12)}' | paste -sd,)"
        continue
    fi
    grub-mkstandalone -O "$platform" --fonts="" --locales="" \
        --modules="part_gpt ext2 search_fs_uuid linux normal serial" \
        -o "$loader" "boot/grub/grub.cfg=grub.cfg"
    mcopy -i esp.fat "$loader" ::/EFI/BOOT/
done
# Release filesystem sized to its content (2026-12-04): room for the release
# plus one incoming release and staging (layout.py's 2 x release + 256 MiB),
# with 5% ext4 overhead, instead of a flat 5 GiB. Minimum disk ~6.4 GB, which
# fits the HP t520's 8 GB module.
release_content=$(du -sb os | cut -f1)
os_bytes=$(( ((2 * release_content + 268435456) * 105 / 100 + 1048575) / 1048576 * 1048576 ))
truncate -s "$os_bytes" os.ext4
printf 'INSTALL_RELEASE_FS_MIB=%s\n' "$(( os_bytes / 1048576 ))"
mkfs.ext4 -q -F -U "$os_uuid" -d os os.ext4
PYTHONPATH=/src/installer python3 - "$package_only" <<'PARTITIONS'
import json
from pathlib import Path
import sys

import install_package
from layout import GIB
from partitioned_disk import prepare, write_layout

root = Path(".")
layout = json.loads(Path("os/fishtank-install.json").read_text())
layout["partitions"]["bios"] = "a54b8462-70c5-47e7-95a7-63f39b8f22e0"
release = json.loads(Path("os/active/manifest.json").read_text())
release_bytes = sum(entry["size"] for entry in release["files"].values())
pin = install_package.build(root, layout["identity"], layout["partitions"], release_bytes)
Path("install-package.sha256").write_text(pin + "\n")
package = install_package.read(root, pin)
print("INSTALL_AUTHENTIC_PARTITION_PACKAGE_PIN=" + pin)
if sys.argv[1] == "1":
    sys.exit(0)
capacity = 8 * GIB
with prepare(capacity, package.payloads, package.release_bytes, package.identity, package.partition_ids) as prepared:
    partitions, primary, backup, jobs = prepared
    with Path("installed.raw").open("x+b") as target:
        target.truncate(capacity)
        write_layout(target, capacity, primary, backup, jobs)
    state = next(partition for partition in partitions if partition.role == "state")
    Path("state-offset.txt").write_text(f"{state.first} {package.payloads['state'].size // 512}\n")
PARTITIONS
if [[ $package_only == 1 ]]; then
    ((missing_modules == 0))
    exit
fi
echo INSTALL_AUTHENTIC_NVME_LAYOUT_READY
phase=guest-demo
if [[ ${INSTALL_DISCOVERY:-0} == 1 ]]; then phase=installed-discovery; fi
report_serial() {
    if [[ -r boot/serial.log ]]; then
        sed -n '/^INSTALL_DIAGNOSTIC=boot/,+54p; /^INSTALL_DIAGNOSTIC=shutdown/,+54p' boot/serial.log
        tail -25 boot/serial.log
    fi
}
trap report_serial ERR
PROBE_NVME=1 PROBE_VGA_SIZE=1280x800 PROBE_UNATTENDED=1 PROBE_COMBINED="$PWD/installed.raw" PROBE_PHASE="$phase" PROBE_OUTPUT="$PWD/boot" python3 /src/live/boot-probe.py
if [[ -n ${INSTALL_EVIDENCE:-} ]]; then
    frames=(boot/screen-*.ppm)
    if [[ $phase == guest-demo ]]; then frames+=(boot/guest-demo-*.ppm); fi
    python3 -I /src/live/ppm-to-png-v4.py 2 "$INSTALL_EVIDENCE" "${frames[@]}"
fi
read -r state_offset state_sectors < state-offset.txt
dd if=installed.raw of=after.ext4 bs=512 skip="$state_offset" count="$state_sectors" conv=sparse status=none
state=/home/aquarium/.local/share/fishtank-squared
debugfs -R "ls -l $state" after.ext4 | sed -n '1,24p'
for record in config-mount-stage install-status demo-submission v4-launch v4-prepare; do
    debugfs -R "cat $state/$record.txt" after.ext4 > "$record.txt"
    cat "$record.txt"
done
grep -Fxq CONFIG_SAME_INSTALL_READONLY_MOUNT_PASS config-mount-stage.txt
case ${PROBE_FIRMWARE:-x64} in
    x64) expected_efi=64 ;;
    ia32) expected_efi=32 ;;
esac
tr -d '\r' < boot/serial.log | grep -Fx "INSTALL_EFI_SIZE=$expected_efi"
if [[ $phase == installed-discovery ]]; then
    echo INSTALL_AUTHENTIC_BOOT_PROVENANCE_AND_SESSION_PASS
    exit
fi
grep -Fxq INSTALL_COMPLETE install-status.txt
grep -Fxq DEMO_SUBMISSION_EXIT=0 demo-submission.txt
test "$(grep -c '^DEMO_SUBMISSION_SENT_ONCE$' demo-submission.txt)" = 1
grep -Fxq V4_NATIVE_LAUNCH_STARTED v4-launch.txt
test "$(sha256sum boot/guest-demo-{120,180,240}.ppm | cut -d ' ' -f 1 | sort -u | wc -l)" = 3
python3 -I /src/live/frame-stats-v4.py boot/guest-demo-{120,180,240}.ppm
python3 -I /src/live/mask-frame-check-v4.py boot/guest-demo-{120,180,240}.ppm
echo INSTALL_AUTHENTIC_NVME_DEMO_PASS
((missing_modules == 0))
if [[ ${INSTALL_UPGRADE_PROBE:-0} == 1 ]]; then
    bash /src/installer/test-authentic-upgrade.sh "$source_image" "$source_sha" "$frozen"
fi
