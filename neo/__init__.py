"""NEO: a voice-assisted personal assistant. See README.md for the architecture."""

from neo.core import tls as _tls

_tls.install()          # every HTTPS request verifies against certifi's current roots (neo/core/tls.py)
