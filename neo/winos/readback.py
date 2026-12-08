"""Reading the machine's state back, so NEO can check what an action did (see neo/outcome.py).

Reads: the master volume level and mute state (Windows Core Audio), where the Screenshots folder is (Windows known folders), and the
text of the box that has the keyboard (UI Automation, only the value Windows reports for that one box). Writes: nothing.
Every function returns None when it cannot read, never raises.
"""

import ctypes
import sys
from pathlib import Path

_CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_FOLDERID_SCREENSHOTS = "{B7BEDE81-DF94-4682-A7D8-57A52620B86F}"
_UIA_VALUE_PATTERN_AVAILABLE = 30043
_UIA_VALUE_VALUE = 30045

_interfaces = None


def _audio_interfaces():
    """The two Core Audio interfaces NEO needs, declared once. Method order must match the Windows headers exactly."""
    global _interfaces
    if _interfaces is None:
        from ctypes import POINTER, c_float, c_uint, c_void_p
        from ctypes.wintypes import BOOL, DWORD

        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

        class IAudioEndpointVolume(IUnknown):
            _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
            _methods_ = [
                COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p)),
                COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p)),
                COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint))),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float), (["in"], POINTER(GUID))),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float), (["in"], POINTER(GUID))),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float))),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float))),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint), (["in"], c_float), (["in"], POINTER(GUID))),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint), (["in"], c_float), (["in"], POINTER(GUID))),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint), (["out"], POINTER(c_float))),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint), (["out"], POINTER(c_float))),
                COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL), (["in"], POINTER(GUID))),
                COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL))),
            ]

        class IMMDevice(IUnknown):
            _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
            _methods_ = [
                COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID)), (["in"], DWORD), (["in"], c_void_p),
                          (["out"], POINTER(POINTER(IUnknown)))),
            ]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            _methods_ = [
                COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_uint), (["in"], DWORD), (["out"], POINTER(c_void_p))),
                COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_uint), (["in"], c_uint), (["out"], POINTER(POINTER(IMMDevice)))),
            ]

        _interfaces = (IAudioEndpointVolume, IMMDeviceEnumerator)
    return _interfaces


def read_volume() -> tuple[int, bool] | None:
    """(master volume 0-100, muted) of the default speakers, or None."""
    if sys.platform != "win32":
        return None
    try:
        import comtypes
        from comtypes import CLSCTX_ALL, GUID

        try:
            comtypes.CoInitialize()          # NEO may call this from a worker thread
        except OSError:
            pass
        IAudioEndpointVolume, IMMDeviceEnumerator = _audio_interfaces()
        enumerator = comtypes.CoCreateInstance(GUID(_CLSID_MMDEVICE_ENUMERATOR), IMMDeviceEnumerator, CLSCTX_ALL)
        device = enumerator.GetDefaultAudioEndpoint(0, 1)          # eRender, eMultimedia
        endpoint = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        return round(endpoint.GetMasterVolumeLevelScalar() * 100), bool(endpoint.GetMute())
    except Exception:
        return None


def screenshots_folder() -> Path | None:
    """Where Windows + Print Screen saves pictures (it may be moved, for example into OneDrive)."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        folder_id = GUID()
        ctypes.oledll.ole32.CLSIDFromString(_FOLDERID_SCREENSHOTS, ctypes.byref(folder_id))
        path = ctypes.c_wchar_p()
        ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path))
        if not path.value:
            return None
        found = Path(path.value)
        ctypes.windll.ole32.CoTaskMemFree(path)
        return found
    except Exception:
        return None


def focused_value() -> str | None:
    """The text Windows reports for the box that has the keyboard, or None if that program does not report it."""
    if sys.platform != "win32":
        return None
    try:
        import warnings

        with warnings.catch_warnings():              # pywinauto warns when COM was set up first (by the volume reader); harmless
            warnings.simplefilter("ignore", UserWarning)
            from pywinauto.uia_defines import IUIA

        element = IUIA().iuia.GetFocusedElement()
        if not element.GetCurrentPropertyValue(_UIA_VALUE_PATTERN_AVAILABLE):
            return None
        value = element.GetCurrentPropertyValue(_UIA_VALUE_VALUE)
        return None if value is None else str(value)
    except Exception:
        return None
