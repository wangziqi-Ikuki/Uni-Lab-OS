"""Workflow 运行时只读读取端点的离线契约测试。

覆盖 4 个渲染面端点（确认卡片 / 干预记录 / 多 attempt 结果 / 反馈归档）：

- GET /api/v1/workflow-tasks/{task_uuid}/manual-confirmations
- GET /api/v1/workflow-tasks/{task_uuid}/interventions
- GET /api/v1/workflow-node-jobs/{job_uuid}/results
- GET /api/v1/workflow-node-jobs/{job_uuid}/feedback-history

契约要点：
- envelope 沿用 workflow 域 {code, data}；错误经 WorkflowError 映射
  （HTTP 200 + 业务码：非法 uuid=1000，父资源不存在=3002）
- 父资源存在但无记录 → code 0 + data=[]（不是 404）
- 自然时间序返回；可选 limit(>=1)/offset(>=0)，默认全量
- workflow_node_job_result 不泄露 job_access_token_hash
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from unilabos.app.workflow_api import create_workflow_app
from unilabos.workflow.service import WorkflowService
from unilabos.workflow.store import WorkflowStore

NODE_UUID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
MISSING_UUID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"


@pytest.fixture()
def api(tmp_path):
    store = WorkflowStore(tmp_path / "workflow_history.db")
    client = TestClient(create_workflow_app(WorkflowService(store)))

    created = client.post(
        "/api/v1/workflows",
        json={"name": "runtime read workflow", "tags": [], "meta_data": {}},
    )
    workflow_uuid = created.json()["data"]["uuid"]
    client.put(
        f"/api/v1/workflows/{workflow_uuid}/graph",
        json={
            "revision": 1,
            "nodes": [
                {
                    "uuid": NODE_UUID,
                    "name": "approval",
                    "type": "manual_confirm",
                    "pose": {},
                    "param": {},
                    "execution_policy": {},
                    "disabled": False,
                    "minimized": False,
                    "meta_data": {},
                }
            ],
            "edges": [],
        },
    )
    task_uuid = client.post(
        "/api/v1/workflow-tasks",
        json={"workflow_uuid": workflow_uuid, "run_mode": "normal", "meta_data": {}},
    ).json()["data"]["uuid"]
    # task 创建时已物化 attempt=1 的 node job；多 attempt 在当前 schema 中
    # 体现为同 task+node 的多个 job 行，这里再补一个 attempt=2 的 job。
    jobs = client.get(f"/api/v1/workflow-tasks/{task_uuid}/jobs").json()["data"]
    job_uuid = jobs[0]["uuid"]
    job2_uuid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    with store._lock:
        store._conn.execute(
            """
            INSERT INTO workflow_node_job
                (uuid, create_time, update_time, meta_data,
                 workflow_task_uuid, workflow_node_uuid, executor_kind, attempt)
            VALUES (?, '2026-08-13T10:00:30Z', '2026-08-13T10:00:30Z', '{}',
                    ?, ?, 'manual_confirm', 2)
            """,
            (job2_uuid, task_uuid, NODE_UUID),
        )
        store._conn.commit()

    yield client, store, task_uuid, job_uuid, job2_uuid
    store.close()


def _insert(store: WorkflowStore, sql: str, params: tuple) -> None:
    with store._lock:
        store._conn.execute(sql, params)
        store._conn.commit()


def test_manual_confirmations_shape_and_order(api):
    client, store, task_uuid, job_uuid, job2_uuid = api
    # 每个 job 至多一条确认（ux_manual_confirmation_job）；task 维度跨 job 聚合。
    for uuid_, created, status, target_job, extra in (
        (
            "11111111-1111-4111-8111-111111111111",
            "2026-08-13T10:01:00Z",
            "pending",
            job_uuid,
            {},
        ),
        (
            "11111111-1111-4111-8111-222222222222",
            "2026-08-13T10:02:00Z",
            "approved",
            job2_uuid,
            {"confirmed_by": "operator-1", "decided_at": "2026-08-13T10:03:00Z"},
        ),
    ):
        _insert(
            store,
            """
            INSERT INTO workflow_manual_confirmation
                (uuid, create_time, update_time, meta_data,
                 workflow_task_uuid, workflow_node_job_uuid, status,
                 assignee_user_ids, confirmed_by, comment, param,
                 opened_at, deadline_at, decided_at)
            VALUES (?, ?, ?, '{"k":1}', ?, ?, ?, '["user-a"]',
                    ?, 'looks good', '{"target":42}', ?, '2026-08-13T11:00:00Z', ?)
            """,
            (
                uuid_,
                created,
                created,
                task_uuid,
                target_job,
                status,
                extra.get("confirmed_by"),
                created,
                extra.get("decided_at"),
            ),
        )

    response = client.get(f"/api/v1/workflow-tasks/{task_uuid}/manual-confirmations")
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    items = payload["data"]
    assert [item["status"] for item in items] == ["pending", "approved"]

    first = items[0]
    assert first["uuid"] == "11111111-1111-4111-8111-111111111111"
    assert first["workflow_task_uuid"] == task_uuid
    assert first["workflow_node_job_uuid"] == job_uuid
    assert first["assignee_user_ids"] == ["user-a"]
    assert first["param"] == {"target": 42}
    assert first["meta_data"] == {"k": 1}
    assert first["opened_at"] == "2026-08-13T10:01:00Z"
    assert first["deadline_at"] == "2026-08-13T11:00:00Z"
    assert first["comment"] == "looks good"
    # pending 行没有 confirmed_by / decided_at（可选字段缺席而非 null）
    assert "confirmed_by" not in first and "decided_at" not in first

    second = items[1]
    assert second["confirmed_by"] == "operator-1"
    assert second["decided_at"] == "2026-08-13T10:03:00Z"


def test_interventions_shape_and_order(api):
    client, store, task_uuid, job_uuid, job2_uuid = api
    _insert(
        store,
        """
        INSERT INTO workflow_intervention
            (uuid, create_time, update_time, meta_data, workflow_task_uuid,
             workflow_node_job_uuid, edge_agent_uuid, revision, status, options,
             resume_control_status, opened_at)
        VALUES (?, '2026-08-13T10:05:00Z', '2026-08-13T10:05:00Z', '{}', ?, ?,
                'edge-agent-1', 2, 'open', '[{"id":"retry"},{"id":"skip"}]',
                'paused', '2026-08-13T10:05:00Z')
        """,
        ("22222222-2222-4222-8222-222222222222", task_uuid, job_uuid),
    )
    _insert(
        store,
        """
        INSERT INTO workflow_intervention
            (uuid, create_time, update_time, meta_data, workflow_task_uuid,
             workflow_node_job_uuid, edge_agent_uuid, revision, status, options,
             resume_control_status, selected_option_id, selected_option,
             decision_idempotency_key, edge_command_uuid, opened_at, decided_at)
        VALUES (?, '2026-08-13T10:04:00Z', '2026-08-13T10:04:30Z', '{}', ?, ?,
                'edge-agent-1', 1, 'selected', '[{"id":"retry"}]', 'active',
                'retry', '{"id":"retry"}', 'decide-1', 'cmd-1',
                '2026-08-13T10:04:00Z', '2026-08-13T10:04:30Z')
        """,
        ("22222222-2222-4222-8222-111111111111", task_uuid, job_uuid),
    )

    payload = client.get(
        f"/api/v1/workflow-tasks/{task_uuid}/interventions"
    ).json()
    assert payload["code"] == 0
    items = payload["data"]
    # 按 opened_at 升序：selected(10:04) 在 open(10:05) 之前
    assert [item["status"] for item in items] == ["selected", "open"]

    selected = items[0]
    assert selected["revision"] == 1
    assert selected["edge_agent_uuid"] == "edge-agent-1"
    assert selected["options"] == [{"id": "retry"}]
    assert selected["selected_option_id"] == "retry"
    assert selected["selected_option"] == {"id": "retry"}
    assert selected["decision_idempotency_key"] == "decide-1"
    assert selected["edge_command_uuid"] == "cmd-1"
    assert selected["decided_at"] == "2026-08-13T10:04:30Z"
    assert selected["resume_control_status"] == "active"

    opened = items[1]
    assert opened["status"] == "open"
    assert opened["resume_control_status"] == "paused"
    assert "selected_option_id" not in opened and "decided_at" not in opened


def test_job_results_per_attempt_isolation_and_no_token_hash(api):
    client, store, _task_uuid, job_uuid, job2_uuid = api
    # 当前 schema 每 job 至多一条 result（ux_workflow_node_job_result_job）；
    # 多 attempt = 同 task+node 的多个 job 行，各查各的 results。
    for uuid_, target_job, idem, committed, outcome in (
        (
            "33333333-3333-4333-8333-111111111111",
            job_uuid,
            "attempt-1",
            "2026-08-13T10:06:00Z",
            "failed",
        ),
        (
            "33333333-3333-4333-8333-222222222222",
            job2_uuid,
            "attempt-2",
            "2026-08-13T10:07:00Z",
            "succeeded",
        ),
    ):
        _insert(
            store,
            """
            INSERT INTO workflow_node_job_result
                (uuid, create_time, update_time, meta_data,
                 workflow_node_job_uuid, edge_command_uuid,
                 job_access_token_hash, idempotency_key, outcome,
                 return_info, error_info, committed_at)
            VALUES (?, ?, ?, '{}', ?, 'cmd-9', 'sha256:secret', ?, ?,
                    '{"value":7}', '[]', ?)
            """,
            (uuid_, committed, committed, target_job, idem, outcome, committed),
        )

    payload = client.get(f"/api/v1/workflow-node-jobs/{job_uuid}/results").json()
    assert payload["code"] == 0
    items = payload["data"]
    assert [item["outcome"] for item in items] == ["failed"]

    first = items[0]
    assert first["workflow_node_job_uuid"] == job_uuid
    assert first["edge_command_uuid"] == "cmd-9"
    assert first["idempotency_key"] == "attempt-1"
    assert first["return_info"] == {"value": 7}
    assert first["error_info"] == []
    assert first["committed_at"] == "2026-08-13T10:06:00Z"
    assert "consumed_at" not in first
    # 执行凭据摘要绝不能出现在响应里
    assert "job_access_token_hash" not in first

    # attempt=2 的结果只出现在自己 job 的列表里，不互串
    second = client.get(f"/api/v1/workflow-node-jobs/{job2_uuid}/results").json()
    assert [item["outcome"] for item in second["data"]] == ["succeeded"]
    assert second["data"][0]["workflow_node_job_uuid"] == job2_uuid


def test_job_feedback_history_sequence_order(api):
    client, store, _task_uuid, job_uuid, job2_uuid = api
    for uuid_, sequence, observed in (
        ("44444444-4444-4444-8444-222222222222", 2, "2026-08-13T10:09:00Z"),
        ("44444444-4444-4444-8444-111111111111", 1, "2026-08-13T10:08:00Z"),
    ):
        _insert(
            store,
            """
            INSERT INTO workflow_node_job_feedback_history
                (uuid, create_time, update_time, meta_data,
                 workflow_node_job_uuid, sequence, feedback_type, data,
                 observed_at, received_at, idempotency_key)
            VALUES (?, ?, ?, '{}', ?, ?, 'progress', '{"pct":50}', ?, ?, ?)
            """,
            (uuid_, observed, observed, job_uuid, sequence, observed, observed, f"fb-{sequence}"),
        )

    payload = client.get(
        f"/api/v1/workflow-node-jobs/{job_uuid}/feedback-history"
    ).json()
    assert payload["code"] == 0
    items = payload["data"]
    assert [item["sequence"] for item in items] == [1, 2]
    first = items[0]
    assert first["feedback_type"] == "progress"
    assert first["data"] == {"pct": 50}
    assert first["observed_at"] == "2026-08-13T10:08:00Z"
    assert first["received_at"] == "2026-08-13T10:08:00Z"
    assert first["idempotency_key"] == "fb-1"
    assert "published_at" not in first


def test_limit_offset_pagination(api):
    client, store, _task_uuid, job_uuid, job2_uuid = api
    for sequence in (1, 2, 3):
        _insert(
            store,
            """
            INSERT INTO workflow_node_job_feedback_history
                (uuid, create_time, update_time, meta_data,
                 workflow_node_job_uuid, sequence, feedback_type, data,
                 observed_at, received_at, idempotency_key)
            VALUES (?, '2026-08-13T10:10:00Z', '2026-08-13T10:10:00Z', '{}',
                    ?, ?, 'progress', '{}',
                    '2026-08-13T10:10:00Z', '2026-08-13T10:10:00Z', ?)
            """,
            (
                f"55555555-5555-4555-8555-{sequence:012d}",
                job_uuid,
                sequence,
                f"page-{sequence}",
            ),
        )

    url = f"/api/v1/workflow-node-jobs/{job_uuid}/feedback-history"
    page = client.get(url, params={"limit": 1, "offset": 1}).json()["data"]
    assert [item["sequence"] for item in page] == [2]
    tail = client.get(url, params={"offset": 2}).json()["data"]
    assert [item["sequence"] for item in tail] == [3]
    # 非法 limit → 业务码 1000（invalid_input）
    invalid = client.get(url, params={"limit": 0}).json()
    assert invalid["code"] == 1000


def test_empty_lists_and_not_found_semantics(api):
    client, _store, task_uuid, job_uuid, job2_uuid = api

    # 父资源存在但无记录 → code 0 + 空列表
    for url in (
        f"/api/v1/workflow-tasks/{task_uuid}/manual-confirmations",
        f"/api/v1/workflow-tasks/{task_uuid}/interventions",
        f"/api/v1/workflow-node-jobs/{job_uuid}/results",
        f"/api/v1/workflow-node-jobs/{job_uuid}/feedback-history",
    ):
        payload = client.get(url).json()
        assert payload == {"code": 0, "data": []}

    # 父资源不存在 → 业务码 3002（HTTP 仍 200）
    for url in (
        f"/api/v1/workflow-tasks/{MISSING_UUID}/manual-confirmations",
        f"/api/v1/workflow-tasks/{MISSING_UUID}/interventions",
        f"/api/v1/workflow-node-jobs/{MISSING_UUID}/results",
        f"/api/v1/workflow-node-jobs/{MISSING_UUID}/feedback-history",
    ):
        response = client.get(url)
        assert response.status_code == 200
        assert response.json()["code"] == 3002

    # 非法 uuid → 业务码 1000
    payload = client.get(
        "/api/v1/workflow-tasks/not-a-uuid/manual-confirmations"
    ).json()
    assert payload["code"] == 1000
