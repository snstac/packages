#!/bin/bash
# Offline replacement for the only network client in build-repo.sh.
set -euo pipefail
[[ $1 == api ]]
case $2 in
    repos/example/product/releases/latest)
        printf '1\t%s\n2\texample-1-1.noarch.rpm\n' "${DEB_NAME-example_1_all.deb}"
        printf '3\tlatest.deb\n4\texample.src.rpm\n'
        ;;
    repos/example/product/releases/assets/1) cat "$HOME/example.deb" ;;
    repos/example/product/releases/assets/2) cat "$HOME/example.rpm" ;;
    repos/snstac/aiscot/contents/*ref=v7.3.0) printf 'fixture iconset' ;;
    *) echo "unexpected request: $2" >&2; exit 1 ;;
esac
