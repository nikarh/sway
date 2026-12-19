#!/bin/sh
# Records the animations of the README in VMs, from real runs: tests/demo/record.sh [share] [blur] [lock] [start]
#
# They land in tests/demo/out/. The README shows them from the branch "media".
# HYPRLOCK  a checkout of hyprlock, instead of my fork from GitHub
# HOME_FILES  where the screen share picker is: .config/quickshell/share-picker and .local/bin/share-picker, by default
#             in my dotfiles. Without it the meeting shares the screen without asking
set -e
cd "$(dirname "$0")"
podman build --network=host --security-opt label=disable -t sway-lock-test ../lock
podman build --network=host --security-opt label=disable -t sway-demo .
mkdir -p out
files=${HOME_FILES:-$HOME/.dotfiles/user/workstation/user/home}
picker=
if [ -f "$files/.config/quickshell/share-picker/shell.qml" ]; then
	picker="-v $(realpath "$files/.config/quickshell/share-picker"):/src/share-picker:ro"
	picker="$picker -v $(realpath "$files/.local/bin/share-picker"):/src/share-picker.sh:ro"
fi
exec podman run --rm --network=host --security-opt label=disable --device /dev/kvm --device /dev/dri/renderD128 \
	-v "$(git rev-parse --show-toplevel)":/src/sway:ro \
	${HYPRLOCK:+-v "$(realpath "$HYPRLOCK")":/src/hyprlock:ro} \
	$picker \
	${VNC_DEBUG:+-e VNC_DEBUG=1} ${MOTION:+-e MOTION} -v sway-demo-cache:/cache -v "$PWD/out":/out \
	sway-demo bash /src/sway/tests/demo/container.sh "$@"
