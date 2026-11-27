"""Cross-platform helpers for the shortform cutter (macOS, Linux, Windows).

Everything that differs on Windows lives here. Importing this module once at
the top of a script is enough to make Windows behave like macOS for the parts
the cutter relies on:

- UTF-8 everywhere: stdout/stderr are switched to UTF-8 (a pipe or log file
  would otherwise use cp1252 and crash on characters like the warning sign),
  and child Python processes inherit PYTHONUTF8=1.
- No console windows: a cockpit started without a visible console (for example
  by the Kommandozentrale) would otherwise open a black window for every
  ffmpeg/ffprobe call. Children then get CREATE_NO_WINDOW.

Helpers:
- IS_WINDOWS, IS_MACOS
- extend_tool_path()               Homebrew, winget, Chocolatey, Scoop folders
- detached_process_options()       start_new_session / own process group
- open_path(path, reveal=False)    open / explorer / xdg-open
- port_in_use_hint(port)           how to free a blocked port
- hardware_encoders()              VideoToolbox only exists on macOS
- claude_command()                 argv prefix for claude (claude.cmd on Windows)
- replace_file(src, dst)           os.replace with Windows retry and cross-drive fallback
- open_shared_read(path)           read a file without blocking a later replace
- font_path(preferred, kind)       a TTF that exists on this machine
- ffconcat_file_line(path)         one quoted "file" line for the concat demuxer
"""
import errno
import os
import shutil
import subprocess
import sys
import time

IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def _has_console_window():
    try:
        import ctypes
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:  # noqa: BLE001
        return True


def _no_window_popen():
    """Give every child CREATE_NO_WINDOW unless the caller set own flags."""
    base = subprocess.Popen
    if getattr(base, "_cutter_no_window", False):
        return

    class NoWindowPopen(base):
        _cutter_no_window = True

        def __init__(self, *args, **kwargs):
            if not kwargs.get("creationflags"):
                kwargs["creationflags"] = CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = NoWindowPopen


def _utf8_stdio():
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def setup_runtime():
    """Windows only. Safe to call more than once."""
    if not IS_WINDOWS:
        return
    _utf8_stdio()
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if not _has_console_window():
        _no_window_popen()


def _tool_dirs():
    home = os.path.expanduser("~")
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        program_data = os.environ.get("ProgramData") or r"C:\ProgramData"
        return [
            # winget legt ffmpeg hier als Verknuepfung ab; ein schon laufendes
            # Obsidian kennt den neuen PATH erst nach einem Neustart.
            os.path.join(local, "Microsoft", "WinGet", "Links"),
            os.path.join(program_data, "chocolatey", "bin"),
            os.path.join(home, "scoop", "shims"),
            r"C:\ffmpeg\bin",
            os.path.join(home, ".local", "bin"),
            os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"), "npm"),
        ]
    return ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/opt/homebrew/sbin",
            os.path.join(home, ".npm-global", "bin"), os.path.join(home, ".local", "bin"),
            os.path.join(home, "bin")]


def extend_tool_path():
    """Prepend known tool folders to PATH, joined with os.pathsep (';' on Windows)."""
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    known = {os.path.normcase(p) for p in parts}
    for folder in _tool_dirs():
        if os.path.isdir(folder) and os.path.normcase(folder) not in known:
            parts.insert(0, folder)
            known.add(os.path.normcase(folder))
    os.environ["PATH"] = os.pathsep.join(parts)


def detached_process_options():
    """Popen kwargs for a background worker that outlives its parent."""
    if IS_WINDOWS:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def open_path(path, reveal=False):
    """Open a file with its default app, or show it in the file manager."""
    path = str(path)
    try:
        if IS_WINDOWS:
            if reveal:
                # explorer.exe returns 1 even on success, so do not check it.
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path)  # type: ignore[attr-defined]
            return True
        if IS_MACOS:
            args = ["open"] + (["-R"] if reveal else []) + [path]
        else:
            args = ["xdg-open", os.path.dirname(path) if reveal else path]
        return subprocess.run(args, capture_output=True).returncode == 0
    except OSError:
        return False


def port_in_use_hint(port):
    if IS_WINDOWS:
        return "netstat -ano | findstr :%d  (dann: taskkill /PID <pid> /F)" % port
    return "lsof -ti :%d | xargs kill" % port


