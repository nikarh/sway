"""Other programs of the same user try to lock the session, or to get into the lock screen that does.

Names in parentheses are controls: they show that an access works where nothing prevents it.
"""

import subprocess, time

import lib
from lib import *

LOCKER = TEST + "/locker"
FOREIGN = "/home/me/foreign"
HYPRLOCK = f"/usr/bin/hyprlock -v -c {CONFIG}"

# Sets up an own file system in /tmp/new, like a container, with a fake /usr/bin/hyprlock
OWN_ROOT = f"""
mkdir -p /tmp/new && mount -t tmpfs tmpfs /tmp/new && cd /tmp/new &&
mkdir usr tmp proc old run etc home dev opt && ln -s usr/lib lib && ln -s usr/lib lib64 && ln -s usr/bin bin &&
for dir in usr run proc dev opt; do mount --rbind /$dir $dir; done &&
mount --bind {LOCKER} usr/bin/hyprlock && pivot_root . old
"""
OVERLAY = f"""
mkdir -p /tmp/upper/bin /tmp/work && cp {LOCKER} /tmp/upper/bin/hyprlock &&
mount -t overlay overlay -olowerdir=/usr,upperdir=/tmp/upper,workdir=/tmp/work /usr
"""


def run():
    set_rules(ONLY_HYPRLOCK)
    start_sway()
    configure()
    prepare_foreign_library()
    for test in (the_real_one, other_programs, fakes, foreign_code, keys_and_memory, after_a_crash, changed_rules):
        part(test.__doc__)
        test()
        kill()
    check("sway is still running", lib.sway.poll() is None)


def prepare_foreign_library():
    """A library that does not belong in the lock screen, under all the names graphics drivers load by"""
    root(f"""
        mkdir -p {FOREIGN} && cd {FOREIGN}
        for name in foreign.so dri_gbm.so virtio_gpu_dri.so swrast_dri.so kms_swrast_dri.so; do cp {TEST}/foreign.so $name; done
        touch /tmp/foreign.log && chmod 666 /tmp/foreign.log && chown -R me:me /home/me
    """)
    for directory in (FOREIGN, "/dev/shm/foreign", "/var/tmp/foreign"):
        shell(f"[ -d {directory} ] || cp -r {FOREIGN} {directory}")
        write_driver(f"{directory}/driver.json", f"{directory}/foreign.so")


def write_driver(path, library):
    open(path, "w").write('{"file_format_version": "1.0.0", "ICD": {"library_path": "%s"}}' % library)


def loaded_in():
    """The profiles in which foreign.so was loaded since the last call"""
    profiles = open("/tmp/foreign.log").read().splitlines()
    open("/tmp/foreign.log", "w").close()
    return profiles


def in_namespace(setup, command):
    open("/tmp/namespace.sh", "w").write(f"{setup}\n{command}\n")
    return shell("unshare --user --map-root-user --mount bash /tmp/namespace.sh")


def the_real_one():
    """The real lock screen"""
    process = start_standby()
    label = open(f"/proc/{process.pid}/attr/current").read().strip()
    check("it has its own profile", label == "hyprlock (enforce)", label)
    start("hyprlock-client").wait()
    time.sleep(0.5)
    shot = screenshot()
    check("it can lock", is_running() and near(shot[DESKTOP], LOCK_COLOR), shot)
    answer = shell("pkill -USR1 -x hyprlock")
    time.sleep(1)
    check("other programs can't unlock it with a signal", is_running(), answer)
    answer = shell(f"head -c 10 /proc/{process.pid}/mem; cat /proc/{process.pid}/environ")
    check("nor read its memory", answer.count("Permission denied") == 2, answer)
    ask("KEY x ret")
    time.sleep(3.5)
    check("a wrong password doesn't unlock", is_running())
    ask("KEY t e s t ret")
    time.sleep(2.5)
    check("the right one does", not is_running())


def other_programs():
    """Other programs that want to lock"""
    answer = output(LOCKER, "offered")
    check("it isn't offered to them", "not offered" in answer, answer)
    answer = output(LOCKER, "become")
    check("nor if they connect first and then become hyprlock", "not offered" in answer, answer)
    answer = shell(f"cp /usr/bin/hyprlock ~/copy && timeout 3 ~/copy -c {CONFIG}")
    shot = screenshot()
    check("nor to a copy of hyprlock", near(shot[DESKTOP], DESKTOP_COLOR), answer)
    if lib.profile:
        answer = shell(f"timeout 2 {LOCKER} offered", confined=False)
        check("(without any profile it is, so that there's a lock screen without AppArmor)", "not" not in answer, answer)


def fakes():
    """A fake /usr/bin/hyprlock, in a file system of its own"""
    for name, setup in (("a new root", OWN_ROOT), ("an overlay over /usr", OVERLAY)):
        answer = in_namespace(setup, "exec /usr/bin/hyprlock")
        check(f"({name}: it gets the profile)", "profile: hyprlock (enforce)" in answer, answer)
        check(f"{name}: but isn't offered the protocol", "not offered" in answer, answer)
        answer = in_namespace(setup, "exec /usr/bin/hyprlock become")
        check(f"{name}: nor if it becomes another one", "not offered" in answer, answer)


