"""Transport for private model inputs: numeric loopback only, no proxy or redirect."""

import urllib.error
import urllib.parse
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_request(url: str, data: bytes, timeout: float):
    try:
        parts = urllib.parse.urlsplit(url)
        hosts = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}
        if (parts.scheme not in {"http", "https"} or parts.hostname not in hosts or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment):
            raise ValueError
        host = hosts[parts.hostname]
        if parts.port is not None:
            host += f":{parts.port}"
    except ValueError as exc:
        raise urllib.error.URLError("Private model inputs require a loopback Ollama URL.") from exc
    address = urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))
    request = urllib.request.Request(address, data=data, headers={"Content-Type": "application/json"})
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout)
