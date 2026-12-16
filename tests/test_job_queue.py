from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from db.session import create_database
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from job_queue.service import QueueService
from shared.utils import utcnow


def _session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_quota_deferral_waits_until_reset_without_spending_a_retry(monkeypatch) -> None:
    now = utcnow()
    monkeypatch.setattr("job_queue.repository.utcnow", lambda: now)
    with _session_factory()() as session:
        queue = QueueRepository(session)
        job = queue.enqueue(JobType.SOURCE_FETCH, {}, max_attempts=1)
        assert queue.claim_next().id == job.id
        reset_at = now + timedelta(days=10)

        queue.defer(job.id, run_after=reset_at, reason="Monthly limit reached")

        assert queue.claim_next() is None
        assert job.status == JobStatus.QUEUED.value
        assert job.attempts == 0
        now = reset_at
        assert queue.claim_next().id == job.id
        assert job.attempts == 1


def test_recover_stale_running_requeues_interrupted_job() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        job = queue.enqueue(JobType.BUSINESS_INDEX_REFRESH, {"segment_id": "segment_1"})
        claimed = queue.claim_next()
        assert claimed is not None
        claimed.locked_at = utcnow() - timedelta(hours=2)
        session.commit()

        recovered = queue.recover_stale_running(stale_after_seconds=3600)

        assert [item.id for item in recovered] == [job.id]
        assert recovered[0].status == JobStatus.QUEUED.value
        assert recovered[0].last_error == "Worker stopped before the job completed."


def test_recover_stale_running_fails_exhausted_job() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        job = queue.enqueue(
            JobType.BUSINESS_INDEX_REFRESH,
            {"segment_id": "segment_1"},
            max_attempts=1,
        )
        claimed = queue.claim_next()
        assert claimed is not None
        claimed.locked_at = utcnow() - timedelta(hours=2)
        session.commit()

        recovered = queue.recover_stale_running(stale_after_seconds=3600)

        assert [item.id for item in recovered] == [job.id]
        assert recovered[0].status == JobStatus.DEAD_LETTER.value
        assert recovered[0].dead_lettered_at is not None


def test_recover_stale_running_leaves_recent_job_alone() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        queue.enqueue(JobType.BUSINESS_INDEX_REFRESH, {"segment_id": "segment_1"})
        claimed = queue.claim_next()
        assert claimed is not None

        recovered = queue.recover_stale_running(stale_after_seconds=3600)

        assert recovered == []
        assert claimed.status == JobStatus.RUNNING.value


def test_enqueue_once_uses_a_database_idempotency_key() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)

        first = queue.enqueue_once(
            JobType.BUSINESS_INDEX_REFRESH,
            {"segment_id": "segment_1"},
            dedupe_key="segment_1",
        )
        second = queue.enqueue_once(
            JobType.BUSINESS_INDEX_REFRESH,
            {"segment_id": "segment_1"},
            dedupe_key="segment_1",
        )

        assert second.id == first.id
        assert first.idempotency_key == "business_index.refresh:segment_1"


def test_completed_idempotent_job_can_be_enqueued_again() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        first = queue.enqueue_once(
            JobType.BUSINESS_INDEX_REFRESH,
            {"segment_id": "segment_1"},
            dedupe_key="segment_1",
        )
        queue.claim_next()
        queue.complete(first.id)

        second = queue.enqueue_once(
            JobType.BUSINESS_INDEX_REFRESH,
            {"segment_id": "segment_1"},
            dedupe_key="segment_1",
        )

        assert second.id != first.id


def test_interactive_jobs_are_claimed_before_background_discovery() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        queue.enqueue(
            JobType.SIGNAL_COLLECTION,
            {"signal_definition_id": "signal_1"},
        )
        source = queue.enqueue(JobType.SOURCE_FETCH, {"segment_id": "segment_1"})
        audience = queue.enqueue(
            JobType.AUDIENCE_RUN,
            {"audience_run_id": "audience_run_1"},
        )
        search_plan = queue.enqueue(JobType.PRODUCT_SEARCH_PLAN, {"product_id": "product_1"})
        search_run = queue.enqueue(JobType.PRODUCT_SEARCH_RUN, {"campaign_id": "campaign_1"})

        assert queue.claim_next().id == audience.id
        assert queue.claim_next().id == search_plan.id
        assert queue.claim_next().id == search_run.id
        assert queue.claim_next().id == source.id


def test_pipeline_jobs_are_claimed_before_bulk_signal_collection() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        queue = QueueRepository(session)
        queue.enqueue(
            JobType.SIGNAL_COLLECTION,
            {"signal_definition_id": "signal_1"},
        )
        source_fetch = queue.enqueue(
            JobType.SOURCE_FETCH,
            {"segment_id": "segment_1", "source_index": 0},
        )

        claimed = queue.claim_next()

        assert claimed is not None
        assert claimed.id == source_fetch.id


def test_signal_collection_idempotency_key_is_bounded_for_large_batches() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        business_ids = [f"business_{index:03d}_{'x' * 52}" for index in range(100)]

        first = QueueService(session).enqueue_signal_collection(
            signal_definition_id="signal_mobile_performance_score",
            signal_version=1,
            business_ids=business_ids,
            requested_by="admin",
            reason="Backfill active website signals",
            batch_number=1,
        )
        second = QueueService(session).enqueue_signal_collection(
            signal_definition_id="signal_mobile_performance_score",
            signal_version=1,
            business_ids=list(reversed(business_ids)),
            requested_by="admin",
            reason="Backfill active website signals",
            batch_number=1,
        )

        assert second.id == first.id
        assert len(first.idempotency_key or "") <= 500
        assert first.payload["business_ids"] == business_ids
