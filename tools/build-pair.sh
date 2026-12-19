#!/bin/bash
# Isolated assembly only. Never run a real disk writer or ingest owner settings.
set -Eeuo pipefail
umask 077
if [[ $# != 3 || ! $3 =~ ^[a-f0-9]{12}$ ]]; then
    echo 'Usage: bash tools/build-pair.sh BASE_DIRECTORY NEW_OUTPUT_DIRECTORY REVISION_12_HEX' >&2
    exit 64
fi
root=$(cd "$(dirname "$0")/.." && pwd -P)
iso=$(realpath -e "$1")
work=$(realpath -m "$2")
short=$3
[[ $(uname -m) == x86_64 && -d $iso && ! -e $work && ! -L $2 ]]
[[ -f $iso/live-image-amd64.hybrid.iso && ! -L $iso/live-image-amd64.hybrid.iso ]]
[[ "$iso$work$root" != *:* && "$work/" != "$iso/"* && "$work/" != "$root/src/"* && "$work/" != "$root/tools/"* ]]
(cd "$iso" && sha256sum -c SHA256SUMS)
ISO_SHA256=$(sha256sum "$iso/live-image-amd64.hybrid.iso" | cut -d' ' -f1)
export ISO_SHA256
echo "ISO_SHA256=$ISO_SHA256"
test "$(df -B1 --output=avail "$(dirname "$work")" | tail -1)" -gt 65000000000
mkdir "$work"
cd "$work"
mkdir vm input graphics live installer
caps=(--cpus=2 --memory=3g --pids-limit=256 --security-opt=no-new-privileges --cap-drop=ALL --cap-add=CHOWN --cap-add=DAC_OVERRIDE --cap-add=FOWNER --cap-add=SETGID --cap-add=SETUID --cap-add=SYS_CHROOT)
common=(-v "$root/src:/src:ro" -v "$root/tools:/tools:ro" -v "$iso:/release:ro")
docker pull debian:13
image=$(docker image inspect debian:13 --format '{{.Id}}')
echo "BUILDER=$image"
docker run --rm "${caps[@]}" "${common[@]}" -v "$work/graphics:/graphics" "$image" bash -ec '
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends curl ca-certificates binutils gcc-mingw-w64-i686 xorriso squashfs-tools
  bash /src/live/graphics-payload-v4.sh /graphics /src/live /release
'
GRAPHICS_SHA256=$(sha256sum graphics/SHA256SUMS | cut -d' ' -f1)
echo "GRAPHICS_SHA256=$GRAPHICS_SHA256"
cd vm
cat > start <<'EOF'
#!/bin/bash
set -euo pipefail
exec </dev/console >/dev/console 2>&1
trap 'echo STATE_TEST_EXIT; /bin/busybox poweroff -f' EXIT
mountpoint -q /proc || mount -t proc proc /proc
mountpoint -q /sys || mount -t sysfs sysfs /sys
mkdir -p /dev/shm /dev/pts /tmp/.X11-unix /run
chmod 1777 /tmp /tmp/.X11-unix
ln -sfn /proc/self/fd /dev/fd
mountpoint -q /dev/shm || mount -t tmpfs -o mode=1777 tmpfs /dev/shm
mountpoint -q /dev/pts || mount -t devpts devpts /dev/pts
hostname fish3
echo VM_READY
state=/home/aquarium/.local/share/fishtank-squared
install -d -o aquarium -g aquarium -m 700 "$state"
mount -t tmpfs -o size=2g,uid=1000,gid=1000,mode=0700 tmpfs "$state"
Xvfb :77 -nolisten tcp -screen 0 1024x768x24 &
for i in {1..40}; do test -S /tmp/.X11-unix/X77 && break; sleep 0.25; done
test -S /tmp/.X11-unix/X77
export HOME=/home/aquarium DISPLAY=:77 USER=aquarium LOGNAME=aquarium
cd "$HOME"
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
setpriv --reuid=1000 --regid=1000 --clear-groups bash /tools/prepare-state.sh /tmp/wine-prepared.ext4
test "$(stat -c%s /tmp/wine-prepared.ext4)" = 2147483648
sync
echo CLEAN_WINE_STATE_PASS
EOF
cid=$(docker create "${caps[@]}" -v "$PWD:/transfer" -v "$root/src:/src-input:ro" -v "$root/tools:/tools-input:ro" "$image" bash -ec '
  dpkg --add-architecture i386
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends wine=10.0~repack-6 wine64=10.0~repack-6 wine32:i386=10.0~repack-6 libgl1-mesa-dri:amd64=25.0.7-2+deb13u1 libgl1-mesa-dri:i386=25.0.7-2+deb13u1 e2fsprogs util-linux xvfb xauth fonts-wine linux-image-amd64 initramfs-tools busybox kmod
  useradd -m -u 1000 aquarium
  cp -r /src-input /src
  cp -r /tools-input /tools
  cp /boot/vmlinuz-* /transfer/kernel
  cp /boot/initrd.img-* /transfer/initrd
  install -m 755 /transfer/start /review.sh
  mkdir -p /dev/shm /dev/pts
')
trap 'docker rm -f "$cid" >/dev/null || true' EXIT
docker start -a "$cid"
test -s initrd
docker export "$cid" > guest.tar
docker rm "$cid"
trap - EXIT
docker run --rm "${caps[@]}" -v "$PWD:/vm" "$image" bash -ec '
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends e2fsprogs qemu-system-x86
  mkdir /guest
  tar --numeric-owner --exclude="dev/*" -xf /vm/guest.tar -C /guest
  mkdir -p /guest/dev
  truncate -s 10G /tmp/root.ext4
  mkfs.ext4 -F -q -d /guest /tmp/root.ext4
  set -o pipefail
  timeout -k 15 1000 qemu-system-x86_64 -accel tcg,thread=multi -cpu max -smp 2 -m 2240 -nic none -display none -monitor none -serial stdio -no-reboot -kernel /vm/kernel -initrd /vm/initrd -append "root=/dev/vda rw console=ttyS0 init=/review.sh panic=3 quiet" -drive file=/tmp/root.ext4,format=raw,if=virtio | tee /vm/vm.log
  grep -q "^CLEAN_WINE_STATE_PASS" /vm/vm.log
  debugfs -R "dump /tmp/wine-prepared.ext4 /vm/prepared" /tmp/root.ext4
  test "$(stat -c%s /vm/prepared)" = 2147483648
  e2fsck -fn /vm/prepared
'
rm guest.tar
mv prepared ../input/wine-prepared.ext4
cd ..
STATE_SHA256=$(sha256sum input/wine-prepared.ext4 | cut -d' ' -f1)
echo "STATE_SHA256=$STATE_SHA256"
export STATE_SHA256 GRAPHICS_SHA256
docker run --rm "${caps[@]}" --cap-add=MKNOD --cap-add=SETFCAP --cap-add=FSETID \
    "${common[@]}" -v "$work/graphics:/graphics:ro" -v "$work/input:/input:ro" \
    -v "$work/live:/output" -e GRAPHICS_SHA256 -e ISO_SHA256 -e STATE_SHA256 \
    "$image" bash /tools/assemble.sh live "$short"
source="$work/live/fish3-live-$short.img"
[[ -f $source && ! -L $source ]]
LIVE_SHA256=$(sha256sum "$source" | cut -d' ' -f1)
export LIVE_SHA256
docker run --rm "${caps[@]}" "${common[@]}" -v "$work/graphics:/graphics:ro" \
    -v "$source:/input/live.img:ro" -v "$work/installer:/output" \
    -e GRAPHICS_SHA256 -e ISO_SHA256 -e LIVE_SHA256 \
    "$image" bash /tools/assemble.sh installer "$short"
sha256sum live/fish3-live-* installer/fish3-installer-* | tee SHA256SUMS
echo 'Assembly complete. These images still require VM and hardware qualification.'
