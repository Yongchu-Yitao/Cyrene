#!/bin/sh
# Linux integration test. Only disposable loop devices in a private mount namespace.
# Requires klibc-utils. Run with sudo unshare --mount --propagation private sh test-root-upgrade.sh
set -eu
work=$(mktemp -d)
loop=
cleanup() {
    # Never recurse into mounted filesystems on failure.
    if [ -n "$loop" ]; then losetup -d "$loop"; fi
    if ! mountpoint -q "$work/root" && ! mountpoint -q "$work/run"; then rm -rf "$work"; fi
}
trap cleanup EXIT
truncate -s 64M "$work/changes"
loop=$(losetup --find --show "$work/changes")
export rootmnt="$work/root"
mkdir "$rootmnt" "$work/run"
# Substitute only the initramfs environment. Run the actual format and mount logic.
sed -e 's|^\. /scripts/functions$|wait_for_udev() { :; }; panic() { exit 1; }|' \
    -e "s|^device=.*|device=$loop|" -e "s|/proc/cmdline|$work/cmdline|" \
    -e "s|^base=/run/|base=$work/run/|" -e 's|>/dev/console|>\&2|' \
    "$(dirname "$0")/guest/changes-root" > "$work/mount"
for version in old new; do
    mkdir -p "$work/$version/etc" "$work/$version/root" "$work/$version/opt" "$work/$version/run"
    echo "$version" > "$work/$version/opt/bundled"
    echo "$version" > "$work/$version/etc/config"
    touch "$work/$version/opt/removed"
    truncate -s 32M "$work/$version.img"
    mkfs.ext4 -q -F -d "$work/$version" "$work/$version.img"
    mount -o ro,loop "$work/$version.img" "$rootmnt"
    mount -t tmpfs tmpfs "$work/run"
    : > "$work/cmdline"
    if [ "$version" = old ]; then echo cyrene_init_changes=1 > "$work/cmdline"; fi
    # Match the initramfs interpreter, including its trap syntax.
    /usr/lib/klibc/bin/sh "$work/mount"
    mount --move "$work/run" "$rootmnt/run"
    if [ "$version" = old ]; then
        echo custom > "$rootmnt/etc/config"
        echo private > "$rootmnt/root/project"
        mkdir "$rootmnt/opt/tool"
        ln -s /opt/tool "$rootmnt/root/tool"
        rm "$rootmnt/opt/removed"
    else
        test "$(cat "$rootmnt/etc/config")" = custom
        test "$(cat "$rootmnt/root/project")" = private
        test -d "$rootmnt/opt/tool"
        test "$(readlink "$rootmnt/root/tool")" = /opt/tool
        test ! -e "$rootmnt/opt/removed"
        test "$(cat "$rootmnt/opt/bundled")" = new
    fi
    mount --move "$rootmnt/run" "$work/run"
    umount "$rootmnt"
    umount "$work/run/cyrene-root/changes" "$work/run/cyrene-root/image"
    umount "$work/run"
done
echo "Root changes survived replacement of the lower image"
