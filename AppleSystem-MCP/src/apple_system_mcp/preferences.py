"""Read one of macOS's own preference domains without starting ``defaults``."""

import ctypes
import plistlib
import sys
from ctypes import c_bool, c_char_p, c_long, c_uint32, c_void_p
from functools import lru_cache

_UTF8 = 0x08000100
_BINARY_PLIST = 200


@lru_cache(maxsize=1)
def _core_foundation() -> ctypes.CDLL:
    library = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    for name, result, arguments in (
        ("CFRelease", None, [c_void_p]),
        ("CFStringCreateWithCString", c_void_p, [c_void_p, c_char_p, c_uint32]),
        ("CFPreferencesSynchronize", c_bool, [c_void_p] * 3),
        ("CFPreferencesCopyMultiple", c_void_p, [c_void_p] * 4),
        ("CFPropertyListCreateData", c_void_p, [c_void_p, c_void_p, c_long, c_long, c_void_p]),
        ("CFDataGetBytePtr", c_void_p, [c_void_p]),
        ("CFDataGetLength", c_long, [c_void_p]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return library


def copy_domain(domain: str) -> dict[str, object] | None:
    """The domain's values, or None when the ``defaults`` command has to answer.

    Not for app domains: ``defaults`` also looks in a sandboxed app's container, and this finds nothing there.
    Synchronizing first picks up what other programs wrote since the last read.
    """
    if sys.platform != "darwin":
        return None
    library = _core_foundation()

    def constant(name: str) -> c_void_p:
        return c_void_p.in_dll(library, name)

    owned: list[int] = []
    try:
        application = constant("kCFPreferencesAnyApplication")
        if domain != "NSGlobalDomain":
            name = library.CFStringCreateWithCString(None, domain.encode(), _UTF8)
            if not name:
                return None
            owned.append(name)
            application = c_void_p(name)
        scope = (application, constant("kCFPreferencesCurrentUser"), constant("kCFPreferencesAnyHost"))
        library.CFPreferencesSynchronize(*scope)
        values = library.CFPreferencesCopyMultiple(None, *scope)
        if not values:
            return None
        owned.append(values)
        data = library.CFPropertyListCreateData(None, values, _BINARY_PLIST, 0, None)
        if not data:
            return None
        owned.append(data)
        return plistlib.loads(ctypes.string_at(library.CFDataGetBytePtr(data), library.CFDataGetLength(data)))
    finally:
        for reference in owned:
            library.CFRelease(reference)
