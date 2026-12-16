#!/usr/bin/env bash
# Execute only in a disposable Debian 13 build VM/container with mount privileges.
set -Eeuo pipefail
[[ $EUID == 0 ]] || { echo "Requires root in disposable builder"; exit 64; }
[[ $# == 1 ]] || { echo "Usage: build.sh NEW_BUILD_DIRECTORY"; exit 64; }
src="$(cd "$(dirname "$0")/.." && pwd)"
mkdir "$1"
cd "$1"
lb config --mode debian --distribution trixie --architectures amd64 --binary-images iso-hybrid --archive-areas 'main contrib non-free-firmware' --debian-installer none --bootappend-live 'boot=live components persistence persistence-media=removable-usb username=aquarium' --apt-recommends true
mkdir -p config/package-lists config/includes.chroot/usr/local/lib/fishtank-squared config/includes.chroot/etc/systemd/system/getty@tty1.service.d config/includes.chroot/etc/profile.d config/hooks/live
cat > config/package-lists/aquarium.list.chroot <<'EOF'
live-boot live-config live-config-systemd linux-image-amd64 firmware-linux-free firmware-misc-nonfree
xserver-xorg xinit xterm openbox x11-xserver-utils mesa-utils libgl1-mesa-dri
wine wine64 util-linux ca-certificates pciutils
EOF
# Debian live-build does not expose --architectures-foreign.
# Install foreign packages inside the target chroot at build time, never at boot.
cat > config/hooks/live/0900-wine-multiarch.hook.chroot <<'EOF'
#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
dpkg --add-architecture i386
apt-get update
apt-get install -y wine32:i386 libgl1-mesa-dri:i386
apt-get clean
EOF
chmod +x config/hooks/live/0900-wine-multiarch.hook.chroot
cp "$src"/{install-ma3.sh,appliance-run.sh,diagnose.sh} config/includes.chroot/usr/local/lib/fishtank-squared/
cp "$src/live/log-session.sh" "$src/live/session.sh" config/includes.chroot/usr/local/lib/fishtank-squared/
cat > config/includes.chroot/etc/systemd/system/getty@tty1.service.d/autologin.conf <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin aquarium --noclear %I $TERM
EOF
cat > config/includes.chroot/etc/profile.d/fishtank-start.sh <<'EOF'
if [ "$(id -un)" = aquarium ] && [ "$(tty)" = /dev/tty1 ] && [ -z "${DISPLAY:-}" ]; then
  startx /usr/local/lib/fishtank-squared/session.sh -- :0
fi
EOF
chmod +x config/includes.chroot/usr/local/lib/fishtank-squared/session.sh
# Customize packaged bootloader templates, not unsupported lb config flags.
if [[ -d /usr/share/live/build/bootloaders ]]; then
  cp -a /usr/share/live/build/bootloaders config/
  find config/bootloaders -type f -name '*.cfg' -exec sed -i -E 's/^([[:space:]]*set timeout=).*/\15/; s/^([[:space:]]*timeout[[:space:]]+)[0-9]+/\150/I' {} +
  grep -RiE '^[[:space:]]*(set timeout=|timeout[[:space:]])' config/bootloaders || true
fi
mkdir -p config/includes.chroot/etc/systemd/{sleep.conf.d,logind.conf.d}
cat > config/includes.chroot/etc/systemd/sleep.conf.d/90-fishtank.conf <<'EOF'
[Sleep]
AllowSuspend=no
AllowHibernation=no
AllowSuspendThenHibernate=no
AllowHybridSleep=no
EOF
cat > config/includes.chroot/etc/systemd/logind.conf.d/90-fishtank.conf <<'EOF'
[Login]
IdleAction=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandlePowerKey=poweroff
EOF
lb build
sha256sum ./*.iso > SHA256SUMS
