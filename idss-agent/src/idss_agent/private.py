"""Permission-checked local JSON files for credentials and trial artifacts."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from uuid import uuid4

from idss_agent.services import TrialError


def ensure_private_directory(private_root: Path, target: Path) -> None:
    root = private_root.absolute()
    target = target.absolute()
    try:
        parts = target.relative_to(root).parts
    except ValueError:
        raise TrialError("Private artifact path escapes the private root") from None
    if root.is_symlink() or not root.is_dir() or stat.S_IMODE(root.stat().st_mode) != 0o700:
        raise TrialError("Private root must be a real 0700 directory")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise TrialError("Private artifact directory must not be a symlink")
        if not current.exists():
            current.mkdir(mode=0o700)
        if not current.is_dir() or stat.S_IMODE(current.stat().st_mode) != 0o700:
            raise TrialError("Private artifact directory must have mode 0700")


def _check_existing_file(path: Path) -> None:
    if path.is_symlink():
        raise TrialError("Private artifact file must not be a symlink")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise TrialError("Private artifact file must be a regular 0600 file")


def write_new_private_json(path: Path, value: object, private_root: Path) -> None:
    ensure_private_directory(private_root, path.parent)
    _check_existing_file(path)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.flush()
        os.fsync(stream.fileno())


def read_private_json(path: Path, private_root: Path) -> dict:
    ensure_private_directory(private_root, path.parent)
    _check_existing_file(path)
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise TrialError("Private JSON record is invalid")
    return data


def replace_private_json(path: Path, value: object, private_root: Path) -> None:
    ensure_private_directory(private_root, path.parent)
    _check_existing_file(path)
    temp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    write_new_private_json(temp, value, private_root)
    os.replace(temp, path)
