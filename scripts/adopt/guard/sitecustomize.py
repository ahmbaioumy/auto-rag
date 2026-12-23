"""Trial egress guard (loaded via PYTHONPATH): logs every non-loopback connect(); blocks it if TRIAL_BLOCK=1."""
import json, os, socket
_orig = socket.socket.connect
def _connect(self, address):
    host = address[0] if isinstance(address, tuple) else str(address)
    if host not in ("127.0.0.1", "::1", "localhost"):
        with open(os.environ["TRIAL_EGRESS_LOG"], "a") as f:
            f.write(json.dumps({"host": host, "port": address[1] if isinstance(address, tuple) else 0, "blocked": os.environ.get("TRIAL_BLOCK") == "1"}) + "\n")
        if os.environ.get("TRIAL_BLOCK") == "1":
            raise OSError("trial: outgoing connection blocked")
    return _orig(self, address)
socket.socket.connect = _connect
