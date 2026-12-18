#!/bin/sh
# Builds the checkout in a container and runs the test there. Arguments go to test.py: the parts to run, -v for details
set -e
cd "$(dirname "$0")"
podman build --network=host --security-opt label=disable -t sway-captures .
exec podman run --rm --network=host --device /dev/dri/renderD128 --security-opt label=disable -v "$(git rev-parse --show-toplevel)":/src:ro \
	sway-captures sh -ec '
		git config --global --add safe.directory "*"
		cp -r /src /sway && cd /sway/tests/captures && rm -rf /sway/build /sway/subprojects/wlroots
		meson subprojects download --sourcedir /sway
		meson setup /build /sway -Dsysconfdir=/etc -Dsd-bus-provider=libsystemd -Dwerror=false
		ninja -C /build

		protocols=/usr/share/wayland-protocols
		wlr=/sway/subprojects/wlroots/protocol
		while read -r name file; do
			wayland-scanner client-header "$file" "$name.h"
			wayland-scanner private-code "$file" "$name-protocol.c"
		done <<-EOF
			xdg-shell $protocols/stable/xdg-shell/xdg-shell.xml
			dmabuf $protocols/stable/linux-dmabuf/linux-dmabuf-v1.xml
			copycapture $protocols/staging/ext-image-copy-capture/ext-image-copy-capture-v1.xml
			capsource $protocols/staging/ext-image-capture-source/ext-image-capture-source-v1.xml
			toplist $protocols/staging/ext-foreign-toplevel-list/ext-foreign-toplevel-list-v1.xml
			screencopy $wlr/wlr-screencopy-unstable-v1.xml
			export $wlr/wlr-export-dmabuf-unstable-v1.xml
			layershell $wlr/wlr-layer-shell-unstable-v1.xml
			background-effect $protocols/staging/ext-background-effect/ext-background-effect-v1.xml
		EOF
		cc -o /usr/local/bin/window window.c xdg-shell-protocol.c -lwayland-client
		cc -o /usr/local/bin/layer layer.c xdg-shell-protocol.c layershell-protocol.c -lwayland-client
		cc -o /usr/local/bin/blur blur.c xdg-shell-protocol.c layershell-protocol.c background-effect-protocol.c -lwayland-client
		cc -I/usr/include/libdrm -o /usr/local/bin/capture capture.c dmabuf-protocol.c copycapture-protocol.c \
			capsource-protocol.c toplist-protocol.c screencopy-protocol.c export-protocol.c xdg-shell-protocol.c -lwayland-client -lgbm
		exec python3 test.py "$@"
	' sh "$@"
