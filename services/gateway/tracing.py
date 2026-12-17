import logging
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import httpx


log = logging.getLogger(__name__)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class AgentTrace:
    def __init__(self, user, session):
        self.user = user
        self.session = session
        self.trace = uuid4().hex
        self.root = uuid4().hex
        self.start = utc()
        self.events = []

    @contextmanager
    def span(self, name):
        started = utc()
        try:
            yield
        finally:
            self.add("span-create", {
                "id": uuid4().hex, "traceId": self.trace, "parentObservationId": self.root,
                "name": name, "startTime": started, "endTime": utc(),
            })

    def add(self, kind, body):
        self.events.append({"id": str(uuid4()), "timestamp": utc(), "type": kind, "body": body})

    async def flush(self, outcome):
        host, public, secret = (
            os.environ.get(key) for key in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
        )
        if not all((host, public, secret)):
            return
        self.add("trace-create", {
            "id": self.trace, "name": "agent-chat", "timestamp": self.start,
            "sessionId": self.session, "userId": self.user, "metadata": {"outcome": outcome},
        })
        self.add("span-create", {
            "id": self.root, "traceId": self.trace, "name": "CHAT", "startTime": self.start, "endTime": utc(),
        })
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.post(
                    f"{host}/api/public/ingestion", auth=(public, secret),
                    json={"batch": [*self.events[-2:], *self.events[:-2]]},
                )
            if not response.is_success or response.json().get("errors"):
                log.warning("Langfuse rejected a chat trace (HTTP %s)", response.status_code)
        except (httpx.HTTPError, ValueError):
            log.warning("Langfuse trace delivery failed")
