"""Windows process and named-object lifetimes used by the journal launchers."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes


# Named kernel objects disappear when their last handle closes, including on a
# crash. Each launcher holds a client handle; only the serving process holds ready.
kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def function(name, result, *arguments):
    fn = getattr(kernel, name)
    fn.argtypes, fn.restype = arguments, result
    return fn


create_event = function("CreateEventW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
open_event = function("OpenEventW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
create_mutex = function("CreateMutexW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
release_mutex = function("ReleaseMutex", wintypes.BOOL, wintypes.HANDLE)
close_handle = function("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
wait = function("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
open_process = function("OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258


@contextmanager
def handle(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield value
    finally:
        close_handle(value)


def event_exists(name):
    value = open_event(SYNCHRONIZE, False, name)
    if not value and ctypes.get_last_error() == 2:  # ERROR_FILE_NOT_FOUND
        return False
    with handle(value):
        return True


@contextmanager
def lifecycle_lock(key):
    with handle(create_mutex(None, False, key + "-lock")) as mutex:
        result = wait(mutex, 60000)
        if result == WAIT_TIMEOUT:
            raise TimeoutError("等待工作手记服务超时，请重试。")
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            release_mutex(mutex)
