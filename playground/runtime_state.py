"""Optional, single-writer Explorer runtime metadata. Never persist request bodies."""

import json
import os
import stat
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from .contract_bridge import check_no_link_components, read_file_bounded

LOG_LIMIT = 256 * 1024
SESSION_LIMIT = 64


def utc_now():
    return datetime.now(UTC).isoformat()


def _alive(pid):
    if type(pid) is not int or not 0 < pid <= 0x7FFFFFFF:
        raise ValueError("Invalid Explorer PID")
    if os.name == "nt":
        # os.kill(pid, 0) on Windows can terminate the target.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # only INVALID_PARAMETER proves absence
        try:
            return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) != 0
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _checked(path):
    path = check_no_link_components(path, label="Explorer state")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected private regular state file")
    return path


def _atomic(path, value):
    _checked(path)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(value).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, _checked(path))
    finally:
        temp.unlink(missing_ok=True)


def _lock(stream):
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise ValueError("Explorer state directory already in use") from None


class ExplorerState:
    def __init__(self, directory, identity, registry_file, products):
        if not os.fspath(directory) or ".." in Path(directory).parts:
            raise ValueError("Invalid Explorer state directory")
        root = check_no_link_components(directory, label="Explorer state")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.pid = root / "explorer.pid"
        self.log = root / "logs" / "explorer.jsonl"
        self.sessions = root / "sessions"
        self.guard = threading.RLock()
        self.sequence = 0
        # Stable inode independent of atomic PID replacements. Close releases on crash too.
        self.owner = _checked(root / ".explorer.lock").open("a+b")
        try:
            self.owner.seek(0)
            _lock(self.owner)
            if _checked(self.pid).exists():
                previous = json.loads(read_file_bounded(self.pid, 4096, label="Explorer PID"))
                pid = previous.get("pid") if isinstance(previous, dict) else previous
                if _alive(pid):
                    raise ValueError("Explorer PID is still active")
            for folder in (self.log.parent, self.sessions):
                check_no_link_components(folder).mkdir(mode=0o700, exist_ok=True)
            _checked(self.log)
            _atomic(self.pid, identity)
            try:
                self.identity = identity
                self.manifest(registry_file, products)
                self.event("startup")
            except BaseException:
                _checked(self.pid).unlink(missing_ok=True)
                raise
        except BaseException:
            self.owner.close()
            raise

    def manifest(self, registry_file, products):
        with self.guard:
            if self.owner.closed:
                raise RuntimeError("Explorer state closed")
            _atomic(
                self.pid.parent / "manifest.json",
                {
                    **self.identity,
                    "state_dir_schema_version": 1,
                    "registry_file": registry_file,
                    "products": [
                        {field: row[field] for field in ("id", "origin", "mode")}
                        for row in products
                    ],
                },
            )

    def event(self, event, product=None):
        with self.guard:
            if self.owner.closed:
                return
            record = {"at_utc": utc_now(), "pid": os.getpid(), "event": event}
            if product is not None and len(product) <= 128:
                record["product"] = product
            line = json.dumps(record).encode() + b"\n"
            path = _checked(self.log)
            if path.exists() and path.stat().st_size + len(line) > LOG_LIMIT:
                os.replace(path, _checked(path.with_suffix(".jsonl.1")))
            with path.open("ab") as stream:
                stream.write(line)

    def run(self, session, product, passed):
        with self.guard:
            if self.owner.closed:
                return
            slot = self.sequence % SESSION_LIMIT
            self.sequence += 1
            _atomic(
                self.sessions / f"run-{slot:02}.json",
                {
                    "at_utc": utc_now(),
                    "session_digest": session,
                    "product": product if len(product) <= 128 else None,
                    "passed": passed is True,
                },
            )

    def close(self):
        with self.guard:
            if self.owner.closed:
                return
            try:
                self.event("shutdown")
            finally:
                try:
                    _checked(self.pid).unlink(missing_ok=True)
                finally:
                    self.owner.close()
