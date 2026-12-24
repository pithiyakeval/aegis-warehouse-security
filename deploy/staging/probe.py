"""Credential-free loopback readiness probe. Never follows redirects or invokes a model."""
import json
from http.client import HTTPConnection


def fetch(port: int, path: str, expected: int) -> bytes:
    client = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        client.request("GET", path)
        response = client.getresponse()
        if response.status != expected:
            raise ValueError
        return response.read(8192)
    finally:
        client.close()


def probe() -> None:
    health = json.loads(fetch(8000, "/api/v1/health", 200))
    if (health["status"] != "ok" or health["database"]["persistent"] is not True
            or health["journal"] != "durable" or health["worker"] != "recent"):
        raise ValueError
    fetch(3100, "/analyst", 401)


if __name__ == "__main__":
    try:
        probe()
    except Exception:
        raise SystemExit("Staging probe failed. Inspect API, journal, worker and web health.") from None
    print("Staging probe passed.")
