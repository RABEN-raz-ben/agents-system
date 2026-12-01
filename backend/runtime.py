import fcntl
import os
import stat
from pathlib import Path


INSTANCE_LOCK = ".instance.lock"
RESTORE_IN_PROGRESS = ".restore-in-progress"
AUTOMATION_RESTORE_HOLD = ".automation-restore-hold"


def mark_restored_state(directory):
    """The importer originates this hold. No file from the archive can grant dispatch."""
    fd = os.open(Path(directory) / AUTOMATION_RESTORE_HOLD, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class InstanceLock:
    """One job scheduler or offline migration at a time for each data directory."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def __enter__(self):
        fd = os.open(
            self.root / INSTANCE_LOCK,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RuntimeError("Invalid data directory lock file")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(
                    "The data directory is in use. Stop the running workbench first."
                ) from None
            if os.path.lexists(self.root / RESTORE_IN_PROGRESS):
                raise RuntimeError("The data directory has an incomplete import. Restore into a fresh destination.")
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    def __exit__(self, *exc):
        os.close(self.fd)
