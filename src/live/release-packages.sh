#!/bin/bash
# Only package identifiers go in CI logs. Builder rows are a superset for tracing
# manually copied libraries. They are not a list of shipped components.
set -Eeuo pipefail
export LC_ALL=C
format='${Package}\t${Version}\t${Architecture}\t${source:Package}\t${source:Version}\n'
case "$1" in
    base|live-builder|installer-builder)
        db=${2:-/var/lib/dpkg}
        test -s "$db/status"
        dpkg-query --admindir="$db" -W -f='${db:Status-Status}\t'"$format" |
            awk -F '\t' -v kind="$1" '$1=="installed" {print "FISH3_PACKAGE",kind,$2,$3,$4,$5,$6; count++} END {exit !count}' | sort
        ;;
    overlay)
        shift
        test "$#" -gt 0
        for file in "$@"; do
            dpkg-deb --show --showformat="FISH3_PACKAGE overlay $format" "$file"
        done
        ;;
    *) exit 64 ;;
esac
