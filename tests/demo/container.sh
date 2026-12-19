#!/bin/bash
# Runs in the container, started by record.sh: builds sway and hyprlock, makes the disk of the VM, plays each scene in
# a VM of its own while host.py films its screens, and composes the animations into /out
set -e -o pipefail
HYPRLOCK_URL=https://github.com/nikarh/hyprlock.git
HYPRLOCK_BRANCH=nikarh/0.9.8
DEMO=/src/sway/tests/demo
MEETING_HOST=meet.example.com
CACHE=/cache  # kept between runs: the builds and the disk

scenes=("$@")
[ ${#scenes[@]} -gt 0 ] || scenes=(share blur lock start)

quietly() {
	"$@" > /tmp/build.log 2>&1 || { tail -n 60 /tmp/build.log; exit 1; }
}

echo "Building sway"
mkdir -p $CACHE/sway
# tar keeps the times of the files, so ninja only builds what changed
tar -C /src/sway --exclude=./.git --exclude=./build --exclude=./subprojects/wlroots -cf - . | tar -C $CACHE/sway -xf -
cd $CACHE/sway
[ -d subprojects/wlroots ] || quietly meson subprojects download
[ -d out ] || quietly meson setup out -Dprefix=/usr -Dsysconfdir=/etc -Dsd-bus-provider=libsystemd -Dwerror=false
quietly ninja -C out install

echo "Building hyprlock"
if [ -d /src/hyprlock ]; then
	mkdir -p $CACHE/hyprlock-local
	tar -C /src/hyprlock --exclude=./.git --exclude=./build -cf - . | tar -C $CACHE/hyprlock-local -xf -
	cd $CACHE/hyprlock-local
else
	[ -d $CACHE/hyprlock ] || quietly git clone --depth 1 -b "$HYPRLOCK_BRANCH" "$HYPRLOCK_URL" $CACHE/hyprlock
	cd $CACHE/hyprlock
	quietly git pull --ff-only
fi
[ -d out ] || quietly cmake -S . -B out -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr
quietly cmake --build out -j "$(nproc)"
install -m755 out/hyprlock out/hyprlock-client /usr/bin/

echo "Making the disk"
cp -r $DEMO/root/. /
chown -R root:root /etc/greetd /etc/sway /etc/systemd/system/keep-display.service
chmod 644 /etc/sway/permissions
mkdir -p /usr/share/backgrounds && python3 $DEMO/guest/wallpaper.py /usr/share/backgrounds/demo.png 1280 800
mkdir -p /usr/share/demo-code && cp /src/sway/sway/commands/blur.c /src/sway/sway/desktop/inherited_frame.c /usr/share/demo-code/
usermod -c "Alex Morgan" me
mkdir -p /home/me/.config/keepassxc /home/me/.cache/keepassxc
cat > /home/me/.config/keepassxc/keepassxc.ini <<-EOF
	[General]
	ConfigVersion=2
	UpdateCheckMessageShown=true
	RememberLastDatabases=false
	[GUI]
	ApplicationTheme=dark
	CheckForUpdates=false
	ShowTrayIcon=false
	HidePreviewPanel=true
	HideToolbar=false
	[Security]
	LockDatabaseScreenLock=false
	LockDatabaseIdle=false
EOF
# Which screen to share: my picker as on my desktop, where it is root's, or without one the first screen
mkdir -p /home/me/.config/xdg-desktop-portal-wlr
if [ -d /src/share-picker ]; then
	mkdir -p /usr/local/share/quickshell && cp -r /src/share-picker /usr/local/share/quickshell/share-picker
	install -m 755 /src/share-picker.sh /usr/local/bin/share-picker
	printf '[screencast]\nchooser_type=dmenu\nchooser_cmd=/usr/local/bin/share-picker\nmax_fps=30\n'
else
	printf '[screencast]\noutput_name=Virtual-1\nchooser_type=none\nmax_fps=30\n'
fi > /home/me/.config/xdg-desktop-portal-wlr/config
# Chromium's own window: no window buttons in its tab strip (GTK's layout)
for v in 3.0 4.0; do
	mkdir -p /home/me/.config/gtk-$v && printf '[Settings]\ngtk-decoration-layout=:\n' > /home/me/.config/gtk-$v/settings.ini
done
# The meeting's address: a name of its own over HTTPS, from a CA that Chromium trusts (its NSS database)
mkdir -p /etc/demo-tls && (
	cd /etc/demo-tls
	quietly openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=Demo CA" -keyout ca.key -out ca.pem \
		-addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign
	quietly openssl req -newkey rsa:2048 -nodes -subj "/CN=$MEETING_HOST" -keyout site.key -out site.csr
	printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\n' "$MEETING_HOST" > site.ext
	quietly openssl x509 -req -in site.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 -extfile site.ext -out site.pem
)
mkdir -p /home/me/.pki/nssdb
certutil -d sql:/home/me/.pki/nssdb -N --empty-password
certutil -d sql:/home/me/.pki/nssdb -A -t C,, -n demo -i /etc/demo-tls/ca.pem
chown -R me:me /home/me
cat > /etc/systemd/system/demo.service <<-EOF
	[Unit]
	After=multi-user.target dbus.service
	[Service]
	ExecStartPre=/usr/bin/mount -t 9p -o trans=virtio,version=9p2000.L,ro demo /opt/demo
	ExecStart=/usr/bin/python3 -u /opt/demo/main.py
	StandardOutput=file:/dev/ttyS0
	StandardError=file:/dev/ttyS0
	[Install]
	WantedBy=multi-user.target
EOF
systemctl enable -q demo
mkdir -p /opt/demo
# The scripts of the scenes come from the checkout through 9p, so the disk only changes with what is built
stamp=$(cat /usr/bin/sway /usr/bin/hyprlock /usr/share/backgrounds/demo.png $DEMO/container.sh \
	<(tar -C $DEMO/root -cf - .) <(pacman -Q) <(tar -C /usr/local/share -cf - quickshell 2> /dev/null) | sha256sum)
if [ ! -f $CACHE/root.img ] || [ "$(cat $CACHE/root.stamp 2> /dev/null)" != "$stamp" ]; then
	rm -rf /vm/root && mkdir -p /vm/root/{dev,proc,sys,run,tmp}
	tar -C / --one-file-system --exclude=./vm --exclude=./cache --exclude=./src --exclude=./out --exclude=./proc \
		--exclude=./sys --exclude=./dev --exclude=./run --exclude=./tmp --exclude=./var/cache/pacman -cf - . |
		tar -C /vm/root -xf -
	echo vm > /vm/root/etc/hostname
	printf '127.0.0.1 localhost %s\n::1 localhost\n' "$MEETING_HOST" > /vm/root/etc/hosts
	chmod 1777 /vm/root/tmp
	rm -f $CACHE/root.img
	quietly mkfs.ext4 -q -d /vm/root $CACHE/root.img 14G
	rm -rf /vm/root
	echo "$stamp" > $CACHE/root.stamp
fi

failed=0
for scene in "${scenes[@]}"; do
	runs=("$scene")
	[ "$scene" != start ] || runs=(start-upstream start)
	for run in "${runs[@]}"; do
		printf '\n## %s\n' "$run"
		heads=1 size=(1280 800)
		[ "$run" != blur ] || size=(2560 1600)  # it zooms in
		vm=/vm/$run
		rm -rf "$vm" $CACHE/work/$run && mkdir -p "$vm" $CACHE/work/$run && : > "$vm/serial"
		# fbcon=map:9: the kernel's console stays off the screen, as on a desktop with a quiet boot, where it only
		# takes over once text is printed. In the VM it takes over at once, and paints the screen black whenever no
		# compositor shows anything, such as between the login screen and the session
		vnc=()
		for ((head = 0; head < heads; head++)); do
			vnc+=(-vnc "unix:$vm/vnc$head,id=vnc$head,display=gpu,head=$head")
		done
		timeout -k 5 300 qemu-system-x86_64 -machine q35 -enable-kvm -cpu host -smp 6 -m 6G -nodefaults -no-reboot \
			-kernel /usr/lib/modules/*/vmlinuz -initrd /boot/initrd-vm \
			-append "root=/dev/vda rw console=ttyS0 quiet loglevel=3 fbcon=map:9 demo=$run" \
			-drive file=$CACHE/root.img,if=virtio,format=raw,snapshot=on \
			-virtfs local,path=$DEMO/guest,mount_tag=demo,security_model=none,readonly=on \
			-device virtio-gpu-gl-pci,id=gpu,max_outputs=$heads,xres=${size[0]},yres=${size[1]} \
			-display egl-headless,rendernode=/dev/dri/renderD128 \
			-device virtio-keyboard-pci -serial file:$vm/serial "${vnc[@]}" \
			-monitor unix:$vm/monitor,server,nowait 2> $vm/qemu &
		python3 $DEMO/host.py "$vm" $CACHE/work/$run "$heads" "${size[@]}" || failed=1
		wait || true
	done
	[ $failed = 1 ] || python3 $DEMO/compose.py $CACHE/work "$scene" /out/$scene.webp || failed=1
done
exit $failed
