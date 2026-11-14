/*
 * Loaded into the Bob Shell process with LD_PRELOAD (bobos_agent.turn sets it for Bob only).
 *
 * Bob and the commands it runs share uid 1000 in the sandbox. A process that is not dumpable
 * cannot be ptraced by another uid-1000 process, and its /proc/<pid> entries (environ, mem,
 * fd/) belong to root, so a command Bob runs cannot read or change Bob. execve() makes a
 * process dumpable again, so this has to run in Bob's own process, after its last exec.
 *
 * `bob` is a `#!/usr/bin/env node` script: the library is first loaded into `env`, which then
 * execs node. It therefore acts only in the node process. There it removes LD_PRELOAD again,
 * so the commands Bob starts are ordinary processes.
 *
 * Build: cc -shared -fPIC -O2 -o nodump.so nodump.c
 */
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

__attribute__((constructor)) static void bobos_nodump(void) {
    char exe[4096];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n <= 0)
        return;
    exe[n] = '\0';
    const char *name = strrchr(exe, '/');
    if (strcmp(name ? name + 1 : exe, "node") != 0)
        return;  /* `env` or another step before node: keep LD_PRELOAD for the next exec. */
    unsetenv("LD_PRELOAD");
    prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);
}
