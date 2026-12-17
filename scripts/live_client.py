import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def read_env(path):
    return dict(
        line.split("=", 1) for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line and "=" in line and not line.startswith("#")
    )


def request(port, path, payload=None, headers=None, expected=200, timeout=95):
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        response = urlopen(req, timeout=timeout)
    except HTTPError as exc:
        if exc.code != expected:
            raise
        response = exc
    with response:
        assert response.status == expected, (path, response.status, expected)
        raw = response.read().decode()
        if response.headers.get_content_type() == "text/event-stream":
            value = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: ")]
        else:
            value = json.loads(raw) if raw else None
        return value, response.headers


def bearer(token):
    return {"Authorization": f"Bearer {token}"}
