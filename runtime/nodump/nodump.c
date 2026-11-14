/*
 * Loaded into the Bob Shell process with LD_PRELOAD (bobos_agent.turn sets it for Bob only).
 *
 * Bob and the commands it runs share uid 1000 in the sandbox. A process that is not dumpable
 * cannot be ptraced by another uid-1000 process, and its /proc/<pid> entries (environ, mem,
 * fd/) belong to root, so a command Bob runs cannot read or change Bob. execve() makes a
 * process dumpable again, so this has to run in Bob's own process, after its exec.
 *
 * LD_PRELOAD is removed again, so the commands Bob starts are ordinary processes.
 *
 * Build: cc -shared -fPIC -O2 -o nodump.so nodump.c
 */
#include <stdlib.h>
#include <sys/prctl.h>

__attribute__((constructor)) static void bobos_nodump(void) {
    unsetenv("LD_PRELOAD");
    prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);
}
