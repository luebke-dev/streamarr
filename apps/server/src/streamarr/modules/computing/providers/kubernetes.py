"""Kubernetes computing provider plugin."""

import logging
import re
import uuid
from datetime import UTC
from typing import Any

from kubernetes_asyncio import client, config
from kubernetes_asyncio.client import ApiException

from streamarr.infrastructure.storage.host_path import (
    sanitize_bind_host_path as _sanitize_host_path,
)
from streamarr.modules.computing.providers.base import (
    ComputingBase,
    TaskResult,
    TaskStatus,
)

logger = logging.getLogger(__name__)


_TASK_LABELS = {"app": "streamarr", "component": "computing"}
_TASK_SELECTOR = ",".join(f"{key}={value}" for key, value in _TASK_LABELS.items())


def _job_name(task_id: str) -> str:
    return f"streamarr-task-{task_id[:8]}"


def _task_status(status: client.V1JobStatus | None) -> TaskStatus:
    if status is None:
        return TaskStatus.PENDING
    if status.failed:
        return TaskStatus.FAILED
    if status.succeeded:
        return TaskStatus.COMPLETED
    if status.active:
        return TaskStatus.RUNNING
    return TaskStatus.PENDING


def _resources(cpu: str | None, memory: str | None, gpu: int | None):
    limits = {}
    if cpu:
        limits["cpu"] = cpu
    if memory:
        limits["memory"] = memory
    if gpu and gpu > 0:
        limits["nvidia.com/gpu"] = str(gpu)
    if not limits:
        return client.V1ResourceRequirements()
    return client.V1ResourceRequirements(limits=limits, requests=limits.copy())


def _mounts(volumes: dict[str, str] | None):
    mounts, sources = [], []
    for idx, (source, path) in enumerate((volumes or {}).items()):
        name = f"vol-{idx}"
        volume = client.V1Volume(name=name)
        if source.startswith("/"):
            volume.host_path = client.V1HostPathVolumeSource(
                path=_sanitize_host_path(source), type="Directory"
            )
        else:
            volume.persistent_volume_claim = client.V1PersistentVolumeClaimVolumeSource(
                claim_name=source
            )
        sources.append(volume)
        mounts.append(client.V1VolumeMount(name=name, mount_path=path))
    return mounts or None, sources or None


