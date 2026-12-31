"""Start the website with one command:

    python start.py

The first time it makes a .venv folder and installs what is needed. Then it hands over to
orchestrator_core/server.py, which picks a port, opens the page and checks your Google login.
Only Python itself is used here, because nothing else is installed yet.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

OLDEST = (3, 11)
ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="start.py", description="Start the website on this computer.")
    parser.add_argument("--no-browser", action="store_true", help="don't open the page")
    parser.add_argument("--port", type=int, help="the port to try first (8080)")
    parser.add_argument("--verbose", action="store_true", help="show the logs, without secrets")
    parser.parse_args(argv)
    if sys.version_info < OLDEST:
        sys.exit("This needs Python 3.11 or newer. You have %d.%d. Get it at https://www.python.org/downloads/" % tuple(sys.version_info[:2]))
    install()
    return serve(argv)


def install():
    """Makes the .venv and fills it. Does nothing when that was done for this requirements.txt."""
    done = VENV / "installed.txt"
    wanted = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    if PYTHON.exists() and done.exists() and done.read_text(encoding="utf-8") == wanted:
        return
    say("📦", "Installing what is needed. This can take a few minutes, but only this time.")
    if not PYTHON.exists():
        if run([sys.executable, "-m", "venv", str(VENV)]):
            shutil.rmtree(str(VENV), ignore_errors=True)
            sys.exit("Python could not make the .venv folder. On Ubuntu or Debian, run: sudo apt install python3-venv")
    elif run([str(PYTHON), "-c", "import sys; sys.exit(sys.version_info < (3, 11))"]):
        sys.exit("The .venv folder here was made with an older Python. Delete that folder, then run this again.")
    pip = [str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary"]
    if run([*pip, "-r", str(ROOT / "requirements.txt")]):
        sys.exit("The install did not finish. Check your internet, then run this again. Details: %s" % (VENV / "install.log"))
    done.write_text(wanted, encoding="utf-8")


def run(command):
    """Runs it quietly. Returns 0 when it worked, and keeps what it said for when it did not."""
    ran = subprocess.run(command, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if VENV.is_dir():
        (VENV / "install.log").write_bytes(ran.stdout or b"")
    return ran.returncode


def serve(argv):
    """The server gets Ctrl+C too, and stops by itself. We wait for its last words."""
    say("⏳", "Starting. This takes a few seconds.")
    options = [word for word in argv if word != "--no-browser"]
    if "--no-browser" not in argv:
        options.append("--open")
    server = subprocess.Popen([str(PYTHON), "-m", "orchestrator_core.server", *options], cwd=str(ROOT))
    while True:
        try:
            return server.wait()
        except KeyboardInterrupt:
            pass


def say(emoji, text):
    try:
        print(emoji, text, flush=True)
    except UnicodeEncodeError:  # An old terminal has no emoji.
        print("-", text, flush=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("Stopped. Run it again to go on.")
