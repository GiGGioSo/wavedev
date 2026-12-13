import fcntl
import json
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from . import WavedevError, migrate

_after_unlock = ContextVar("after_unlock", default=None)


def wavedev_dir(wave: Path) -> Path:
    return wave / ".wavedev"


@contextmanager
def lock(wave: Path):
    path = wavedev_dir(wave) / "local/wave.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    callbacks = []
    try:
        with path.open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            token = _after_unlock.set(callbacks)
            try:
                yield
            finally:
                _after_unlock.reset(token)
    finally:
        for callback in callbacks:
            callback()


def after_unlock(callback):
    callbacks = _after_unlock.get()
    if callbacks is None:
        raise RuntimeError("after_unlock requires the wave lock")
    callbacks.append(callback)


def read_json(path: Path, default=None):
    try:
        with path.open(encoding="utf-8") as stream:
            return migrate.load(path, json.load(stream))
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise WavedevError(f"{path}: {exc}") from exc


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False)
    try:
        with tmp:
            json.dump(migrate.dump(path, data), tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def replace_file(path: Path, data: bytes) -> None:
    """Atomically replace path inside its existing parent, refusing a symlinked parent or leaf."""
    try:
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise WavedevError(f"unsafe directory {path.parent}: {exc}") from exc
    tmp = f".{path.name}.{uuid4().hex}.tmp"
    try:
        try:
            if stat.S_ISLNK(os.stat(path.name, dir_fd=fd, follow_symlinks=False).st_mode):
                raise WavedevError(f"refusing to replace symlink: {path}")
        except FileNotFoundError:
            pass
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path.name, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
            raise
    finally:
        os.close(fd)


def _line_end(stream, end: int) -> int:
    """Offset after the last newline before end, or zero if none exists."""
    while end:
        start = max(0, end - 8192)
        stream.seek(start)
        newline = stream.read(end - start).rfind(b"\n")
        if newline != -1:
            return start + newline + 1
        end = start
    return 0


def last_jsonl(path: Path) -> dict | None:
    try:
        with path.open("rb") as stream:
            end = _line_end(stream, stream.seek(0, os.SEEK_END))
            if not end:
                return None
            start = _line_end(stream, end - 1)
            stream.seek(start)
            return migrate.load_record(path, json.loads(stream.read(end - start)))
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise WavedevError(f"{path}: {exc}") from exc


def append_jsonl(path: Path, record: dict) -> None:
    """Append under lock(wave); an unterminated tail is not a committed record."""
    line = (json.dumps({"v": migrate.CURRENT, **record}, separators=(",", ":")) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        end = stream.tell()
        if end:
            stream.seek(end - 1)
            if stream.read(1) != b"\n":
                stream.truncate(_line_end(stream, end))
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def read_jsonl(path: Path) -> list[dict]:
    try:
        with path.open("rb") as stream:
            return [migrate.load_record(path, json.loads(line)) for line in stream if line.endswith(b"\n")]
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise WavedevError(f"{path}: {exc}") from exc
