"""Starts cockpit_server.py as if it ran on Windows, on macOS or Linux.

- import of fcntl, pty, termios, tty is blocked (ImportError)
- os.name is "nt" before cutter_platform is imported, so IS_WINDOWS is True
  and every Windows branch of the server runs (no tmux, ConPTY path,
  allow_reuse_address off, Windows port hint)
- pywinpty does not exist here, so the Claude pane must answer with a hint
  instead of crashing

Two Windows API calls cannot run outside Windows and are replaced by their
POSIX equivalent: the FILE_SHARE_DELETE read handle (open_shared_read) and
the console check. Both are covered on real Windows by the GitHub Actions job.

Usage: sim_windows_cockpit.py <cockpit_server args...>
"""
import importlib.abc
import os
import sys

BLOCKED = {"fcntl", "pty", "termios", "tty"}


class BlockPosix(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("simulated Windows: no module named %r" % name)
        return None


for mod in list(sys.modules):
    if mod.split(".")[0] in BLOCKED:
        del sys.modules[mod]
sys.meta_path.insert(0, BlockPosix())

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
if len(sys.argv) > 1 and sys.argv[1].startswith("--scripts="):
    SCRIPTS = sys.argv.pop(1)[len("--scripts="):]
sys.path.insert(0, SCRIPTS)

os.name = "nt"
import cutter_platform  # noqa: E402

assert cutter_platform.IS_WINDOWS, "simulation failed: IS_WINDOWS is False"
os.name = "posix"   # stdlib below must keep working with POSIX paths

import cockpit_server  # noqa: E402

assert cockpit_server.IS_WINDOWS
assert cockpit_server.fcntl is None and cockpit_server.pty is None and cockpit_server.termios is None
assert cockpit_server.winpty is None
cockpit_server.open_shared_read = lambda p: open(p, "rb")
print("[sim] Windows-Simulation aktiv: IS_WINDOWS=True, fcntl/pty/termios blockiert, "
      "pywinpty fehlt", flush=True)

sys.argv = [os.path.join(SCRIPTS, "cockpit_server.py")] + sys.argv[1:]
cockpit_server.main()
