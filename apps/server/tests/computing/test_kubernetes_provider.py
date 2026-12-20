"""Verify actual Kubernetes job objects without connecting to a cluster."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from kubernetes_asyncio import client
from kubernetes_asyncio.client import ApiException

from streamarr.modules.computing.providers.base import TaskStatus
from streamarr.modules.computing.providers.kubernetes import KubernetesComputingProvider


@pytest.fixture
def provider():
    instance = KubernetesComputingProvider()
    instance.batch_v1 = AsyncMock()
    instance.core_v1 = AsyncMock()
    return instance


@pytest.mark.asyncio
async def test_ffmpeg_job_keeps_program_arguments_mounts_and_scheduling(
    provider, tmp_path
):
    task = await provider.start_task(
        "test-image",
        command=["-i", "/library/movie.mp4"],
        args=["/temp/out.mp4"],
        entrypoint=["/usr/local/bin/ffmpeg"],
        labels={"app": "override", "streamarr.task_id": "wrong", "tool": "ffmpeg"},
        volumes={"library": "/library", str(tmp_path): "/temp"},
        cpu_limit="500m",
        memory_limit="512Mi",
        gpu_limit=1,
        timeout_seconds=30,
        node_selector={"pool": "video"},
        tolerations=[{"key": "video", "operator": "Exists"}],
        env={"LANG": "C"},
    )
    kwargs = provider.batch_v1.create_namespaced_job.await_args.kwargs
    assert kwargs["namespace"] == "default"
    job = kwargs["body"]
    labels = job.metadata.labels
    assert labels == job.spec.template.metadata.labels
    assert labels == {
        "app": "streamarr",
        "component": "computing",
        "streamarr.task_id": task,
        "tool": "ffmpeg",
    }
    assert job.spec.ttl_seconds_after_finished == 3600
    assert job.spec.active_deadline_seconds == 30
    pod = job.spec.template.spec
    assert pod.node_selector == {"pool": "video"}
    assert pod.tolerations[0]["key"] == "video"
    (container,) = pod.containers
    assert container.command == ["/usr/local/bin/ffmpeg"]
    assert container.args == ["-i", "/library/movie.mp4", "/temp/out.mp4"]
    assert container.env[0].value == "C"
    assert (
        container.resources.limits
        == container.resources.requests
        == {"cpu": "500m", "memory": "512Mi", "nvidia.com/gpu": "1"}
    )
    assert pod.volumes[0].persistent_volume_claim.claim_name == "library"
    assert pod.volumes[1].host_path.path == str(tmp_path.resolve())
    assert [v.name for v in pod.volumes] == [m.name for m in container.volume_mounts]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (None, TaskStatus.PENDING),
        (client.V1JobStatus(active=1), TaskStatus.RUNNING),
        (client.V1JobStatus(succeeded=1), TaskStatus.COMPLETED),
        (client.V1JobStatus(failed=1), TaskStatus.FAILED),
    ],
)
async def test_job_status_agrees_across_all_views(provider, status, expected):
    task = await provider.start_task("test-image", command=["probe"], args=["--json"])
    batch = provider.batch_v1
    job = batch.create_namespaced_job.await_args.kwargs["body"]
    container = job.spec.template.spec.containers[0]
    assert container.command == ["probe"]
    assert container.args == ["--json"]
    assert container.volume_mounts is None
    assert container.resources.limits is None
    job.status = status
    batch.read_namespaced_job.return_value = job
    batch.list_namespaced_job.return_value = SimpleNamespace(items=[job])
    provider.core_v1.list_namespaced_pod.return_value = SimpleNamespace(items=[])
    assert await provider.get_task_status(task) == expected.value
    assert (await provider.list_tasks())[0]["status"] == expected.value
    result = await provider.get_task_result(task)
    assert result.status is expected
    assert result.stdout is None


@pytest.mark.asyncio
async def test_missing_job_and_logs(provider):
    provider.batch_v1.read_namespaced_job.side_effect = ApiException(status=404)
    assert await provider.get_task_status("gone") == "failed"
    provider.core_v1.list_namespaced_pod.return_value = SimpleNamespace(items=[])
    with pytest.raises(ValueError, match="No pod"):
        await provider.get_task_logs("gone")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("program", "arguments"),
    [
        ("ffprobe", ["-v", "error", "-show_chapters", "/library/file.mp4"]),
        ("/bin/sh", ["-c", "ffmpeg -version"]),
    ],
)
async def test_probe_and_trickplay_entrypoints(provider, program, arguments):
    await provider.start_task("media", command=arguments, entrypoint=[program])
    job = provider.batch_v1.create_namespaced_job.await_args.kwargs["body"]
    container = job.spec.template.spec.containers[0]
    assert container.command == [program]
    assert container.args == arguments


@pytest.mark.asyncio
async def test_result_uses_task_label_for_pod_logs(provider):
    provider.batch_v1.read_namespaced_job.return_value = SimpleNamespace(
        status=client.V1JobStatus(succeeded=1)
    )
    pod = SimpleNamespace(metadata=SimpleNamespace(name="probe"))
    provider.core_v1.list_namespaced_pod.return_value = SimpleNamespace(items=[pod])
    provider.core_v1.read_namespaced_pod_log.return_value = "result"
    result = await provider.get_task_result("task-id")
    assert result.stdout == "result"
    provider.core_v1.list_namespaced_pod.assert_awaited_once_with(
        namespace="default", label_selector="streamarr.task_id=task-id"
    )


@pytest.mark.asyncio
async def test_job_diagnostics_use_exact_job_name(provider):
    provider.core_v1.list_namespaced_pod.return_value = SimpleNamespace(
        items=[SimpleNamespace(metadata=SimpleNamespace(name="ffmpeg-pod"))]
    )
    provider.core_v1.read_namespaced_pod_log.return_value = "logs"
    assert await provider.get_job_logs("ffmpeg-job", tail_lines=25) == "logs"
    provider.core_v1.list_namespaced_pod.assert_awaited_once_with(
        namespace=provider.namespace, label_selector="job-name=ffmpeg-job"
    )
    assert (
        provider.core_v1.read_namespaced_pod_log.await_args.kwargs["tail_lines"] == 25
    )
    with pytest.raises(ValueError):
        await provider.get_job_logs("other,app=x", tail_lines=25)
    provider.batch_v1.read_namespaced_job.return_value = SimpleNamespace(
        status=SimpleNamespace(active=1)
    )
    assert await provider.get_job_status("ffmpeg-job") == {
        "active": 1,
        "succeeded": 0,
        "failed": 0,
    }
