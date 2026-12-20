#!/usr/bin/env python3
"""Reduce the frozen appliance base and verify the repacked filesystem."""
import filecmp
import hashlib
import lzma
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import re

def manifest(root):
    entries, links = {}, {}
    for path in sorted([root, *root.rglob("*")]):
        rel = str(path.relative_to(root))
        st = path.lstat()
        attrs = tuple((n, os.getxattr(path, n, follow_symlinks=False))
                      for n in sorted(os.listxattr(path, follow_symlinks=False)))
        data = None
        if stat.S_ISREG(st.st_mode):
            with path.open("rb") as f:
                data = hashlib.file_digest(f, "sha256").hexdigest()
            links.setdefault((st.st_dev, st.st_ino), []).append(rel)
        elif stat.S_ISLNK(st.st_mode):
            data = os.readlink(path)
        entries[rel] = (st.st_mode, st.st_uid, st.st_gid, st.st_mtime_ns,
                        st.st_rdev, attrs, data)
    return entries, sorted(tuple(v) for v in links.values() if len(v) > 1)

def trim(root):
    # Preserve locks, directories, dpkg's installed-package database and
    # apt's extended_states. No packages or runtime components are removed.
    targets = []
    lists = root / "var/lib/apt/lists"
    cache = root / "var/cache/apt"
    for directory in (lists, cache, cache / "archives"):
        if not directory.is_dir() or directory.is_symlink():
            raise RuntimeError(f"unexpected APT directory: {directory}")
    targets.extend(p for p in lists.iterdir() if p.name != "lock")
    targets.extend(cache / name for name in ("pkgcache.bin", "srcpkgcache.bin"))
    targets.extend((cache / "archives").glob("*.deb"))
    return remove_files(root, targets)

def remove_files(root, targets):
    removed = []
    for path in sorted(set(targets)):
        if not path.is_symlink() and path.is_file():
            st = path.stat()
            if st.st_nlink != 1:
                raise RuntimeError(f"unexpected hardlink: {path}")
            removed.append((str(path.relative_to(root)), st.st_size))
            unlink_preserving_parent(path)
    return removed

def unlink_preserving_parent(path):
    parent = path.parent.stat()
    path.unlink()
    os.utime(path.parent, ns=(parent.st_atime_ns, parent.st_mtime_ns))

def trim_catalogs(root):
    share = root / "usr/share"
    # gettext catalogs for the appliance's English UI and locale data for
    # Unicode, locale generation, and Wine remain. Keep i18n, licenses, and
    # the rest of each locale directory (including shared catalogs).
    catalogs = (
        catalog for catalog in (share / "locale").glob("*/LC_MESSAGES/*.mo")
        if not re.fullmatch(r"(en(?:[_@.].*)?|C(?:[._].*)?)",
                            catalog.parent.parent.name)
        and not catalog.parent.is_symlink()
        and not catalog.parent.parent.is_symlink()
        and not catalog.is_symlink()
        and catalog.stat().st_nlink == 1
    )
    return remove_files(root, catalogs)


def trim_mixed_network_firmware(root):
    # The containing Debian packages also provide audio, Bluetooth, camera,
    # crypto or video firmware. These directories belong to Ethernet and
    # Wi-Fi drivers exclusively and are independent of the other devices.
    firmware = root / "usr/lib/firmware"
    directories = (
        "rtl_nic", "rtlwifi", "rtw88", "rtw89", "mediatek/mt7996",
        "intel/ice", "liquidio",
    )
    targets = []
    for name in directories:
        directory = firmware / name
        if not directory.is_dir() or directory.resolve() != directory:
            continue
        targets.extend(path for path in directory.rglob("*") if not path.is_symlink()
                       and path.is_file() and path.stat().st_nlink == 1)
    return remove_files(root, targets)

