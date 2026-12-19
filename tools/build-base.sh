#!/bin/bash
# Run only inside a fresh, disposable x86-64 Linux VM. See BUILD.md.
set -Eeuo pipefail
umask 077
if [[ $# != 1 || $(uname -m) != x86_64 || $EUID == 0 ]]; then
    echo 'Usage: bash tools/build-base.sh NEW_WORK_DIRECTORY (as a non-root VM user)' >&2
    exit 64
fi
root=$(cd "$(dirname "$0")/.." && pwd -P)
work=$(realpath -m -- "$1")
[[ -f $root/src/live/build.sh && ! -L $1 && ! -e $work && "$work/" != "$root/"* ]]
test "$(df -B1 --output=avail "$(dirname "$work")" | tail -1)" -gt 25000000000
mkdir -- "$work"
cd "$work"
# Keep the VM work area private, but use normal system file modes in the guest.
umask 022
df -h .
mkdir guest
docker pull debian:13
cid=$(docker create debian:13 bash -ec '
  apt-get update -qq
  export DEBIAN_FRONTEND=noninteractive
  apt-get install -y live-build debootstrap xorriso grub-pc-bin grub-efi-amd64-bin isolinux syslinux-common ca-certificates squashfs-tools dosfstools mtools cpio gzip xz-utils zstd file rsync
  apt-get clean
')
trap 'docker rm -f "$cid" >/dev/null || true' EXIT
docker start -a "$cid"
docker export "$cid" | sudo tar --numeric-owner -xf - -C guest
docker rm "$cid"
trap - EXIT
sudo cp -r "$root/src" guest/src
sudo cp --remove-destination -L /etc/resolv.conf guest/etc/resolv.conf
cat > isolated.sh <<'SH'
set -euo pipefail
cd guest
mount -t proc proc proc
mount -t sysfs -o ro sysfs sys
mount -t tmpfs tmpfs dev
mkdir dev/pts dev/shm
mount -t devpts -o newinstance,ptmxmode=0666 devpts dev/pts
for dev in null zero full random urandom tty; do cp -a "/dev/$dev" dev/; done
ln -s pts/ptmx dev/ptmx
ln -s /proc/self/fd dev/fd
ln -s /proc/self/fd/0 dev/stdin
ln -s /proc/self/fd/1 dev/stdout
ln -s /proc/self/fd/2 dev/stderr
chroot . /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C DEBIAN_FRONTEND=noninteractive bash /src/live/build.sh /build
cd build
sha256sum -c SHA256SUMS
test -s live-image-amd64.hybrid.iso
cat SHA256SUMS
echo CLEAN_BASE_ISO_PASS
SH
sudo unshare --mount --propagation private --pid --fork bash isolated.sh > build.log 2>&1 || { tail -70 build.log; df -h .; exit 1; }
tail -15 build.log
sudo chroot guest /usr/bin/xorriso -indev /build/live-image-amd64.hybrid.iso -find /live -type f -exec lsdl --
df -h .
mkdir transfer
sudo test -s guest/build/live-image-amd64.hybrid.iso
sudo mv guest/build/live-image-amd64.hybrid.iso transfer/
sudo chmod 644 transfer/live-image-amd64.hybrid.iso
cd transfer
sha256sum live-image-amd64.hybrid.iso > SHA256SUMS
sha256sum -c SHA256SUMS
echo "Transfer only the ISO and checksum file in $PWD to the assembly VM."
