from types import SimpleNamespace

import pytest

import job_queue.worker as worker


def _services(*, territory_scheduler_enabled: bool):
    return SimpleNamespace(
        settings=SimpleNamespace(
            business_index_scheduler_enabled=False,
            signal_collection_scheduler_enabled=False,
            lead_evaluation_daily_limit=0,
            territory_scheduler_enabled=territory_scheduler_enabled,
            no_response_days=14,
            demo_vetting_audience_id=None,
        )
    )


def _reset_scheduler_state(monkeypatch) -> None:
    monkeypatch.setattr(worker, "_last_business_index_scheduler_tick", 0.0)
    monkeypatch.setattr(worker, "_last_evidence_expiry_tick", 0.0)
    monkeypatch.setattr(worker, "_last_signal_collection_tick", 0.0)
    monkeypatch.setattr(worker, "_last_lead_evaluation_tick", 0.0)
    monkeypatch.setattr(worker, "_last_territory_scheduler_tick", 0.0)
    monkeypatch.setattr(worker, "_last_outcome_maintenance_date", None)
    monkeypatch.setattr(worker, "monotonic", lambda: 100.0)
    monkeypatch.setattr(worker, "enqueue_due_business_index_refreshes", lambda session: 0)
    monkeypatch.setattr(worker, "enqueue_searches_with_new_evaluations", lambda session: 0)
    monkeypatch.setattr(worker, "enqueue_searches_with_new_attributes", lambda session: 0)
    monkeypatch.setattr(worker, "get_ai_control", lambda services: object())


def test_outcome_maintenance_runs_when_territory_scheduler_is_disabled(
    monkeypatch,
) -> None:
    _reset_scheduler_state(monkeypatch)
    maintenance_calls = []
    territory_calls = []
    monkeypatch.setattr(
        worker,
        "run_outcome_maintenance",
        lambda session, *, no_response_days: maintenance_calls.append(
            (session, no_response_days)
        ),
    )
    monkeypatch.setattr(
        worker,
        "enqueue_due_territories",
        lambda session: territory_calls.append(session),
    )
    session = object()

    worker._scheduler_tick(
        session,
        _services(territory_scheduler_enabled=False),
    )
    worker._scheduler_tick(
        session,
        _services(territory_scheduler_enabled=False),
    )

    assert maintenance_calls == [(session, 14)]
    assert territory_calls == []


def test_territory_scheduler_still_runs_when_enabled(monkeypatch) -> None:
    _reset_scheduler_state(monkeypatch)
    territory_calls = []
    monkeypatch.setattr(worker, "run_outcome_maintenance", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        worker,
        "enqueue_due_territories",
        lambda session: territory_calls.append(session),
    )
    session = object()

    worker._scheduler_tick(
        session,
        _services(territory_scheduler_enabled=True),
    )

    assert territory_calls == [session]


@pytest.mark.parametrize("auto_create_tables", [False, True])
def test_worker_leaves_managed_schema_to_migrations(monkeypatch, auto_create_tables):
    def session():
        yield object()

    engine = object()
    settings = SimpleNamespace(log_level="INFO", auto_create_tables=auto_create_tables)
    services = SimpleNamespace(db=SimpleNamespace(engine=engine, session=session))
    schema_calls = []
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    monkeypatch.setattr(worker, "create_app_services", lambda settings: services)
    monkeypatch.setattr(worker, "create_database", schema_calls.append)
    monkeypatch.setattr(worker, "_scheduler_tick", lambda session, services: None)
    monkeypatch.setattr(worker, "QueueRepository", lambda session: SimpleNamespace(
        claim_next=lambda: None, recover_stale_running=lambda: [],
    ))

    worker._recover_interrupted_jobs()
    assert worker.run_once() is False

    assert schema_calls == ([engine, engine] if auto_create_tables else [])
