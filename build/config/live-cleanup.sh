#!/bin/sh
# Undo what casper changes in a live session. The installer copies the running
# live system, so these changes end up on the installed disk: boot files are
# never rebuilt, update checks are off and the screen never locks.
#
# Usage: live-cleanup.sh [--target]
#   --target  run by the installer inside the new system, which rebuilds the
#             boot files itself afterwards
set -eu

target=no
[ "${1:-}" = "--target" ] && target=yes

if [ "$target" = no ] && grep -qw 'boot=casper' /proc/cmdline; then
    exit 0
fi

from_casper() {
    case "$(readlink "$1" || true)" in
        /bin/true | /usr/bin/true | */casper/*) return 0 ;;
    esac
    [ -f "$1" ] && grep -q 'disabled since running on read-only media' "$1"
}

rebuild=no
for file in \
    /usr/sbin/update-initramfs \
    /usr/sbin/anacron \
    /usr/lib/update-notifier/apt-check \
    /usr/lib/ubuntu-release-upgrader/check-new-release \
    /usr/lib/ubuntu-release-upgrader/check-new-release-gtk; do
    [ "$(dpkg-divert --listpackage "$file")" = LOCAL ] || continue
    if [ -e "$file" ] || [ -L "$file" ]; then
        from_casper "$file" || continue
        rm -f "$file"
    fi
    dpkg-divert --local --rename --remove "$file"
    if [ "$file" = /usr/sbin/update-initramfs ] && [ -x "$file" ]; then
        rebuild=yes
    fi
done

rm -f /var/lib/polkit-1/localauthority/10-vendor.d/10-live-cd.pkla

mount_unit=/usr/lib/systemd/system/cdrom.mount
if [ "$(readlink "$mount_unit" || true)" = /dev/null ]; then
    rm -f "$mount_unit"
fi

schemas=/usr/share/glib-2.0/schemas
if [ -e "$schemas/casper.gschema.override" ]; then
    rm -f "$schemas/casper.gschema.override"
    glib-compile-schemas "$schemas"
fi

if [ "$rebuild" = yes ] && [ "$target" = no ]; then
    for kernel in /boot/vmlinuz-*; do
        [ -e "$kernel" ] || continue
        version="${kernel#/boot/vmlinuz-}"
        if [ -e "/boot/initrd.img-$version" ]; then
            update-initramfs -u -k "$version"
        else
            update-initramfs -c -k "$version"
        fi
    done
fi
