"""NUR VERSUCH"""
import os
from drive import krypto

def app(env, start_response):
    try:
        g = int(krypto.marke_lesen("probe", env["PATH_INFO"].rsplit("/", 1)[1])["g"])
    except Exception as exc:
        start_response("403 Forbidden", [("Content-Type", "text/plain")])
        return [type(exc).__name__.encode()]
    start_response("200 OK", [("Content-Type", "application/octet-stream"), ("Content-Length", str(g))])
    return (os.urandom(min(4_000_000, g - i)) for i in range(0, g, 4_000_000))
