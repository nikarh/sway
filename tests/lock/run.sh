#!/bin/sh
# Builds this checkout and hyprlock in a container, and tests the lock screen in a VM. See README.md
#
#   run.sh [-v] [fade] [confinement] [login] [no-apparmor] [greetlock]     all of them without arguments
#
# HYPRLOCK  a checkout of hyprlock, instead of my fork from GitHub
# GREETLOCK a package of greetlock, for the suite of that name. Without it that one is left out
# PICTURES  a folder for what is on the screen during the fades, a picture for each frame
# JOBS      how many VMs run at the same time, 1 without it. Each takes 3 GB and 4 cores
# ROOT      a folder to copy over the root of the VM instead of root/, to test other profiles and login screens
set -e
cd "$(dirname "$0")"
podman build --network=host --security-opt label=disable -t sway-lock-test .
exec podman run --rm --network=host --security-opt label=disable --device /dev/kvm --device /dev/dri/renderD128 \
	-v "$(git rev-parse --show-toplevel)":/src/sway:ro \
	${HYPRLOCK:+-v "$(realpath "$HYPRLOCK")":/src/hyprlock:ro} \
	${GREETLOCK:+-v "$(realpath "$GREETLOCK")":/src/greetlock.pkg.tar.zst:ro} \
	${PICTURES:+-e PICTURES=1 -v "$(realpath "$PICTURES")":/pictures} \
	-e JOBS="${JOBS:-1}" \
	-v "$(realpath "${ROOT:-root}")":/src/root:ro \
	sway-lock-test bash /src/sway/tests/lock/container.sh "$@"
