#!/bin/bash
# Runs in the container, started by run.sh: builds everything, makes a disk of it and boots a VM for each suite
set -e -o pipefail
HYPRLOCK_URL=https://github.com/nikarh/hyprlock.git
HYPRLOCK_BRANCH=nikarh/0.9.8
TESTS=/src/sway/tests/lock

verbose=0
suites=()
for arg; do
	case $arg in
	-v) verbose=1 ;;
	fade | confinement | login | no-apparmor | greetlock) suites+=("$arg") ;;
	*) echo "Unknown suite $arg" && exit 2 ;;
	esac
done
[ ${#suites[@]} -gt 0 ] || suites=(fade confinement login no-apparmor)
if [ ! -f /src/greetlock.pkg.tar.zst ]; then
	[[ " ${suites[*]} " != *" greetlock "* ]] || { echo "GREETLOCK isn't set"; exit 2; }
elif [ $# -eq 0 ]; then
	suites+=(greetlock)
fi

quietly() {
	"$@" > /tmp/build.log 2>&1 || { tail -n 60 /tmp/build.log; exit 1; }
}

echo "Building sway"
# With changes that aren't committed, but without what was built on the host
mkdir -p /build/sway /build/hyprlock /build/clients
tar -C /src/sway --exclude=./.git --exclude=./build --exclude=./subprojects/wlroots -cf - . | tar -C /build/sway -xf -
cd /build/sway
quietly meson subprojects download
quietly meson setup out -Dprefix=/usr -Dsysconfdir=/etc -Dsd-bus-provider=libsystemd -Dwerror=false
quietly ninja -C out install

echo "Building hyprlock"
if [ -d /src/hyprlock ]; then
	tar -C /src/hyprlock --exclude=./.git --exclude=./build -cf - . | tar -C /build/hyprlock -xf -
else
	quietly git clone --depth 1 -b "$HYPRLOCK_BRANCH" "$HYPRLOCK_URL" /build/hyprlock
fi
cd /build/hyprlock
quietly cmake -S . -B out -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr
quietly cmake --build out -j "$(nproc)"
install -m755 out/hyprlock out/hyprlock-client /usr/bin/

echo "Building the test programs"
cd /build/clients
cp $TESTS/clients/*.c /src/sway/tests/captures/{window,capture}.c .
protocols=/usr/share/wayland-protocols
wlr=/build/sway/subprojects/wlroots/protocol
while read -r name file; do
	wayland-scanner client-header "$file" "$name.h"
	wayland-scanner private-code "$file" "$name-protocol.c"
done <<-EOF
	xdg-shell $protocols/stable/xdg-shell/xdg-shell.xml
	dmabuf $protocols/stable/linux-dmabuf/linux-dmabuf-v1.xml
	copycapture $protocols/staging/ext-image-copy-capture/ext-image-copy-capture-v1.xml
	capsource $protocols/staging/ext-image-capture-source/ext-image-capture-source-v1.xml
	toplist $protocols/staging/ext-foreign-toplevel-list/ext-foreign-toplevel-list-v1.xml
	lock $protocols/staging/ext-session-lock/ext-session-lock-v1.xml
	alpha $protocols/staging/alpha-modifier/alpha-modifier-v1.xml
	screencopy $wlr/wlr-screencopy-unstable-v1.xml
	export $wlr/wlr-export-dmabuf-unstable-v1.xml
EOF
mkdir -p /opt/test
cc -o /opt/test/window window.c xdg-shell-protocol.c -lwayland-client
cc -I/usr/include/libdrm -o /opt/test/capture capture.c {dmabuf,copycapture,capsource,toplist,screencopy,export,xdg-shell}-protocol.c \
	-lwayland-client -lgbm
cc -o /opt/test/watch watch.c screencopy-protocol.c -lwayland-client
cc -o /opt/test/locker locker.c {lock,alpha}-protocol.c -lwayland-client -lm
cc -shared -fPIC -o /opt/test/foreign.so foreign.c

if [ -f /src/greetlock.pkg.tar.zst ]; then
	echo "Installing greetlock"
	quietly pacman -Sy --noconfirm --needed polkit
	quietly pacman -U --noconfirm /src/greetlock.pkg.tar.zst
fi

echo "Making the disk"
cp $TESTS/guest/* /opt/test/
cp -r /src/root/. /
chown -R root:root /etc/{apparmor.d,apparmor.own.d,greetd,sway,systemd}
cat > /etc/systemd/system/locktest.service <<-EOF
	[Unit]
	After=multi-user.target dbus.service
	[Service]
	ExecStart=/usr/bin/python3 -u /opt/test/main.py
	StandardOutput=file:/dev/ttyS0
	StandardError=file:/dev/ttyS0
	[Install]
	WantedBy=multi-user.target
EOF
systemctl enable -q locktest
mkdir -p /vm/root/{dev,proc,sys,run,tmp}
tar -C / --one-file-system --exclude=./vm --exclude=./build --exclude=./src --exclude=./proc --exclude=./sys \
	--exclude=./dev --exclude=./run --exclude=./tmp --exclude=./var/cache/pacman -cf - . | tar -C /vm/root -xf -
echo vm > /vm/root/etc/hostname
chmod 1777 /vm/root/tmp
quietly mkfs.ext4 -q -d /vm/root /vm/root.img 12G

run_suite() {
	local suite=$1 result=0 lsm=landlock,lockdown,yama,integrity,apparmor,bpf
	[ "$suite" != no-apparmor ] || lsm=landlock,lockdown,yama,integrity,bpf
	mkdir -p /vm/$suite /pictures/$suite && : > /vm/$suite/serial
	# snapshot=on: each suite starts with the same disk, nothing is written to it
	timeout -k 5 400 qemu-system-x86_64 -machine q35 -enable-kvm -cpu host -smp 4 -m 3G -nodefaults -no-reboot \
		-kernel /usr/lib/modules/*/vmlinuz -initrd /boot/initrd-vm \
		-append "root=/dev/vda rw console=ttyS0 quiet loglevel=3 lsm=$lsm locktest=$suite" \
		-drive file=/vm/root.img,if=virtio,format=raw,snapshot=on \
		-device virtio-gpu-gl-pci,xres=1280,yres=800 -display egl-headless,rendernode=/dev/dri/renderD128 \
		-device virtio-keyboard-pci -serial file:/vm/$suite/serial \
		-vnc unix:/vm/$suite/vnc -monitor unix:/vm/$suite/monitor,server,nowait 2> /vm/$suite/qemu &
	python3 $TESTS/host.py /vm/$suite $verbose /pictures/$suite || result=1
	wait || true
	return $result
}

failed=0
if [ "${JOBS:-1}" -gt 1 ]; then
	for suite in "${suites[@]}"; do
		while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do
			wait -n || failed=1
		done
		run_suite "$suite" > "/vm/$suite.log" 2>&1 &
	done
	while [ -n "$(jobs -p)" ]; do
		wait -n || failed=1
	done
	for suite in "${suites[@]}"; do
		printf '\n## %s\n' "$suite"
		cat "/vm/$suite.log"
	done
else
	for suite in "${suites[@]}"; do
		printf '\n## %s\n' "$suite"
		run_suite "$suite" || failed=1
	done
fi
exit $failed
