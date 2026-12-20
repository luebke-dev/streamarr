"""Docker computing provider plugin."""

import asyncio
import logging
import os
import re
import uuid
from datetime import UTC
from typing import Any

import aiodocker

from streamarr.infrastructure.storage.host_path import (
    sanitize_bind_host_path as _sanitize_bind_host_path,
)
from streamarr.modules.computing.providers.base import (
    ComputingBase,
    TaskResult,
    TaskStatus,
)

logger = logging.getLogger(__name__)

# Upper bound so a bogus gpu_limit can't request absurd numbers before
# Docker itself rejects the request.
_MAX_GPU_LIMIT = 16


class DockerComputingProvider(ComputingBase):
    """
    Docker computing provider for running compute tasks in Docker containers.

    Uses aiodocker library for async container management.
    """

    def __init__(self, manifest=None, config=None):
        # A distinct label key also hides these tasks from older global sweepers.
        instance = os.environ.get("STREAMARR_DOCKER_INSTANCE", "")
        if instance and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", instance):
            raise ValueError("Invalid STREAMARR_DOCKER_INSTANCE")
        self._task_label = f"streamarr.{instance}.task_id" if instance else "streamarr.task_id"
        self.config = config or {}
        self.manifest = manifest
        self.client: aiodocker.Docker | None = None
        self._containers: dict[str, str] = {}  # task_id -> container_id
        self._timeout_tasks: dict[str, asyncio.Task] = {}

    async def setup(self):
        """Initialize Docker client.

        ``docker_host`` is honoured so a Podman host or a remote daemon can be
        addressed without editing the environment. It was already advertised in
        the config schema below, but the value was dropped on the floor and the
        client therefore always fell back to environment auto-discovery, which
        only ever probes the Docker socket paths. A Podman installation listens
        on ``/run/podman/podman.sock`` instead, so the configured host is the
        only way to reach it.

        ``aiodocker.Docker`` reads ``DOCKER_HOST`` when passed no URL, so an
        unset option keeps the previous behaviour exactly.
        """
        host = (self.config or {}).get("docker_host") or None
        if isinstance(host, str) and not host.strip():
            host = None
        try:
            self.client = aiodocker.Docker(url=host)
            # Test connection
            await self.client.version()
            logger.info("Docker computing provider initialized (host=%s)", host or "auto")
        except Exception as e:
            logger.error("Failed to initialize Docker client: %s", e)
            raise

    async def close(self):
        """Close Docker client.

        Timeout handlers are bound to the provider lifecycle: on close we
        cancel every pending timeout task and force-stop the container it was
        guarding, otherwise a *guarded* container outliving the provider would
        never be reaped once its timer can no longer fire.

        Long-running, detached containers WITHOUT a timeout (e.g. transcode /
        HLS containers) are intentionally NOT reaped here — they must outlive
        the short-lived provider context that started them and are managed by
        the transcode monitor / orphan cleanup instead. Reaping them on close
        would kill playback the moment the ``ComputingService`` context exits.
        ``self._timeout_tasks`` is instance-local.
        """
        guarded_task_ids = list(self._timeout_tasks.keys())
        for task in list(self._timeout_tasks.values()):
            task.cancel()
        self._timeout_tasks.clear()

        if self.client:
            for task_id in guarded_task_ids:
                try:
                    await self.stop_task(task_id, force=True)
                except Exception as exc:
                    logger.warning(
                        "Failed to stop guarded container for task %s during close: %s",
                        task_id,
                        exc,
                    )
            await self.client.close()
            logger.info("Docker computing provider closed")

    def get_name(self) -> str:
        """Get plugin name."""
        return self.manifest.name

    def get_config_schema(self) -> dict[str, Any]:
        """Get configuration schema for Docker provider."""
        return {
            "docker_host": {
                "type": "string",
                "label": "Docker Host",
                # Podman speaks the same API on its own socket, which is what a
                # quadlet deployment uses. Both paths are named so the field is
                # usable on either runtime.
                "hint": (
                    "Container runtime socket or URL. Docker: "
                    "unix:///var/run/docker.sock. Podman: "
                    "unix:///run/podman/podman.sock (rootful) or "
                    "unix://$XDG_RUNTIME_DIR/podman/podman.sock (rootless). "
                    "Empty = auto-discover."
                ),
                "required": False,
                "default": "unix:///var/run/docker.sock",
                "placeholder": "unix:///var/run/docker.sock",
            }
        }

    async def _resource_limits(self, cpu_limit, memory_limit, labels) -> dict[str, Any]:
        host_config: dict[str, Any] = {}

        # CPU limit: "1000m" = 1 CPU = 1000000000 nanoseconds per 100ms period
        if cpu_limit:
            if cpu_limit.endswith("m"):
                # Millicores (e.g., "1000m" = 1 CPU)
                millicores = int(cpu_limit[:-1])
                # Docker uses NanoCPUs (1 CPU = 1e9)
                host_config["NanoCpus"] = int(millicores * 1_000_000)
            else:
                # Assume whole CPUs
                host_config["NanoCpus"] = int(float(cpu_limit) * 1_000_000_000)

        # Only background analysis competes at reduced CPU weight. Limit new
        # jobs on the game host, never playback, broadcast or game encoders.
        if labels and (
            labels.get("trickplay.type") == "sprite"
            or labels.get("task") in {"chromaprint", "blackdetect"}
        ):
            host_config["CpuShares"] = 128
            # Lightrays names game containers after a 16-digit hex session ID.
            try:
                games = await self.client.containers.list(
                    all=False, filters={"name": ["^/lightrays-[0-9a-f]{16}$"]}
                )
            except (aiodocker.exceptions.DockerError, OSError, TimeoutError) as exc:
                logger.warning("Cannot check for local game sessions: %s", exc)
            else:
                if games:
                    host_config["NanoCpus"] = min(
                        host_config.get("NanoCpus") or 2_000_000_000, 2_000_000_000
                    )

        # Memory limit
        if memory_limit:
            memory_bytes = self._parse_memory(memory_limit)
            host_config["Memory"] = memory_bytes
        return host_config


    @staticmethod
    def _container_process(command, args, env, options):
        process = {}
        if options.get("entrypoint"):
            process["Entrypoint"] = list(options["entrypoint"])
        if options.get("user"):
            process["User"] = str(options["user"])
        if command or args:
            process["Cmd"] = [*(command or []), *(args or [])]
        if env:
            process["Env"] = [f"{k}={v}" for k, v in env.items()]
        return process

    @staticmethod
    def _container_mounts(volumes, devices, gpu_limit, kwargs):
        host_config: dict[str, Any] = {}
        # Volume mounts — every host path is resolved + validated so a caller
        # that ever lets user input into `volumes` can't escape via `..` or
        # relative-path tricks.
        if volumes:
            binds = []
            for host, container in volumes.items():
                safe_host = _sanitize_bind_host_path(host)
                if safe_host != host:
                    logger.info(
                        "Normalising volume host path %r → %r", host, safe_host
                    )
                binds.append(f"{safe_host}:{container}:rw")
            host_config["Binds"] = binds

        # Device mounts (for hardware acceleration)
        if devices:
            host_config["Devices"] = devices

        # Supplementary groups — a container running as a non-root user needs
        # the render/video group to open the hardware-acceleration device.
        group_add = kwargs.get("group_add")
        if group_add:
            host_config["GroupAdd"] = [str(gid) for gid in group_add]

        # GPU support (requires nvidia-docker). Clamp to a sane upper bound so
        # a bogus value surfaces as a local error rather than a late docker
        # daemon rejection.
        if gpu_limit and gpu_limit > 0:
            if gpu_limit > _MAX_GPU_LIMIT:
                logger.warning(
                    "gpu_limit=%d exceeds cap %d, clamping", gpu_limit, _MAX_GPU_LIMIT
                )
                gpu_limit = _MAX_GPU_LIMIT
            gpu_id = kwargs.get("gpu_id")
            if gpu_id is not None and not (isinstance(gpu_id, str) and gpu_id.isdecimal()):
                raise ValueError("Invalid NVIDIA device index")
            host_config["DeviceRequests"] = [
                {
                    "Driver": "nvidia",
                    **({"DeviceIDs": [gpu_id]} if gpu_id is not None else {"Count": gpu_limit}),
                    "Capabilities": [["gpu"]],
                }
            ]

        return host_config

    async def start_task(
        self,
        image: str,
        command: list[str] | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        volumes: dict[str, str] | None = None,
        cpu_limit: str | None = None,
        memory_limit: str | None = None,
        gpu_limit: int | None = None,
        timeout_seconds: int | None = None,
        labels: dict[str, str] | None = None,
        devices: list[dict[str, str]] | None = None,
        **kwargs,
    ) -> str:
        """
        Start a new Docker container for the task.

        Args:
            image: Docker image to use
            command: Command to execute
            args: Arguments for the command
            env: Environment variables
            volumes: Volume mounts {host_path: container_path}
            cpu_limit: CPU limit (e.g., "1000m" = 1 CPU)
            memory_limit: Memory limit (e.g., "2Gi")
            gpu_limit: Number of GPUs
            timeout_seconds: Task timeout
            labels: Container labels
            devices: Device mounts (e.g., for hardware acceleration)
            **kwargs: Additional Docker-specific options

        Returns:
            Task ID (UUID)
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        task_id = str(uuid.uuid4())

        # Build container configuration
        config: dict[str, Any] = {
            "Image": image,
            "Labels": dict(labels or {}),
        }

        # Add task_id to labels
        config["Labels"][self._task_label] = task_id

        config.update(self._container_process(command, args, env, kwargs))
        host_config = await self._resource_limits(cpu_limit, memory_limit, labels)

        host_config.update(self._container_mounts(volumes, devices, gpu_limit, kwargs))
        config["HostConfig"] = host_config

        # Pull image if not present
        try:
            await self.client.images.inspect(image)
        except aiodocker.exceptions.DockerError:
            logger.info("Pulling Docker image: %s", image)
            await self.client.images.pull(image)

        # Create and start container
        try:
            container = await self.client.containers.create(config=config)
            await container.start()

            container_id = container.id
            self._containers[task_id] = container_id

            logger.info(
                "Started Docker task %s (container %s)", task_id, container_id[:12]
            )

            # Handle timeout if specified — keep a strong reference so the
            # event loop doesn't GC the timer mid-flight and leak a runaway
            # container past its deadline.
            if timeout_seconds:
                t = asyncio.create_task(
                    self._timeout_handler(task_id, timeout_seconds),
                    name=f"docker-timeout-{task_id}",
                )
                self._timeout_tasks[task_id] = t
                t.add_done_callback(
                    lambda _t, tid=task_id: self._timeout_tasks.pop(tid, None)
                )

            return task_id

        except Exception as e:
            logger.error("Failed to start Docker task: %s", e)
            raise

    async def _timeout_handler(self, task_id: str, timeout_seconds: int):
        """Handle task timeout."""
        await asyncio.sleep(timeout_seconds)

        # Check if task is still running
        status = await self.get_task_status(task_id)
        if status == "running":
            logger.warning(
                "Task %s timed out after %ss, stopping...", task_id, timeout_seconds
            )
            await self.stop_task(task_id, force=True)

    def _parse_memory(self, memory_limit: str) -> int:
        """Parse memory limit string to bytes."""
        memory_limit = memory_limit.strip()

        # Parse unit
        if memory_limit.endswith("Ki"):
            return int(memory_limit[:-2]) * 1024
        elif memory_limit.endswith("Mi"):
            return int(memory_limit[:-2]) * 1024 * 1024
        elif memory_limit.endswith("Gi"):
            return int(memory_limit[:-2]) * 1024 * 1024 * 1024
        elif memory_limit.endswith("K"):
            return int(memory_limit[:-1]) * 1000
        elif memory_limit.endswith("M"):
            return int(memory_limit[:-1]) * 1000 * 1000
        elif memory_limit.endswith("G"):
            return int(memory_limit[:-1]) * 1000 * 1000 * 1000
        else:
            # Assume bytes
            return int(memory_limit)

    async def _resolve_container(self, task_id: str):
        """The container for ``task_id``, or ``None`` when it does not exist.

        ``_containers`` only knows the tasks *this* provider instance started,
        and every task run builds a fresh one. A container created by another
        process - the API that started a transcode, or an earlier worker run -
        therefore looked up as "not found" and the stop was silently skipped.
        That is how containers left in ``created`` state (an aborted start)
        survived the orphan sweep: it stopped nothing, counted it as stopped,
        and retried the same container every minute forever.

        Falls back to the label every container is started with, and remembers
        the result so the next call is a map hit again.
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        container_id = self._containers.get(task_id)
        if container_id:
            try:
                return await self.client.containers.get(container_id)
            except aiodocker.exceptions.DockerError:
                # Container went away since we started it; look it up by label
                # before concluding it does not exist.
                self._containers.pop(task_id, None)

        containers = await self.client.containers.list(
            all=True, filters={"label": [f"{self._task_label}={task_id}"]}
        )
        if not containers:
            return None

        container = containers[0]
        self._containers[task_id] = container.id
        return container

    async def get_task_status(self, task_id: str) -> str:
        """
        Get current status of a task.

        Returns: "pending", "running", "completed", "failed", "cancelled"
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        container_id = self._containers.get(task_id)
        if not container_id:
            return "failed"

        try:
            container = await self.client.containers.get(container_id)
            info = await container.show()

            state = info["State"]

            if state["Running"]:
                return "running"
            elif state["Status"] == "created":
                return "pending"
            elif state["ExitCode"] == 0:
                return "completed"
            else:
                return "failed"

        except aiodocker.exceptions.DockerError:
            return "failed"

    async def get_task_logs(self, task_id: str, follow: bool = False) -> str:
        """Get logs from a task."""
        container = await self._resolve_container(task_id)
        if container is None:
            raise ValueError(f"Task {task_id} not found")

        try:
            if follow:
                # Stream logs
                logs = []
                async for line in container.log(stdout=True, stderr=True, follow=True):
                    logs.append(line)
                return "".join(logs)
            else:
                # Get all logs
                logs = await container.log(stdout=True, stderr=True)
                return "".join(logs)

        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to get logs for task %s: %s", task_id, e)
            raise

    async def stop_task(self, task_id: str, force: bool = False) -> None:
        """Stop a running task."""
        container = await self._resolve_container(task_id)
        if container is None:
            logger.warning("Task %s not found, cannot stop", task_id)
            return

        try:
            info = await container.show()
            if not info["State"]["Running"]:
                # A container that never started, or already exited, cannot be
                # stopped. Removing it is the caller's next step; failing here
                # would only produce the same warning forever.
                logger.debug(
                    "Docker task %s is not running (status=%s), nothing to stop",
                    task_id,
                    info["State"].get("Status"),
                )
                return

            if force:
                await container.kill()
                logger.info("Killed Docker task %s", task_id)
            else:
                await container.stop()
                logger.info("Stopped Docker task %s", task_id)

        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to stop task %s: %s", task_id, e)
            raise

    async def delete_task(self, task_id: str) -> None:
        """Delete a task and clean up resources."""
        container = await self._resolve_container(task_id)
        if container is None:
            # Already gone - that is the state the caller wanted, so drop the
            # tracking entry instead of warning on every sweep.
            self._containers.pop(task_id, None)
            self._cancel_task_timeout(task_id)
            logger.debug("Docker task %s already gone, nothing to delete", task_id)
            return

        try:
            # Stop if running
            info = await container.show()
            if info["State"]["Running"]:
                await container.stop()

            # Remove container
            await container.delete()

            # Remove from tracking
            self._containers.pop(task_id, None)
            self._cancel_task_timeout(task_id)

            logger.info("Deleted Docker task %s", task_id)

        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to delete task %s: %s", task_id, e)
            raise

    def _cancel_task_timeout(self, task_id: str) -> None:
        """Cancel any pending timeout handler - the container is gone."""
        timeout_task = self._timeout_tasks.pop(task_id, None)
        if timeout_task is not None:
            timeout_task.cancel()

    async def list_tasks(
        self, labels: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """
        List tasks, optionally filtered by labels.

        Returns:
            List of task dictionaries with task_id, status, container_id
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        # Build label filter
        filters = {"label": [self._task_label]}
        if labels:
            for key, value in labels.items():
                filters["label"].append(f"{key}={value}")

        try:
            containers = await self.client.containers.list(all=True, filters=filters)

            tasks = []
            for container in containers:
                info = await container.show()
                container_labels = info.get("Config", {}).get("Labels", {})
                task_id = container_labels.get(self._task_label)

                if task_id:
                    state = info["State"]
                    if state["Running"]:
                        status = "running"
                    elif state["Status"] == "created":
                        status = "pending"
                    elif state["ExitCode"] == 0:
                        status = "completed"
                    else:
                        status = "failed"

                    tasks.append(
                        {
                            "task_id": task_id,
                            "container_id": container.id,
                            "status": status,
                            "exit_code": state.get("ExitCode"),
                            "labels": container_labels,
                        }
                    )

            return tasks

        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to list tasks: %s", e)
            raise

    async def get_task_result(self, task_id: str) -> TaskResult:
        """Get the complete result of a Docker task."""
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        container_id = self._containers.get(task_id)
        if not container_id:
            raise ValueError(f"Task {task_id} not found")

        try:
            container = self.client.containers.container(container_id)
            info = await container.show()
            state = info["State"]

            if state["Running"]:
                status = TaskStatus.RUNNING
            elif state["Status"] == "created":
                status = TaskStatus.PENDING
            elif state["ExitCode"] == 0:
                status = TaskStatus.COMPLETED
            else:
                status = TaskStatus.FAILED

            logs = await container.log(stdout=True, stderr=True)
            stdout = "\n".join(logs) if logs else None

            return TaskResult(
                task_id=task_id,
                status=status,
                exit_code=state.get("ExitCode"),
                stdout=stdout,
                error=state.get("Error") or None,
            )
        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to get result for task %s: %s", task_id, e)
            raise

    async def cleanup_completed_tasks(self, max_age_hours: int = 24) -> int:
        """Clean up completed Docker containers older than max_age_hours."""
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        from datetime import datetime, timedelta

        cutoff = datetime.now(UTC) - timedelta(hours=max_age_hours)
        cleaned = 0

        try:
            containers = await self.client.containers.list(
                all=True, filters={"label": [self._task_label]}
            )
            for container in containers:
                info = await container.show()
                state = info["State"]
                if not state["Running"] and state.get("FinishedAt"):
                    finished_str = state["FinishedAt"]
                    # Docker returns ISO format with possible nanosecond precision
                    finished_str = finished_str.split(".")[0] + "+00:00"
                    finished = datetime.fromisoformat(finished_str)
                    if finished < cutoff:
                        task_id = info.get("Config", {}).get("Labels", {}).get(
                            self._task_label
                        )
                        await container.delete(force=True)
                        if task_id and task_id in self._containers:
                            del self._containers[task_id]
                        cleaned += 1
        except aiodocker.exceptions.DockerError as e:
            logger.error("Failed to cleanup tasks: %s", e)
            raise

        logger.info("Cleaned up %s completed Docker tasks", cleaned)
        return cleaned