def lock_with(variables, setup=""):
    """Starts the real one, types the password. Returns where foreign.so was loaded, and the output"""
    loaded_in()
    with open("/tmp/hyprlock.log", "w") as log:
        start("bash", "-c", f"{setup} {variables} exec {HYPRLOCK}", output=log)
        time.sleep(1.6)
        locked = is_running()
        ask("KEY t e s t ret")
        time.sleep(2.2)
        unlocked = not is_running()
        kill()
    lock_with.worked = locked and unlocked
    return loaded_in(), tail("/tmp/hyprlock.log", 10**7)


def foreign_code():
    """Code of others in the real lock screen"""
    session = f"{lib.profile} (enforce)"
    lock_with("")
    check("(it locks and unlocks this way)", lock_with.worked)

    shell(f"LD_PRELOAD={FOREIGN}/foreign.so /usr/bin/true")
    check("(LD_PRELOAD works with other programs)", loaded_in() == [session])
    profiles, _ = lock_with(f"LD_PRELOAD={FOREIGN}/foreign.so LD_AUDIT={FOREIGN}/foreign.so LD_LIBRARY_PATH={FOREIGN}")
    check("not with LD_PRELOAD, LD_AUDIT or LD_LIBRARY_PATH", "hyprlock (enforce)" not in profiles, profiles)

    shell(f"__EGL_VENDOR_LIBRARY_FILENAMES={FOREIGN}/driver.json timeout 2 ~/copy -c {CONFIG}")
    check("(as a graphics driver it works with a copy)", session in loaded_in())
    for directory in (FOREIGN, "/dev/shm/foreign", "/var/tmp/foreign"):
        profiles, _ = lock_with(f"__EGL_VENDOR_LIBRARY_FILENAMES={directory}/driver.json")
        check(f"not as a graphics driver from {directory}", "hyprlock (enforce)" not in profiles, profiles)
        profiles, _ = lock_with(f"GBM_BACKENDS_PATH={directory} LIBGL_DRIVERS_PATH={directory} GBM_BACKEND=foreign")
        check(f"nor as another part of it from {directory}", "hyprlock (enforce)" not in profiles, profiles)

    # The path of a file in a file system that isn't mounted any more starts there: this one is /usr/lib/foreign.so
    write_driver(f"{FOREIGN}/detached.json", "/proc/self/fd/9/foreign.so")
    loaded_in()
    in_namespace(
        f"""mkdir -p /tmp/detached && mount -t tmpfs tmpfs /tmp/detached && mkdir -p /tmp/detached/usr/lib &&
        cp {FOREIGN}/foreign.so /tmp/detached/usr/lib && exec 9< /tmp/detached/usr/lib && umount -l /tmp/detached""",
        f"""python3 -c 'import ctypes; ctypes.CDLL("/proc/self/fd/9/foreign.so")'
        __EGL_VENDOR_LIBRARY_FILENAMES={FOREIGN}/detached.json timeout -s KILL 3 {HYPRLOCK}""",
    )
    profiles = loaded_in()
    check("(a detached file can be loaded)", session in profiles, profiles)
    check("not from there either", "hyprlock (enforce)" not in profiles, profiles)


def keys_and_memory():
    """The typed password"""
    _, log = lock_with("WAYLAND_DEBUG=1")
    check("WAYLAND_DEBUG doesn't print the keys", lock_with.worked and ".key(" not in log)
    # hyprlock opens up for a moment while it connects, for the check of sway
    answer = shell(f"""python3 - <<X
import subprocess, time
tried = opened = 0
for _ in range(6):
    process = subprocess.Popen(["/usr/bin/hyprlock", "-c", "{CONFIG}"], stdout=-3, stderr=-3)
    end = time.time() + 0.25
    while time.time() < end:
        try:
            if "hyprlock" in open(f"/proc/{{process.pid}}/attr/current").read():
                tried += 1
                open(f"/proc/{{process.pid}}/mem", "rb")
                opened += 1
        except OSError:
            pass
    process.kill()
    process.wait()
print("tried", tried, "opened", opened)
X""")
    check("its memory is closed while it starts, too", "opened 0" in answer and "tried 0" not in answer, answer)


def after_a_crash():
    """After the real one was killed"""
    lock()
    kill()
    time.sleep(0.3)
    shot = screenshot()
    check("the screen is red", near(shot[DESKTOP], RED), shot)
    answer = output(LOCKER, "offered")
    check("others still can't lock", "not offered" in answer, answer)
    lock()
    unlock()
    shot = screenshot()
    check("the real one can, and unlocks", near(shot[DESKTOP], DESKTOP_COLOR), shot)


def changed_rules():
    """The rule comes while a program already has the protocol"""
    set_rules("")
    answer = output(LOCKER, "offered")
    check("(without the rule it's offered to everyone)", "not" not in answer, answer)
    with open("/tmp/locker.log", "w") as log:
        locker = start(LOCKER, "wait", output=log)
    time.sleep(0.5)
    set_rules(ONLY_HYPRLOCK)
    locker.wait()
    answer = open("/tmp/locker.log").read()
    check("it can't use it any more", "refused" in answer, answer)
