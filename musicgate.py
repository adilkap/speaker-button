"""Is the Mac currently playing audio? (CoreAudio via ctypes, no extra dependencies)

Polls kAudioDevicePropertyDeviceIsRunningSomewhere on the default output device — true
whenever any process is pushing sound to it (Music, Spotify, a YouTube tab, system
sounds). monitor.py uses this to mute the button while audio is playing.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import struct


def _fourcc(code: str) -> int:
    return struct.unpack(">I", code.encode("ascii"))[0]


class _PropertyAddress(ctypes.Structure):
    _fields_ = [("mSelector", ctypes.c_uint32),
                ("mScope", ctypes.c_uint32),
                ("mElement", ctypes.c_uint32)]


_SYSTEM_OBJECT = 1
_DEFAULT_OUTPUT = _fourcc("dOut")        # kAudioHardwarePropertyDefaultOutputDevice
_IS_RUNNING_SOMEWHERE = _fourcc("gone")  # kAudioDevicePropertyDeviceIsRunningSomewhere
_SCOPE_GLOBAL = _fourcc("glob")
_ELEMENT_MAIN = 0


class OutputActivity:
    """output_active() -> True while any app is playing sound through the default output."""

    def __init__(self):
        path = ctypes.util.find_library("CoreAudio")
        if path is None:
            raise OSError("CoreAudio framework not found")
        self._ca = ctypes.cdll.LoadLibrary(path)
        self._ca.AudioObjectGetPropertyData.restype = ctypes.c_int32
        self._ca.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(_PropertyAddress),
            ctypes.c_uint32, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]

    def _get_u32(self, obj: int, selector: int) -> int | None:
        addr = _PropertyAddress(selector, _SCOPE_GLOBAL, _ELEMENT_MAIN)
        val = ctypes.c_uint32(0)
        size = ctypes.c_uint32(ctypes.sizeof(val))
        status = self._ca.AudioObjectGetPropertyData(
            obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(val))
        return val.value if status == 0 else None

    def output_active(self) -> bool:
        dev = self._get_u32(_SYSTEM_OBJECT, _DEFAULT_OUTPUT)   # re-resolve: default can change
        if not dev:
            return False
        return bool(self._get_u32(dev, _IS_RUNNING_SOMEWHERE))
