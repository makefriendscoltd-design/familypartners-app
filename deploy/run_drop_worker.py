"""Run the scheduled writer against a fresh production queue, outside the editing mirror."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


REPOSITORY = Path(__file__).resolve().parents[1]
CONFIG = json.loads((REPOSITORY / "config/drop_maintenance.json").read_text())
STATE = Path(CONFIG["state_directory"]).expanduser()


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


def refresh_production():
    # A transient GitHub outage once left the scheduled checkout stale.
    for attempt in range(3):
        try:
            git(REPOSITORY, "fetch", "--quiet", "origin", "main")
            break
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            time.sleep(20 * (attempt + 1))
    git(REPOSITORY, "merge", "--ff-only", "--quiet", "origin/main")


def main(args):
    STATE.mkdir(exist_ok=True, parents=True)
    with (STATE / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("drop worker is already running")
            return 0
        # Only the dedicated cache fast-forwards. Manuscripts and generated files
        # belong to an individual run and can never block the next fetch.
        refresh_production()
        runs = STATE / "runs"
        runs.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=STATE, prefix="run-checkout-") as directory:
            work = Path(directory)
            subprocess.run(["git", "clone", "--quiet", "--shared", "--branch", "main",
                            str(REPOSITORY), str(work)], check=True)
            git(work, "remote", "set-url", "origin", git(REPOSITORY, "remote", "get-url", "origin"))
            modules = Path("deploy/perf_collector/node_modules")
            (work / modules).symlink_to(REPOSITORY / modules, target_is_directory=True)
            return subprocess.run([sys.executable, str(work / "deploy/drop_maintenance.py"), *args],
                                  cwd=work, env=dict(os.environ, GIT_TERMINAL_PROMPT="0", FP_DROP_RUNS=str(runs))).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
