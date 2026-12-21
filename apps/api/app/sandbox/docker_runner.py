import io
import re
import tarfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import docker
from docker.errors import NotFound
from docker.types import LogConfig, Mount
from requests.exceptions import ReadTimeout

from app.config import settings
from app.runtime.file_ops import MAX_TREE, controlled_files, current_tree
from app.runtime.schema_validator import ToolError

TIMEOUT = 120


def test_command(suite: str) -> tuple[str, list[str]]:
    cfg = settings()
    if suite == "python":
        return cfg.sandbox_python_image, ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if suite == "vitest":
        return cfg.sandbox_node_image, ["node", "/node_modules/vitest/vitest.mjs", "run"]
    if suite == "jest":
        return cfg.sandbox_node_image, ["node", "/node_modules/jest/bin/jest.js", "--runInBand"]
    raise ToolError("UNKNOWN_TEST_SUITE", f"Unsupported suite: {suite}")


def snapshot(root: Path, expected_tree: str) -> bytes:
    if current_tree(root) != expected_tree:
        raise ToolError("WORKSPACE_DIVERGED", "Workspace changed since test approval")
    stream = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for relative, path in controlled_files(root):
            data = path.read_bytes()
            total += len(data)
            if total > MAX_TREE:
                raise ToolError("WORKSPACE_LIMIT", "Snapshot exceeds managed workspace size")
            entry = tarfile.TarInfo(relative)
            entry.size = len(data)
            entry.mode = 0o444
            archive.addfile(entry, io.BytesIO(data))
    if current_tree(root) != expected_tree:
        raise ToolError("WORKSPACE_DIVERGED", "Workspace changed during test snapshot")
    return stream.getvalue()


def docker_test(
    receipt_id: str, root: Path, suite: str, expected_tree: str, *, fault: Callable[[str], None] | None = None
) -> dict:
    client = docker.from_env(timeout=30)
    image, command = test_command(suite)
    name = f"specforge-test-{receipt_id}"
    labels = {"specforge.receipt": receipt_id, "specforge.tree": expected_tree}
    shared = dict(
        network_mode="none",
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        read_only=True,
        mem_limit="1g",
        nano_cpus=1_000_000_000,
        pids_limit=128,
        tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=64m"},
        log_config=LogConfig(type="json-file", config={"max-size": "4m", "max-file": "2"}),
    )
    try:
        container = client.containers.get(name)
    except NotFound:
        payload = snapshot(root, expected_tree)
        volume = client.volumes.create(name=name, labels=labels)
        if any((volume.attrs.get("Labels") or {}).get(key) != value for key, value in labels.items()):
            raise ToolError("SANDBOX_IDENTITY_MISMATCH", "Snapshot volume belongs to another job") from None
        try:
            stager = client.containers.get(f"{name}-staging")
            if any(stager.labels.get(key) != value for key, value in labels.items()):
                raise ToolError("SANDBOX_IDENTITY_MISMATCH", "Staging container belongs to another job")
            stager.remove(force=True)
        except NotFound:
            pass
        stager = client.containers.create(
            image,
            entrypoint=[],
            command=["/bin/true"],
            name=f"{name}-staging",
            labels=labels,
            **shared,
            mounts=[Mount("/workspace", name, type="volume")],
        )
        try:
            if not stager.put_archive("/workspace", payload):
                raise ToolError("SANDBOX_SNAPSHOT_FAILED", "Docker rejected the test snapshot")
        finally:
            stager.remove(force=True)
        container = client.containers.create(
            image,
            command,
            entrypoint=[],
            name=name,
            user="1000:1000",
            working_dir="/workspace",
            labels=labels,
            mounts=[Mount("/workspace", name, type="volume", read_only=True)],
            environment={"PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp", "CI": "true"},
            **shared,
        )
    if any(container.labels.get(key) != value for key, value in labels.items()):
        raise ToolError("SANDBOX_IDENTITY_MISMATCH", "Existing sandbox does not match this receipt")
    container.reload()
    if container.status == "created":
        container.start()
    if fault:
        fault("sandbox_started")
    container.reload()
    timed_out = False
    if container.status == "running":
        started = datetime.fromisoformat(container.attrs["State"]["StartedAt"].replace("Z", "+00:00"))
        remaining = TIMEOUT - (datetime.now(UTC) - started).total_seconds()
        try:
            if remaining <= 0:
                raise ReadTimeout()
            container.wait(timeout=remaining)
        except ReadTimeout:
            container.kill()
            timed_out = True
    container.reload()
    stdout = container.logs(stdout=True, stderr=True).decode("utf-8", "replace")
    exit_code = 124 if timed_out else container.attrs["State"]["ExitCode"]
    passed = re.findall(r"(\d+) passed", stdout)
    failed = re.findall(r"(\d+) failed", stdout)
    return {
        "exit_code": exit_code,
        "log": stdout,
        "command": command,
        "passed_count": int(passed[-1]) if passed else 0,
        "failed_count": int(failed[-1]) if failed else 0,
        "workspace_tree_hash": expected_tree,
    }


def cleanup(receipt_id: str) -> None:
    client = docker.from_env(timeout=30)
    name = f"specforge-test-{receipt_id}"
    for container_name in (name, f"{name}-staging"):
        try:
            container = client.containers.get(container_name)
            if container.labels.get("specforge.receipt") == receipt_id:
                container.remove(force=True)
        except NotFound:
            pass
    try:
        volume = client.volumes.get(name)
        if volume.attrs.get("Labels", {}).get("specforge.receipt") == receipt_id:
            volume.remove()
    except NotFound:
        pass
