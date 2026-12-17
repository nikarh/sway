// A library that has no business in the lock screen. It notes in which AppArmor profile it was loaded
#include <fcntl.h>
#include <unistd.h>

__attribute__((constructor)) static void loaded(void) {
	char label[256];
	int in = open("/proc/self/attr/current", O_RDONLY);
	int out = open("/tmp/foreign.log", O_WRONLY | O_APPEND);
	ssize_t length = read(in, label, sizeof(label));
	if (length > 0) {
		write(out, label, length);
	}
	close(in);
	close(out);
}
