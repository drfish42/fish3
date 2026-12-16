#!/bin/bash
# Qualify the same raw image and standard archive the owner will receive.
set -Eeuo pipefail
source_image=$(realpath "$1")
archive=$(realpath -m "$2")
extracted=$(realpath -m "$3")
member=${source_image##*/}
[[ $member =~ ^fish3-(live|installer)-[a-f0-9]{12}\.img$ ]]
test ! -e "$archive"
test ! -e "$extracted"
(
    cd "$(dirname "$source_image")"
    env time -f 'ZIP_BUILD_SECONDS=%e ZIP_BUILD_PEAK_KIB=%M' zip -q -X -9 "$archive" "$member"
)
encoder=infozip
if [[ ${COMPARE_DEFLATE:-0} == 1 ]]; then
    echo "STANDARD_ZIP_INFOZIP_BYTES=$(stat -c %s "$archive")"
    alternate="${archive%.zip}.7zip.zip"
    test ! -e "$alternate"
    if (
        cd "$(dirname "$source_image")"
        env time -f 'ZIP_7ZIP_SECONDS=%e ZIP_7ZIP_PEAK_KIB=%M' \
            timeout --kill-after=15 480 7z a -tzip -mm=Deflate -mx=7 -mpass=2 -mmt=2 -bso0 -bsp0 "$alternate" "$member"
    ); then
        echo "STANDARD_ZIP_7ZIP_BYTES=$(stat -c %s "$alternate")"
        if [[ $(stat -c %s "$alternate") -lt $(stat -c %s "$archive") ]]; then
            mv "$alternate" "$archive"
            encoder=7zip
        fi
    else
        echo STANDARD_ZIP_7ZIP_COMPARISON_FAILED
    fi
    rm -f "$alternate"
fi
echo "STANDARD_ZIP_ENCODER=$encoder"
archive_bytes=$(stat -c %s "$archive")
echo "STANDARD_ZIP_BYTES=$archive_bytes"
test "$archive_bytes" -lt 2147483648
python3 - "$archive" "$member" "$source_image" <<'PY'
import hashlib
import os
import sys
import zipfile

archive, expected, source = sys.argv[1:]
with zipfile.ZipFile(archive) as package:
    files = package.infolist()
    if len(files) != 1:
        raise ValueError("expected a single image in the archive")
    image, = files
    if (image.filename != expected or image.file_size != os.stat(source).st_size
            or image.compress_type != zipfile.ZIP_DEFLATED or image.flag_bits & 1):
        raise ValueError("expected an ordinary unencrypted DEFLATE image")
    with package.open(image) as decoded, open(source, "rb") as original:
        if hashlib.file_digest(decoded, "sha256").digest() != hashlib.file_digest(original, "sha256").digest():
            raise ValueError("independent ZIP reader produced a different image")
print("STANDARD_ZIP_PYTHON_ROUNDTRIP_PASS")
PY
env time -f 'ZIP_EXTRACT_SECONDS=%e ZIP_EXTRACT_PEAK_KIB=%M' unzip -p "$archive" "$member" |
    dd of="$extracted" bs=1M iflag=fullblock conv=sparse status=none
cmp "$source_image" "$extracted"
sha256sum "$extracted" "$archive"
echo STANDARD_ZIP_INDEPENDENT_ROUNDTRIP_PASS
