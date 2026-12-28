"""Isolated package reader. Receives only read descriptors and a pipe.

Load the parser before installing the syscall filter. No archive bytes enter
libarchive until the filter is active. The parent validates every output name
and length and is the only process permitted to create files.
"""

import bisect
import codecs
import ctypes
import errno
import json
import logging
import os
import resource
import signal
import sys
from itertools import accumulate

import libarchive  # type: ignore[import-untyped]
import rarfile  # type: ignore[import-untyped]
from libarchive import ffi


def restrict() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3600, 3600))
    signal.alarm(3600)
    sec = ctypes.CDLL("libseccomp.so.2")
    sec.seccomp_init.argtypes = [ctypes.c_uint32]
    sec.seccomp_init.restype = ctypes.c_void_p
    sec.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    sec.seccomp_load.argtypes = [ctypes.c_void_p]
    sec.seccomp_release.argtypes = [ctypes.c_void_p]
    sec.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    context = sec.seccomp_init(0x00050000 | errno.EPERM)
    if not context:
        raise RuntimeError
    try:
        # Files and destinations are passed by descriptor. No new files,
        # sockets, process creation, signals to other processes or execution.
        for name in (
            "read",
            "write",
            "close",
            "readv",
            "writev",
            "pread64",
            "lseek",
            "fstat",
            "brk",
            "mmap",
            "mremap",
            "munmap",
            "madvise",
            "mprotect",
            "clock_gettime",
            "getrandom",
            "futex",
            "gettid",
            "getpid",
            "rt_sigaction",
            "rt_sigprocmask",
            "rt_sigreturn",
            "sigaltstack",
            "exit",
            "exit_group",
        ):
            number = sec.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and sec.seccomp_rule_add(context, 0x7FFF0000, number, 0):
                raise RuntimeError
        if sec.seccomp_load(context):
            raise RuntimeError
    finally:
        sec.seccomp_release(context)


class Parts:
    """One seekable view over contiguous split volumes without a second copy."""

    def __init__(self, descriptors: list[int]):
        self.inputs = descriptors
        self.end = list(accumulate(os.fstat(fd).st_size for fd in descriptors))
        self.at = 0
        self.invalid = False

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, offset, whence):
        # Exceptions in a ctypes callback do not reach the caller.
        if whence not in (0, 1, 2):
            self.invalid = True
            self.at = -1
        else:
            self.at = (0, self.at, self.end[-1])[whence] + offset
            if self.at < 0:
                self.invalid = True
        return self.at

    def readinto(self, buffer):
        if self.invalid:
            return -1
        idx = bisect.bisect_right(self.end, self.at)
        if idx == len(self.end):
            return 0
        offset = self.at - (self.end[idx - 1] if idx else 0)
        try:
            result = os.pread(
                self.inputs[idx], min(len(buffer), self.end[idx] - self.at), offset
            )
            if result:
                memoryview(buffer).cast("B")[: len(result)] = result
                self.at += len(result)
                return len(result)
        except (ValueError, TypeError, OverflowError, OSError):
            self.invalid = True
        self.invalid = True
        return -1


class RefuseWarnings(logging.Handler):
    def emit(self, record):
        # libarchive may report an integrity failure as a warning.
        raise ValueError


def _rar_members(fd: int):
    # Some libarchive builds silently accept damaged RAR payloads. Read just
    # the headers independently inside the same sandbox. Never ask rarfile to
    # extract data or to locate another volume.
    ended = False
    count = 0

    def check(header):
        nonlocal ended, count
        count += 1
        if count > 100_002:
            raise ValueError
        if header.type == rarfile.RAR_BLOCK_MAIN:
            if header.flags & rarfile.RAR_MAIN_VOLUME:
                raise ValueError
        elif header.type == rarfile.RAR_BLOCK_ENDARC:
            if header.flags & rarfile.RAR_ENDARC_NEXT_VOLUME:
                raise ValueError
            ended = True
        elif header.type == rarfile.RAR_BLOCK_FILE:
            if header.flags & (
                rarfile.RAR_FILE_SPLIT_BEFORE | rarfile.RAR_FILE_SPLIT_AFTER
            ):
                raise ValueError
            if header.file_redir or header.is_symlink() or header.needs_password():
                raise ValueError

    with (
        open(fd, "rb", closefd=False) as handle,
        rarfile.RarFile(
            handle, info_callback=check, errors="strict", part_only=True
        ) as archive,
    ):
        if not ended or archive.needs_password():
            raise ValueError
        return archive.infolist()


def _entries(entries, mode: str, fd: int):
    if mode in {"rar", "rar5"}:
        yield from zip(entries, _rar_members(fd), strict=True)
    else:
        for entry in entries:
            yield entry, None


def _copy_file(entry, header, size: int, dest):
    digest = None
    if header is not None:
        if header.CRC is not None:
            digest, expected = rarfile.CRC32Context(), header.CRC
        elif header.blake2sp_hash is not None:
            digest, expected = rarfile.Blake2SP(), header.blake2sp_hash
        else:
            raise ValueError
    for block in entry.get_blocks(256 * 1024):
        size -= len(block)
        if size < 0:
            raise ValueError
        if digest is not None:
            digest.update(block)
        dest.write(block)
    if size or (digest is not None and digest.digest() != expected):
        raise ValueError


def _verify_header(entry, header):
    if (
        header.filename.rstrip("/") != entry.pathname.rstrip("/")
        or header.is_dir() != entry.isdir
        or header.file_size != entry.size
    ):
        raise ValueError


def main():
    mode, *inputs = sys.argv[1:]
    volumes = Parts([int(i) for i in inputs])
    dest = sys.stdout.buffer
    logging.getLogger("libarchive").addHandler(RefuseWarnings())
    ffi.get_read_format_function(mode)
    ffi.get_read_filter_function("none")
    if mode in {"rar", "rar5"}:
        codecs.lookup(rarfile.DEFAULT_CHARSET)
        codecs.lookup("utf-16-le")
    # libarchive supplies decoded Unicode names first. ZIP's unflagged
    # fallback is CP437. Load its decoder before file access is disabled.
    codec = "cp437" if mode == "zip_seekable" else "utf-8"
    codecs.lookup(codec)
    restrict()
    with libarchive.stream_reader(
        volumes,
        format_name=mode,
        filter_name="none",
        header_codec=codec,
        block_size=256 * 1024,
    ) as entries:
        for entry, header in _entries(entries, mode, volumes.inputs[0]):
            if header is not None:
                _verify_header(entry, header)
            if entry.islnk or entry.issym or not (entry.isfile or entry.isdir):
                raise ValueError
            name = entry.pathname
            if not isinstance(name, str):
                raise ValueError
            if entry.isdir and name in (".", "./"):
                continue
            if name.startswith("./"):
                name = name[2:]
            length = 0 if entry.isdir else entry.size
            if not isinstance(length, int) or length < 0 or len(name) > 2048:
                raise ValueError
            dest.write(
                json.dumps([name, length, entry.isdir], ensure_ascii=True).encode()
                + b"\n"
            )
            if entry.isfile:
                _copy_file(entry, header, length, dest)
    if volumes.invalid:
        raise ValueError
    dest.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        os._exit(1)
