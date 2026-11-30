import fcntl
import os
import stat
from pathlib import Path


class InstanceLock:
    """One job scheduler or offline migration at a time for each data directory."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def __enter__(self):
        fd = os.open(
            self.root / ".instance.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        self.handle = os.fdopen(fd, "r+")
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            self.handle.close()
            raise RuntimeError("Invalid data directory lock file")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.handle.close()
            raise RuntimeError(
                "The data directory is in use. Stop the running workbench first."
            ) from None
        return self

    def __exit__(self, *exc):
        self.handle.close()
