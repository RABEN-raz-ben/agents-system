"""A private POSIX text workspace, rooted by directory file descriptors."""
from __future__ import annotations

import hashlib
import os
import stat
import unicodedata
import uuid
from contextlib import contextmanager
from pathlib import Path

from memory.store import identifier

MAX_BYTES = 65536
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class Workspace:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root, DIR_FLAGS)
        os.close(fd)

    def parts(self, path):
        if not isinstance(path, str) or not 1 <= len(path.encode("utf-8")) <= 512:
            raise ValueError("Invalid workspace path")
        parts = path.split("/")
        if len(parts) > 8:
            raise ValueError("Workspace path is too deep")
        for part in parts:
            # Human approval dialogs must display the same unambiguous file name that
            # will be acted upon. Natural Hebrew text remains supported.
            if (not part or part.startswith(".") or len(part.encode("utf-8")) > 128
                    or "\\" in part or ":" in part
                    or any(unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} for ch in part)):
                raise ValueError("Invalid workspace path")
        return parts

    @staticmethod
    def _project_directory(root, project):
        project = identifier(project)
        # SQLite compares project IDs exactly. On filesystems that fold case
        # (or normalize Unicode), an existing directory can match a different ID.
        alternate = ".project-" + hashlib.sha256(project.encode()).hexdigest()
        try:
            os.stat(alternate, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            return alternate
        folded = project.casefold()
        collision = False
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.name == project:
                    return project
                if entry.name.casefold() == folded:
                    collision = True
        if collision or not project.isascii():
            return alternate
        # Some volume-specific aliases go beyond Unicode case folding.
        try:
            os.stat(project, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            return project
        return alternate

    @contextmanager
    def parent(self, project, path, create=False):
        parts = self.parts(path)
        fd = os.open(self.root, DIR_FLAGS)
        try:
            for part in [self._project_directory(fd, project), *parts[:-1]]:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd, parts[-1]
        finally:
            os.close(fd)

    def _read(self, parent, name):
        fd = os.open(name, READ_FLAGS, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError("Only unlinked-from-other-paths regular files are allowed")
            if info.st_size > MAX_BYTES:
                raise ValueError("File exceeds size limit")
            with open(fd, "rb", closefd=False) as file:
                data = file.read(MAX_BYTES + 1)
        finally:
            os.close(fd)
        if len(data) > MAX_BYTES:
            raise ValueError("File exceeds size limit")
        if b"\x00" in data:
            raise ValueError("Workspace accepts UTF-8 text only")
        content = data.decode("utf-8")
        fingerprint = {"device": info.st_dev, "inode": info.st_ino, "size": len(data),
                       "mtime_ns": info.st_mtime_ns, "sha256": hashlib.sha256(data).hexdigest()}
        return content, fingerprint

    def read(self, project, path):
        with self.parent(project, path) as (parent, name):
            content, fingerprint = self._read(parent, name)
        return {"path": path, "content": content, "size": fingerprint["size"]}

    def fingerprint(self, project, path):
        with self.parent(project, path) as (parent, name):
            return self._read(parent, name)[1]

    def create(self, project, path, content):
        if not isinstance(content, str) or "\x00" in content:
            raise ValueError("Expected UTF-8 text")
        data = content.encode("utf-8")
        if len(data) > MAX_BYTES:
            raise ValueError("File exceeds size limit")
        with self.parent(project, path, create=True) as (parent, name):
            staging = ".create-" + uuid.uuid4().hex
            fd = os.open(staging, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                # Publish only a complete file. Hard-link creation refuses to overwrite any existing name.
                os.link(staging, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            finally:
                os.unlink(staging, dir_fd=parent)
        return {"path": path, "size": len(data)}

    def delete_bound(self, project, path, expected):
        with self.parent(project, path) as (parent, name):
            if self._read(parent, name)[1] != expected:
                raise ValueError("File changed since approval was requested")
            # Check the actual moved entry before unlinking. A process crash here leaves a hidden
            # recoverable entry; the already-consumed approval cannot execute a second time.
            staging = ".delete-" + uuid.uuid4().hex
            os.rename(name, staging, src_dir_fd=parent, dst_dir_fd=parent)
            try:
                if self._read(parent, staging)[1] != expected:
                    raise ValueError("File changed during deletion")
            except BaseException:
                # A concurrently created replacement at the original name must also be preserved.
                os.link(staging, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                os.unlink(staging, dir_fd=parent)
                raise
            os.unlink(staging, dir_fd=parent)