def hardware_encoders():
    """VideoToolbox (h264/hevc) is macOS only. Elsewhere use libx264."""
    return IS_MACOS


def claude_command():
    """argv prefix that starts claude, or None. A npm install on Windows is
    claude.cmd, which CreateProcess only runs through cmd.exe."""
    found = shutil.which("claude")
    if not found:
        return None
    if IS_WINDOWS and found.lower().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/c", found]
    return [found]


def _posix_rename_windows(src, dst):
    """Rename with POSIX semantics (Windows 10 1809+, NTFS): replaces dst even
    while another handle has it open with FILE_SHARE_DELETE, like macOS does.
    os.replace (MoveFileEx) refuses that with WinError 5. True on success."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        delete_access, synchronize = 0x00010000, 0x00100000
        handle = create(os.path.abspath(src), delete_access | synchronize, 0x7, None, 3, 0x80, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            return False
        try:
            name = os.path.abspath(dst)

            class RenameInfo(ctypes.Structure):
                _fields_ = [("Flags", wintypes.DWORD), ("RootDirectory", wintypes.HANDLE),
                            ("FileNameLength", wintypes.DWORD),
                            ("FileName", wintypes.WCHAR * (len(name) + 1))]
            replace_if_exists, posix_semantics = 0x1, 0x2
            info = RenameInfo(replace_if_exists | posix_semantics, None, len(name) * 2, name)
            setinfo = kernel32.SetFileInformationByHandle
            setinfo.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            setinfo.restype = wintypes.BOOL
            file_rename_info_ex = 22
            return bool(setinfo(handle, file_rename_info_ex, ctypes.byref(info), ctypes.sizeof(info)))
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


def replace_file(src, dst, timeout=15.0):
    """os.replace that survives three Windows realities: the browser still
    streams the old file (POSIX rename), a reader or the virus scanner holds
    it for a moment (retry, WinError 5/32), and a temp folder on another drive
    (WinError 17, EXDEV on macOS)."""
    deadline = time.time() + timeout
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError as error:
            cross_device = (error.errno == errno.EXDEV
                            or getattr(error, "winerror", None) == 17)
            if cross_device:
                tmp = dst + ".copy-part"
                shutil.copyfile(src, tmp)
                replace_file(tmp, dst, timeout)
                try:
                    os.remove(src)
                except OSError:
                    pass
                return
            busy = IS_WINDOWS and (isinstance(error, PermissionError)
                                   or getattr(error, "winerror", None) in (5, 32))
            if busy and _posix_rename_windows(src, dst):
                return
            if not busy or time.time() >= deadline:
                raise
            time.sleep(0.2)


def open_shared_read(path):
    """Binary read handle. On Windows with FILE_SHARE_DELETE, so a render can
    replace proxy.mp4 while the browser is still streaming the old one."""
    if not IS_WINDOWS:
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    generic_read = 0x80000000
    share_all = 0x1 | 0x2 | 0x4            # READ | WRITE | DELETE
    open_existing = 3
    normal = 0x80
    handle = create(os.path.abspath(path), generic_read, share_all, None, open_existing, normal, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    return os.fdopen(fd, "rb")


_FONT_CANDIDATES = {
    "bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    ],
    "black": [
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    ],
}


def font_path(preferred=None, kind="bold"):
    """preferred if it exists, else the first system font of that kind.
    A macOS path in an sf_layout.json therefore still renders on Windows."""
    if preferred and os.path.exists(preferred):
        return preferred
    windir = os.environ.get("WINDIR")
    for cand in _FONT_CANDIDATES.get(kind, _FONT_CANDIDATES["bold"]):
        if windir and cand.lower().startswith("c:\\windows\\"):
            cand = os.path.join(windir, cand[len("C:\\Windows\\"):])
        if os.path.exists(cand):
            return cand
    return preferred or _FONT_CANDIDATES[kind][0]


def ffconcat_file_line(path):
    """'file' line for ffmpeg's concat demuxer. Forward slashes work on every
    platform; a single quote is closed, escaped and reopened."""
    p = os.path.abspath(path).replace("\\", "/").replace("'", "'\\''")
    return "file '%s'\n" % p


setup_runtime()
