import os
import time
from contextlib import closing
from hmac import compare_digest
from threading import BoundedSemaphore

import docker
from docker.errors import DockerException, NotFound
from docker.types import LogConfig, Ulimit
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, Field
from requests.exceptions import RequestException


IMAGE = "python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
RUNS = Counter("day28_sandbox_runs_total", "Isolated Python executions", ("outcome",))
SLOTS = BoundedSemaphore(2)
app = FastAPI()


class Program(BaseModel):
    code: str = Field(min_length=1, max_length=8000)


def auth(authorization: str = Header(default="")):
    if not compare_digest(authorization.encode(), f"Bearer {os.environ['SANDBOX_TOKEN']}".encode()):
        raise HTTPException(401, "Invalid sandbox credentials")


def execute(code):
    started = time.monotonic()
    runtime = os.environ.get("SANDBOX_RUNTIME", "runc")
    with closing(docker.DockerClient(base_url="unix:///var/run/docker.sock", timeout=15)) as engine:
        container = engine.containers.create(
            IMAGE, ["python", "-I", "-B", "-c", code], user="65534:65534",
            network_mode="none", read_only=True, cap_drop=["ALL"], security_opt=["no-new-privileges:true"],
            pids_limit=32, mem_limit="128m", memswap_limit="128m", nano_cpus=500_000_000,
            tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=16m,mode=1777"},
            ulimits=[Ulimit(name="nofile", soft=64, hard=64)], runtime=runtime,
            use_config_proxy=False, stdin_open=False, init=True,
            log_config=LogConfig(type="json-file", config={"max-size": "16k", "max-file": "1"}),
            labels={"vin-day28.sandbox": "job"},
        )
        try:
            container.start()
            state, timed_out = wait_for_exit(container)
            return {
                "exit_code": state["ExitCode"], "timed_out": timed_out,
                "stdout": container.logs(stdout=True, stderr=False, tail=200)[-4000:].decode(errors="replace"),
                "stderr": container.logs(stdout=False, stderr=True, tail=200)[-2000:].decode(errors="replace"),
                "oom_killed": state["OOMKilled"],
                "runtime": container.attrs["HostConfig"]["Runtime"],
                "seconds": round(time.monotonic() - started, 3),
            }
        finally:
            try:
                container.remove(force=True)
            except NotFound:
                pass


def wait_for_exit(container):
    deadline = time.monotonic() + 10
    while True:
        container.reload()
        state = container.attrs["State"]
        if not state["Running"]:
            return state, False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(remaining, 0.2))
    try:
        container.kill()
    except docker.errors.APIError as exc:
        if exc.status_code != 409:
            raise
    container.wait(timeout=5)
    container.reload()
    return container.attrs["State"], True


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def metrics(authorization: str = Header(default="")):
    key = os.environ.get("METRICS_TOKEN", "")
    if not key or not compare_digest(authorization.encode(), f"Bearer {key}".encode()):
        auth(authorization)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/run", dependencies=[Depends(auth)])
def run(program: Program):
    if not SLOTS.acquire(blocking=False):
        raise HTTPException(429, "Sandbox is busy")
    try:
        result = execute(program.code)
    except (DockerException, RequestException):
        RUNS.labels("error").inc()
        raise HTTPException(503, "Sandbox execution unavailable") from None
    finally:
        SLOTS.release()
    RUNS.labels("timeout" if result["timed_out"] else "ok" if result["exit_code"] == 0 else "error").inc()
    return result


@app.get("/probe", dependencies=[Depends(auth)])
def probe():
    result = run(Program(code="import platform; print(platform.release())"))
    if result["exit_code"] != 0:
        raise HTTPException(503, "Sandbox probe failed")
    return {"runtime": result["runtime"], "kernel": result["stdout"].strip()}