class KubernetesComputingProvider(ComputingBase):
    """
    Kubernetes computing provider for running compute tasks as Kubernetes Jobs.

    Uses kubernetes_asyncio library for async API operations.
    Creates Jobs with single-pod templates for each task.
    """

    def __init__(self, manifest=None, plugin_config=None):
        self.config = plugin_config or {}
        self.manifest = manifest
        self.api_client: client.ApiClient | None = None
        self.batch_v1: client.BatchV1Api | None = None
        self.core_v1: client.CoreV1Api | None = None
        self.namespace: str = self.config.get("namespace", "default")
        self.job_ttl: int = self.config.get("job_ttl_seconds", 3600)  # 1 hour default

    async def setup(self):
        """Initialize Kubernetes client."""
        try:
            # Try in-cluster config first
            try:
                config.load_incluster_config()
                logger.info("Loaded in-cluster Kubernetes configuration")
            except config.ConfigException:
                # Fall back to kubeconfig
                await config.load_kube_config()
                logger.info("Loaded Kubernetes configuration from kubeconfig")

            self.api_client = client.ApiClient()
            self.batch_v1 = client.BatchV1Api(self.api_client)
            self.core_v1 = client.CoreV1Api(self.api_client)

            # Test connection
            await self.batch_v1.get_api_resources()
            logger.info(
                "Kubernetes computing provider initialized (namespace: %s)",
                self.namespace,
            )

        except Exception as e:
            logger.error("Failed to initialize Kubernetes client: %s", e)
            raise

    async def close(self):
        """Close Kubernetes client."""
        if self.api_client:
            await self.api_client.close()
            logger.info("Kubernetes computing provider closed")

    def get_name(self) -> str:
        """Get plugin name."""
        return self.manifest.name

    def get_config_schema(self) -> dict[str, Any]:
        """Get configuration schema for Kubernetes provider."""
        return {
            "namespace": {
                "type": "string",
                "label": "Namespace",
                "hint": "Kubernetes namespace for jobs (default: default)",
                "required": False,
                "default": "default",
                "placeholder": "default",
            },
            "job_ttl_seconds": {
                "type": "number",
                "label": "Job TTL (seconds)",
                "hint": "Time to keep completed/failed jobs (default: 3600)",
                "required": False,
                "default": 3600,
                "placeholder": "3600",
                "min": 0,
            },
        }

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
        Start a new Kubernetes Job for the task.

        Args:
            image: Container image to use
            command: Command to execute (overrides ENTRYPOINT)
            args: Arguments for the command
            env: Environment variables
            volumes: Volume mounts {pvc_name: mount_path} or {host_path: mount_path}
            cpu_limit: CPU limit (e.g., "1000m" or "1")
            memory_limit: Memory limit (e.g., "2Gi")
            gpu_limit: Number of GPUs (requires node with GPU)
            timeout_seconds: Job timeout (activeDeadlineSeconds)
            labels: Job labels
            devices: Device mounts (not directly supported in Kubernetes, requires hostPath volumes)
            **kwargs: Additional Kubernetes-specific options (e.g., node_selector, tolerations)

        Returns:
            Task ID (UUID)
        """
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")

        task_id = str(uuid.uuid4())
        job_name = _job_name(task_id)

        job_labels = {**(labels or {}), **_TASK_LABELS, "streamarr.task_id": task_id}
        mounts, sources = _mounts(volumes)
        # With an explicit entrypoint, ComputingService supplies the program's
        # arguments in command, as it does for the Docker provider.
        if entrypoint := kwargs.get("entrypoint"):
            args = [*(command or []), *(args or [])] or None
            command = list(entrypoint)
        container = client.V1Container(
            name="task",
            image=image,
            command=command,
            args=args,
            env=[client.V1EnvVar(name=k, value=v) for k, v in (env or {}).items()],
            resources=_resources(cpu_limit, memory_limit, gpu_limit),
            volume_mounts=mounts,
        )
        pod_spec = client.V1PodSpec(
            containers=[container],
            restart_policy="Never",
            volumes=sources,
            node_selector=kwargs.get("node_selector"),
            tolerations=kwargs.get("tolerations"),
        )

        # Build pod template
        pod_template = client.V1PodTemplateSpec(
            metadata=client.V1ObjectMeta(labels=job_labels),
            spec=pod_spec,
        )

        # Build job spec
        job_spec = client.V1JobSpec(
            template=pod_template,
            backoff_limit=0,  # Don't retry failed jobs
            ttl_seconds_after_finished=self.job_ttl,  # Auto-cleanup
        )

        # Add timeout if specified
        if timeout_seconds:
            job_spec.active_deadline_seconds = timeout_seconds

        # Build job
        job = client.V1Job(
            api_version="batch/v1",
            kind="Job",
            metadata=client.V1ObjectMeta(name=job_name, labels=job_labels),
            spec=job_spec,
        )

        # Create job
        try:
            await self.batch_v1.create_namespaced_job(
                namespace=self.namespace, body=job
            )
            logger.info("Started Kubernetes task %s (job %s)", task_id, job_name)
            return task_id

        except ApiException as e:
            logger.error("Failed to start Kubernetes task: %s", e)
            raise

    async def get_task_status(self, task_id: str) -> str:
        """
        Get current status of a task.

        Returns: "pending", "running", "completed", "failed", "cancelled"
        """
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")

        job_name = _job_name(task_id)

        try:
            job = await self.batch_v1.read_namespaced_job(
                name=job_name, namespace=self.namespace
            )

            return _task_status(job.status).value

        except ApiException as e:
            if e.status == 404:
                return "failed"
            logger.error("Failed to get status for task %s: %s", task_id, e)
            raise

    async def get_task_logs(self, task_id: str, follow: bool = False) -> str:
        """Get logs from a task's pod."""
        return await self._pod_logs(f"streamarr.task_id={task_id}", follow=follow)

    async def get_job_status(self, job_name: str) -> dict:
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")
        job = await self.batch_v1.read_namespaced_job(
            name=job_name, namespace=self.namespace
        )
        return {
            key: getattr(job.status, key, None) or 0
            for key in ("active", "succeeded", "failed")
        }

    async def get_job_logs(self, job_name: str, *, tail_lines: int) -> str:
        # Only allow a single Kubernetes Job label in the selector.
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,62}", job_name):
            raise ValueError("Invalid Kubernetes job name")
        return await self._pod_logs(f"job-name={job_name}", tail_lines=tail_lines)

    async def _pod_logs(
        self, selector: str, *, follow: bool = False, tail_lines: int | None = None
    ) -> str:
        if not self.core_v1:
            raise RuntimeError("Kubernetes client not initialized")
        pods = await self.core_v1.list_namespaced_pod(
            namespace=self.namespace, label_selector=selector
        )
        if not pods.items:
            raise ValueError(f"No pod found for {selector}")
        return await self.core_v1.read_namespaced_pod_log(
            name=pods.items[0].metadata.name,
            namespace=self.namespace,
            follow=follow,
            tail_lines=tail_lines,
        )

    async def stop_task(self, task_id: str, force: bool = False) -> None:
        """Stop a running task by deleting the job."""
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")

        job_name = _job_name(task_id)

        try:
            # Delete job (this will stop all pods)
            delete_options = client.V1DeleteOptions(
                propagation_policy="Background" if not force else "Foreground"
            )

            await self.batch_v1.delete_namespaced_job(
                name=job_name,
                namespace=self.namespace,
                body=delete_options,
            )

            logger.info("Stopped Kubernetes task %s", task_id)

        except ApiException as e:
            if e.status != 404:
                logger.error("Failed to stop task %s: %s", task_id, e)
                raise

    async def delete_task(self, task_id: str) -> None:
        """Delete a task and clean up resources."""
        # Stop task will also delete it
        await self.stop_task(task_id, force=True)

    async def list_tasks(
        self, labels: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """
        List tasks, optionally filtered by labels.

        Returns:
            List of task dictionaries with task_id, status, job_name
        """
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")

        # Build label selector
        label_selector = _TASK_SELECTOR
        if labels:
            for key, value in labels.items():
                label_selector += f",{key}={value}"

        try:
            jobs = await self.batch_v1.list_namespaced_job(
                namespace=self.namespace,
                label_selector=label_selector,
            )

            tasks = []
            for job in jobs.items:
                job_labels = job.metadata.labels or {}
                task_id = job_labels.get("streamarr.task_id")

                if task_id:
                    status_obj = job.status or client.V1JobStatus()
                    status = _task_status(status_obj).value
                    tasks.append(
                        {
                            "task_id": task_id,
                            "job_name": job.metadata.name,
                            "status": status,
                            "labels": job_labels,
                            "active_pods": status_obj.active or 0,
                            "succeeded_pods": status_obj.succeeded or 0,
                            "failed_pods": status_obj.failed or 0,
                        }
                    )

            return tasks

        except ApiException as e:
            logger.error("Failed to list tasks: %s", e)
            raise

    async def get_task_result(self, task_id: str) -> TaskResult:
        """Get the complete result of a Kubernetes task."""
        if not self.batch_v1 or not self.core_v1:
            raise RuntimeError("Kubernetes client not initialized")

        job_name = _job_name(task_id)

        try:
            job = await self.batch_v1.read_namespaced_job(
                name=job_name, namespace=self.namespace
            )
            status = _task_status(job.status)
            try:
                stdout = await self.get_task_logs(task_id)
            except (ApiException, ValueError):
                logger.debug("Logs unavailable for task %s", task_id)
                stdout = None

            return TaskResult(
                task_id=task_id,
                status=status,
                stdout=stdout,
            )
        except ApiException as e:
            logger.error("Failed to get result for task %s: %s", task_id, e)
            raise

    async def cleanup_completed_tasks(self, max_age_hours: int = 24) -> int:
        """Clean up completed Kubernetes jobs older than max_age_hours."""
        if not self.batch_v1:
            raise RuntimeError("Kubernetes client not initialized")

        from datetime import datetime, timedelta

        cutoff = datetime.now(UTC) - timedelta(hours=max_age_hours)
        cleaned = 0

        try:
            jobs = await self.batch_v1.list_namespaced_job(
                namespace=self.namespace,
                label_selector=_TASK_SELECTOR,
            )
            for job in jobs.items:
                completion_time = job.status.completion_time if job.status else None
                if completion_time and completion_time < cutoff:
                    await self.batch_v1.delete_namespaced_job(
                        name=job.metadata.name,
                        namespace=self.namespace,
                        propagation_policy="Background",
                    )
                    cleaned += 1
        except ApiException as e:
            logger.error("Failed to cleanup tasks: %s", e)
            raise

        logger.info("Cleaned up %s completed Kubernetes tasks", cleaned)
        return cleaned