def trim_generated_initrd(root, iso, work):
    # The boot menus load an ISO or installed-release initrd before mounting
    # this base. Remove the generated /boot copy only if it is byte-identical
    # to its versioned ISO counterpart. The standard Debian root alias points
    # at this runtime-inaccessible copy during boot and is generated too.
    alias = root / "initrd.img"
    unexpected = ("initrd.img.old", "boot/initrd.img", "boot/initrd.img.old")
    for archive in sorted((root / "boot").glob("initrd.img-*")):
        if not archive.is_file() or archive.is_symlink():
            continue
        if any(os.path.lexists(root / name) for name in unexpected):
            print(f"GUT_TUX_RETAINED_BOOT_ALIAS {archive.name}", flush=True)
            continue
        if os.path.lexists(alias) and (not alias.is_symlink() or
                                       os.readlink(alias) != str(archive.relative_to(root))):
            print(f"GUT_TUX_RETAINED_BOOT_ALIAS {archive.name}", flush=True)
            continue
        comparison = work / archive.name
        run("xorriso", "-osirrox", "on", "-indev", str(iso), "-extract",
            f"/live/{archive.name}", str(comparison))
        if filecmp.cmp(archive, comparison, shallow=False):
            yield from remove_files(root, [archive])
            if alias.is_symlink():
                size = alias.lstat().st_size
                unlink_preserving_parent(alias)
                yield str(alias.relative_to(root)), size
        else:
            print(f"GUT_TUX_RETAINED_NONIDENTICAL_BOOT_COPY {archive.name}", flush=True)

TESLA_GSP = "firmware-nvidia-tesla-535-gsp"
TESLA_GSP_DIRECTORY = "535.274.02"


def unused_tesla_gsp(root):
    """Require the frozen Nouveau stack and a separate, unused Tesla payload."""
    module_root = root / "usr/lib/modules"
    nouveau = list(module_root.glob("*/kernel/drivers/gpu/drm/nouveau/nouveau.ko.xz"))
    proprietary = [module for module in module_root.rglob("nvidia*.ko*")
                   if re.fullmatch(r"nvidia(?:[-_](?:drm|modeset|uvm|peermem))?\.ko(?:\..+)?", module.name)]
    if len(nouveau) != 1 or proprietary:
        return False
    firmware_dir = root / "usr/lib/firmware/nvidia"
    tesla = firmware_dir / TESLA_GSP_DIRECTORY
    indexes = [file for file in (root / "var/lib/dpkg/info").glob(f"{TESLA_GSP}*.list")
               if file.name in (f"{TESLA_GSP}.list", f"{TESLA_GSP}:amd64.list")]
    if len(indexes) != 1:
        return False
    listed = set(indexes[0].read_text().splitlines())
    blobs = {f"/usr/lib/firmware/nvidia/{TESLA_GSP_DIRECTORY}/{name}"
             for name in ("gsp_ga10x.bin", "gsp_tu10x.bin")}
    if {name for name in listed if name.startswith(f"/usr/lib/firmware/nvidia/{TESLA_GSP_DIRECTORY}/")} != blobs:
        return False
    if not tesla.is_dir() or any(not (root / name.lstrip("/")).is_file() for name in blobs):
        return False
    if any(path.is_symlink() and not path.is_relative_to(tesla)
           and path.resolve().is_relative_to(tesla) for path in firmware_dir.rglob("*")):
        return False
    module = lzma.decompress(nouveau[0].read_bytes())
    if any(ref in module for ref in (TESLA_GSP_DIRECTORY.encode(), b"gsp_ga10x.bin", b"gsp_tu10x.bin")):
        return False
    return all(
        (firmware_dir / gpu / "gsp/gsp-535.113.01.bin").is_file()
        and f"firmware=nvidia/{gpu}/gsp/gsp-535.113.01.bin".encode() in module
        for gpu in ("tu102", "ga102")
    )


