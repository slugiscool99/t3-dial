// Runs the helper as a child process, so macOS shows "T3 Dial" instead of Python
// when it asks for a permission. Usage: "T3 Dial" command [arguments]
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>

extern char **environ;
static pid_t child;

static void forward(int number) { kill(child, number); }

int main(int argc, char **argv) {
  if (argc < 2) return 2;
  // Hold signals until there is a child to pass them to. The child starts without the hold.
  sigset_t held, before;
  sigemptyset(&held);
  sigaddset(&held, SIGTERM);
  sigaddset(&held, SIGINT);
  sigaddset(&held, SIGHUP);
  sigprocmask(SIG_BLOCK, &held, &before);
  posix_spawnattr_t attributes;
  posix_spawnattr_init(&attributes);
  posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETSIGMASK);
  posix_spawnattr_setsigmask(&attributes, &before);
  int error = posix_spawn(&child, argv[1], NULL, &attributes, argv + 1, environ);
  if (error) {
    fprintf(stderr, "%s: %s\n", argv[1], strerror(error));
    return 1;
  }
  struct sigaction action = {.sa_handler = forward, .sa_flags = SA_RESTART};
  sigaction(SIGTERM, &action, NULL);
  sigaction(SIGINT, &action, NULL);
  sigaction(SIGHUP, &action, NULL);
  sigprocmask(SIG_SETMASK, &before, NULL);
  int status;
  if (waitpid(child, &status, 0) < 0) return 1;
  return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
