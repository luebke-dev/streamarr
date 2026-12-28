"""Tests for the Tasks API endpoints (/api/tasks/*)."""

import inspect

import pytest
from httpx import AsyncClient

from streamarr.infrastructure.messaging.broker import broker, worker_task
from streamarr.infrastructure.messaging.task_events import WorkerTaskEventMiddleware
from streamarr.modules.admin.models.activity_log import ActivityLog
from streamarr.modules.admin.routes.tasks import AVAILABLE_TASKS
from streamarr.modules.users.models.user import User


class TestListTasks:
    async def test_list_tasks_success(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/tasks", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 10
        task_ids = {t["id"] for t in data}
        assert "refresh_downloads" in task_ids
        assert "reindex_all" in task_ids
        assert "cleanup_storage" in task_ids
        assert "cleanup_expired_invites" in task_ids
        assert "scan_media_libraries" in task_ids

    async def test_list_tasks_unauthorized(self, client: AsyncClient):
        resp = await client.get("/api/tasks")
        assert resp.status_code == 401

    async def test_list_tasks_forbidden_regular_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/tasks", headers=user_headers)
        assert resp.status_code == 403


@pytest.mark.usefixtures("token_sessions")
class TestTaskHistory:
    @pytest.fixture(autouse=True)
    def log_events(self, task_outbox):
        broker.middlewares.append(WorkerTaskEventMiddleware())

    async def test_history_requires_auth(self, client: AsyncClient):
        resp = await client.get("/api/tasks/history")
        assert resp.status_code == 401

    async def test_history_forbidden_regular_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/tasks/history", headers=user_headers)
        assert resp.status_code == 403

    async def test_history_records_queued_task(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        run_resp = await client.post(
            "/api/tasks/refresh_downloads/run", headers=admin_headers
        )
        assert run_resp.status_code == 200

        history_resp = await client.get("/api/tasks/history", headers=admin_headers)
        assert history_resp.status_code == 200
        data = history_resp.json()
        assert data["total"] >= 1
        assert data["items"][0]["event_type"] == "task.queued"
        assert data["items"][0]["entity_type"] == "task"
        assert "refresh_downloads" in data["items"][0]["message"]
        assert run_resp.json()["run_id"] in data["items"][0]["extra_data"]

    async def test_history_filters_by_status(
        self, client: AsyncClient, admin_headers, task_outbox
    ):
        task_outbox.side_effect = RuntimeError("redis down")
        run_resp = await client.post(
            "/api/tasks/refresh_downloads/run", headers=admin_headers
        )
        assert run_resp.status_code == 500

        failed_resp = await client.get(
            "/api/tasks/history?status=failed", headers=admin_headers
        )
        assert failed_resp.status_code == 200
        data = failed_resp.json()
        assert data["total"] >= 1
        assert data["items"][0]["event_type"] == "task.failed"
        assert "error" in data["items"][0]["extra_data"]
        assert "Failed to start task" in run_resp.json()["detail"]

    async def test_history_invalid_status(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get(
            "/api/tasks/history?status=unknown", headers=admin_headers
        )
        assert resp.status_code == 400

    async def test_get_task_run_history(
        self, client: AsyncClient, db_session, test_superuser: User, admin_headers
    ):
        run_id = "run-123"
        db_session.add_all(
            [
                ActivityLog(
                    event_type="task.queued",
                    message="Queued task",
                    entity_type="task",
                    extra_data=(
                        '{"category":"metadata","run_id":"run-123",'
                        '"status":"queued","task_id":"import_trending_movies"}'
                    ),
                ),
                ActivityLog(
                    event_type="task.completed",
                    message="Completed task",
                    entity_type="task",
                    extra_data=(
                        '{"category":"metadata","run_id":"run-123",'
                        '"status":"completed","task_id":"import_trending_movies"}'
                    ),
                ),
                ActivityLog(
                    event_type="task.failed",
                    message="Other task failed",
                    entity_type="task",
                    extra_data=(
                        '{"category":"metadata","run_id":"other",'
                        '"status":"failed","task_id":"import_trending_movies"}'
                    ),
                ),
            ]
        )
        await db_session.commit()

        resp = await client.get(f"/api/tasks/history/{run_id}", headers=admin_headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["run_id"] == run_id
        assert data["task_id"] == "import_trending_movies"
        assert data["category"] == "metadata"
        assert data["status"] == "completed"
        assert data["queued_at"] is not None
        assert data["completed_at"] is not None
        assert data["failed_at"] is None
        assert data["latest_message"] == "Completed task"
        assert [event["event_type"] for event in data["events"]] == [
            "task.completed",
            "task.queued",
        ]

    async def test_get_task_run_history_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/tasks/history/missing", headers=admin_headers)

        assert resp.status_code == 404


class TestRunTask:
    @pytest.mark.parametrize("info", AVAILABLE_TASKS, ids=lambda info: info.id)
    async def test_admin_task(
        self, client, admin_headers, test_superuser, task_outbox, info
    ):
        task = worker_task(info.id)
        inspect.signature(task.original_func).bind()
        response = await client.post(f"/api/tasks/{info.id}/run", headers=admin_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["task_id"] == info.id
        assert "queued successfully" in data["message"]
        task_outbox.assert_awaited_once()
        message = broker.formatter.loads(task_outbox.await_args.args[0].message)
        assert message.task_name == task.task_name
        assert message.task_id == data["run_id"]
        assert message.labels["streamarr_task_id"] == info.id
        assert message.labels["streamarr_category"] == info.category
        assert message.labels["streamarr_run_id"] == data["run_id"]
        assert message.labels["streamarr_actor_guid"] == str(test_superuser.guid)

    @pytest.mark.parametrize(
        "task_id", ["nonexistent_task", "auto_download_media_item"]
    )
    async def test_only_allowlisted_tasks(
        self, client, admin_headers, task_outbox, task_id
    ):
        resp = await client.post(f"/api/tasks/{task_id}/run", headers=admin_headers)
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"]
        task_outbox.assert_not_awaited()

    async def test_run_task_unauthorized(self, client: AsyncClient):
        resp = await client.post("/api/tasks/refresh_downloads/run")
        assert resp.status_code == 401

    async def test_run_task_forbidden_regular_user(
        self, client: AsyncClient, test_user: User, user_headers, task_outbox
    ):
        for task_id in ("refresh_downloads", "cleanup_expired_invites"):
            resp = await client.post(f"/api/tasks/{task_id}/run", headers=user_headers)
            assert resp.status_code == 403
        task_outbox.assert_not_awaited()
