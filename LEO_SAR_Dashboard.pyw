"""Double-click to open the LEO Search & Rescue dashboard in its own window.

No terminal is needed. The first run installs numpy and scipy into a private
.venv folder. The program ends by itself after its window is closed.
"""
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
VENV_BIN = ROOT / ".venv" / ("Scripts" if WINDOWS else "bin")
VENV_PYTHON = VENV_BIN / ("python.exe" if WINDOWS else "python")
VENV_PYTHONW = VENV_BIN / ("pythonw.exe" if WINDOWS else "python")
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
NAME = "LEO Search & Rescue"


def show_error(text):
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x10)
    else:
        print(text, file=sys.stderr)


def has_packages(python):
    return Path(python).exists() and subprocess.run(
        [str(python), "-c", "import numpy, scipy"], capture_output=True, **HIDDEN).returncode == 0


def install():
    """Create .venv and install the two packages. Returns an error text or None."""
    steps = [[str(VENV_PYTHON), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")]]
    if not VENV_PYTHON.exists():
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        steps.insert(0, [str(python), "-m", "venv", str(ROOT / ".venv")])
    for step in steps:
        done = subprocess.run(step, capture_output=True, text=True, errors="replace", **HIDDEN)
        if done.returncode:
            return (done.stderr or done.stdout).strip()[-900:] or "The setup step failed."
    return None


def install_with_window():
    import tkinter as tk
    from tkinter import ttk
    result = []
    worker = threading.Thread(target=lambda: result.append(install()), daemon=True)
    root = tk.Tk()
    root.title(NAME)
    root.resizable(False, False)
    ttk.Label(root, text="Setting up for the first time", font=("Segoe UI", 13)).pack(padx=36, pady=(26, 4))
    ttk.Label(root, text="Installing numpy and scipy. This takes a minute or two.").pack(padx=36)
    bar = ttk.Progressbar(root, mode="indeterminate", length=320)
    bar.pack(padx=36, pady=(16, 28))
    bar.start(12)

    def check():
        if worker.is_alive():
            root.after(200, check)
        else:
            root.destroy()
    worker.start()
    root.after(200, check)
    root.protocol("WM_DELETE_WINDOW", lambda: None)  # stopping half way would leave a broken setup
    root.mainloop()
    return result[0] if result else "Setup stopped unexpectedly."


def open_window(url):
    """Open the dashboard as an app window in Edge or Chrome, else in the default browser."""
    if WINDOWS:
        for base in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
            for exe in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                path = Path(os.environ.get(base, "")) / exe
                if os.environ.get(base) and path.exists():
                    subprocess.Popen([str(path), f"--app={url}", "--window-size=1440,920"])
                    return
    webbrowser.open(url)


def run():
    sys.path[:0] = [str(ROOT), str(ROOT / "modules")]
    import server
    server.DashboardHandler.quiet = True
    httpd = server.start(int(os.environ.get("SAR_PORT", "0")))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    open_window(f"http://127.0.0.1:{httpd.server_port}/")

    last_open, ever_open = time.monotonic(), False
    while time.monotonic() - last_open < (6 if ever_open else 120):
        time.sleep(1)
        if server.windows_open:
            last_open, ever_open = time.monotonic(), True


def main():
    if sys.version_info < (3, 10):
        show_error(f"This program needs Python 3.10 or newer, and this is Python {sys.version.split()[0]}.\n\n"
                   "Install a newer Python from python.org, then try again.")
        return
    try:
        import numpy, scipy  # noqa: F401, E401
    except ImportError:
        if "--ready" in sys.argv:
            show_error("numpy and scipy could not be loaded.\n\n"
                       "Delete the .venv folder next to this program and try again.")
            return
        if not has_packages(VENV_PYTHON):
            problem = install_with_window()
            if problem:
                show_error("Setup did not finish. Check your internet connection and try again.\n\n" + problem)
                return
        subprocess.Popen([str(VENV_PYTHONW), str(Path(__file__).resolve()), "--ready"])
        return
    run()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        show_error(f"The dashboard could not start.\n\n{type(exc).__name__}: {exc}")
