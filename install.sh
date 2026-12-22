#!/bin/sh
# Builds Brio Live and installs it for the current user. Asks for admin rights only to load the virtual webcam at boot.
# Undo: ./install.sh --remove
set -eu
cd "$(dirname "$0")"
bin=$HOME/.local/bin/brio-live
unit=$HOME/.config/systemd/user/brio-live.service

if [ "${1:-}" = --remove ]; then
    systemctl --user disable --now brio-live.service || true
    rm -f "$unit" "$bin"
    sudo rm -f /etc/modprobe.d/brio-live.conf /etc/modules-load.d/brio-live.conf
    systemctl --user daemon-reload
    echo "Removed. The virtual webcam disappears at the next boot. What was learned about your sensor stays in ~/.local/share/brio-live."
    exit
fi

missing=
command -v cargo >/dev/null || missing="$missing rust(cargo)"
command -v glslc >/dev/null || missing="$missing glslc(package shaderc or glslc)"
modinfo v4l2loopback >/dev/null 2>&1 || missing="$missing v4l2loopback(package v4l2loopback-dkms)"
[ -z "$missing" ] || { echo "Please install first:$missing"; exit 1; }

(cd engine && cargo build --release --locked)
systemctl --user stop brio-live.service 2>/dev/null || true
install -Dm755 engine/target/release/brio-live "$bin"
install -Dm644 system/brio-live.service "$unit"

# the virtual webcam, now and at every boot
for f in modprobe.d:modprobe.conf modules-load.d:modules-load.conf; do
    to=/etc/${f%%:*}/brio-live.conf
    cmp -s "system/${f#*:}" "$to" || sudo install -Dm644 "system/${f#*:}" "$to"
done
if [ ! -d /sys/module/v4l2loopback ]; then
    sudo modprobe v4l2loopback
elif ! grep -qsx "Brio Live" /sys/class/video4linux/*/name; then
    echo "v4l2loopback is already loaded with other settings. Close the apps that use it, then: sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback"
fi

systemctl --user daemon-reload
"$bin" --learn-dark --if-missing || echo "The sensor's fixed pattern is not learned yet. Later: systemctl --user stop brio-live; brio-live --learn-dark; systemctl --user start brio-live"
systemctl --user enable brio-live.service
systemctl --user restart brio-live.service
echo "Done. Choose the camera \"Brio Live\" in your apps, or open viewer/index.html in a Chromium-based browser."
