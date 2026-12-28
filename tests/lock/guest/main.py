"""Started by systemd in the VM. The suite comes from the kernel command line."""

import re, subprocess, sys, time, traceback

import lib

suite = re.search(r"locktest=(\S+)", open("/proc/cmdline").read())[1]
try:
    lib.load_profiles(expected=suite != "no-apparmor")
    if suite == "fade":
        import test_fade as tests
    elif suite == "confinement":
        import test_confinement as tests
    elif suite == "greetlock":
        import test_greetlock as tests
    else:
        import test_login as tests
    tests.run()
except BaseException:
    print(traceback.format_exc() + lib.tail("/tmp/sway.log"), flush=True)
    lib.check("the tests ran to the end", False)
lib.ask("END")
time.sleep(1)
subprocess.run(["systemctl", "poweroff", "-ff"])
