"""Trusted HTTPS for every web request NEO makes.

On this laptop the Windows certificate store holds a certificate that makes Python reject valid sites (Open-Meteo, Wikipedia,
ipwho.is) with "certificate has expired", while their real certificates are valid until 2027 (checked 29 Nov 2026). certifi's
up-to-date bundle verifies them correctly. Verification is never turned off: only the list of trusted roots changes.

`install()` registers one urllib opener (public API: urllib.request.install_opener), so every `urlopen` call that does not pass its
own context uses it. Without certifi it does nothing, and the system store is used as before.
"""

import ssl
import urllib.request

_installed = False


def context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def install() -> bool:
    global _installed
    if _installed:
        return True
    try:
        import certifi  # noqa: F401
    except ImportError:
        return False
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=context())))
    _installed = True
    return True