def retained_nouveau_firmware(root):
    files, hardlinks = manifest(root / "usr/lib/firmware/nvidia")
    files = {name: value for name, value in files.items()
             if name != "." and name.split("/")[0] != TESLA_GSP_DIRECTORY}
    return files, hardlinks


def exact_purge(plan, names):
    return (set(re.findall(r"^Purg (\S+)", plan, re.M)) == set(names)
            and not re.search(r"^(Inst|Conf|Remv) ", plan, re.M))


def purge_unused_packages(root):
    # Exclude two optional firmware packages from redistributable images.
    # Keep the Bluetooth kernel stack and mixed storage/audio/graphics firmware.
    names = [
        "dhcpcd-base", "wget", "b43-fwcutter", "firmware-b43-installer",
        "firmware-b43legacy-installer", "firmware-ath9k-htc",
        "firmware-atheros", "firmware-bnx2", "firmware-bnx2x",
        "firmware-brcm80211", "firmware-carl9170", "firmware-ipw2x00",
        "firmware-iwlwifi", "firmware-libertas", "firmware-marvell-prestera",
        "firmware-myricom", "firmware-netronome", "firmware-netxen",
        "firmware-zd1211", "bluez-firmware", "dahdi-firmware-nonfree",
    ]
    # Keep ifupdown (loopback) and rsync (local copying), even though
    # APT permits removing them. Preserve mixed-purpose firmware.
    nouveau_before = None
    if unused_tesla_gsp(root):
        nouveau_before = retained_nouveau_firmware(root)
        names.append(TESLA_GSP)
    else:
        print("GUT_TUX_TESLA_FIRMWARE_RETAINED", flush=True)
    cmd = ["chroot", str(root), "/usr/bin/apt-get"]
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", LC_ALL="C")
    plan = subprocess.check_output(cmd + ["-s", "purge", *names], env=env, text=True)
    if nouveau_before is not None and not exact_purge(plan, names):
        print(plan, flush=True)
        print("GUT_TUX_TESLA_FIRMWARE_RETAINED_DEPENDENCY_CLOSURE", flush=True)
        names.remove(TESLA_GSP)
        nouveau_before = None
        plan = subprocess.check_output(cmd + ["-s", "purge", *names], env=env, text=True)
    # Only remove the standalone ping tool if the rest of the closure is unchanged.
    extra = names + ["iputils-ping"]
    attempt = subprocess.run(cmd + ["-s", "purge", *extra], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if attempt.returncode == 0 and exact_purge(attempt.stdout, extra):
        names, plan = extra, attempt.stdout
        print("GUT_TUX_PING_EXACT_PURGE", flush=True)
    else:
        print("GUT_TUX_PING_RETAINED_DEPENDENCIES", flush=True)
    # Two Wi-Fi-only packages still present in Live 49834274976. Never
    # remove a dependent kernel, device driver or mixed firmware package.
    for wifi in ("atmel-firmware", "wireless-regdb"):
        extra = names + [wifi]
        attempt = subprocess.run(cmd + ["-s", "purge", *extra], env=env, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if attempt.returncode == 0 and exact_purge(attempt.stdout, extra):
            names, plan = extra, attempt.stdout
            print("GUT_TUX_WIFI_EXACT_PURGE", wifi, flush=True)
        else:
            print("GUT_TUX_WIFI_RETAINED", wifi, flush=True)
    print(plan, flush=True)
    assert exact_purge(plan, names), "unexpected apt purge closure"
    policy = root / "usr/sbin/policy-rc.d"
    assert not policy.exists() and not policy.is_symlink(), "existing policy-rc.d"
    policy.write_text("#!/bin/sh\nexit 101\n")
    policy.chmod(0o755)
    try:
        subprocess.run(cmd + ["-y", "--no-download", "purge", *names], env=env, check=True)
        subprocess.run(cmd + ["check"], env=env, check=True)
        audit = subprocess.check_output(["chroot", str(root), "dpkg", "--audit"], env=env, text=True)
        assert not audit.strip(), audit
    finally:
        policy.unlink()
    if nouveau_before is not None:
        assert retained_nouveau_firmware(root) == nouveau_before, "retained NVIDIA firmware changed"
        print("GUT_TUX_TESLA_PURGE_NOUVEAU_FIRMWARE_UNCHANGED", flush=True)
    print("GUT_TUX_NETWORK_PURGE_PASS", flush=True)

def run(*args):
    subprocess.run(args, check=True)

def main(source, output):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise RuntimeError("refusing to overwrite existing output")
    with tempfile.TemporaryDirectory(prefix="gut-tux-") as directory:
        work = Path(directory)
        original, root, verify = work / "base.squashfs", work / "root", work / "verify"
        run("xorriso", "-osirrox", "on", "-indev", str(source), "-extract",
            "/live/filesystem.squashfs", str(original))
        run("unsquashfs", "-strict-errors", "-processors", "2", "-d", str(root), str(original))
        before, before_links = manifest(root)
        removed = trim(root)
        assert removed, "no generated APT files found"
        for name, size in removed:
            print(f"GUT_TUX_REMOVED {size} {name}", flush=True)
            del before[name]
        assert manifest(root) == (before, before_links), "unexpected APT data change"
        purge_unused_packages(root)
        before, before_links = manifest(root)
        cleanup = trim_catalogs(root)
        cleanup.extend(trim_mixed_network_firmware(root))
        cleanup.extend(trim_generated_initrd(root, source, work))
        for name, size in cleanup:
            print(f"GUT_TUX_REMOVED {size} {name}")
            del before[name]
        assert manifest(root) == (before, before_links), "unexpected catalog, firmware or generated boot file change"
        removed.extend(cleanup)
        # SquashFS stores whole-second mtimes; package maintainer scripts
        # create/update directories and files with subsecond timestamps.
        # Normalize only that unrepresentable precision before repacking.
        for path in [root, *root.rglob("*")]:
            st = path.lstat()
            if st.st_mtime_ns % 1_000_000_000:
                os.utime(path, ns=(st.st_atime_ns,
                         st.st_mtime_ns // 1_000_000_000 * 1_000_000_000),
                         follow_symlinks=False)
        before, before_links = manifest(root)
        run("mksquashfs", str(root), str(output), "-noappend", "-processors", "2",
            "-mem", "512M", "-comp", "xz", "-b", "524288", "-no-progress")
        run("unsquashfs", "-strict-errors", "-processors", "2", "-d", str(verify), str(output))
        actual, actual_links = manifest(verify)
        if (actual, actual_links) != (before, before_links):
            for name in sorted(set(before) | set(actual)):
                if before.get(name) != actual.get(name):
                    old, new = before.get(name), actual.get(name)
                    fields = ("mode", "uid", "gid", "mtime", "device", "xattrs", "data")
                    delta = [field for field, a, b in zip(fields, old or (), new or ()) if a != b]
                    print(f"GUT_TUX_VERIFY_DIFF {name}: {delta if old and new else 'missing/extra'}")
            assert actual_links == before_links, "repacked hardlinks differ"
            raise AssertionError("repacked filesystem differs")
        print(f"GUT_TUX_REMOVED_LOGICAL_BYTES={sum(size for _, size in removed)}")
        print(f"GUT_TUX_BASE_BEFORE_BYTES={original.stat().st_size}")
        print(f"GUT_TUX_BASE_AFTER_BYTES={output.stat().st_size}")
        assert output.stat().st_size < original.stat().st_size, "no base size reduction"
        run("bash", str(Path(__file__).with_name("release-packages.sh")),
            "base", str(verify / "var/lib/dpkg"))
        print("GUT_TUX_BASE_METADATA_CONTENT_PASS", flush=True)

if __name__ == "__main__":
    main(*sys.argv[1:])
