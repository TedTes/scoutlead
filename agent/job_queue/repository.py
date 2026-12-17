from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, case, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import QueueJobModel
from job_queue.schemas import JobStatus, JobType
from shared.errors import ConflictError, NotFoundError
from shared.utils import new_id, utcnow


class QueueRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def enqueue(
        self,
        job_type: JobType,
        payload: dict,
        *,
        delay_seconds: int = 0,
        max_attempts: int = 3,
        idempotency_key: str | None = None,
        parent_run_id: str | None = None,
        commit: bool = True,
        flush: bool = True,
    ) -> QueueJobModel:
        model = QueueJobModel(
            id=new_id("job"),
            type=job_type.value,
            payload=payload,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=max_attempts,
            run_after=utcnow() + timedelta(seconds=delay_seconds),
            idempotency_key=idempotency_key,
            parent_run_id=parent_run_id,
        )
        self.session.add(model)
        if commit:
            self.session.commit()
            self.session.refresh(model)
        elif flush:
            self.session.flush()
        return model

    def enqueue_once(
        self,
        job_type: JobType,
        payload: dict,
        *,
        dedupe_key: str,
        max_attempts: int = 3,
        parent_run_id: str | None = None,
        delay_seconds: int = 0,
        commit: bool = True,
    ) -> QueueJobModel:
        idempotency_key = f"{job_type.value}:{dedupe_key}"
        active = self.session.scalar(
            select(QueueJobModel)
            .where(
                QueueJobModel.idempotency_key == idempotency_key,
                QueueJobModel.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
            )
            .limit(1)
        )
        if active is not None:
            return active
        try:
            with self.session.begin_nested():
                model = self.enqueue(
                    job_type,
                    {**payload, "dedupe_key": dedupe_key},
                    max_attempts=max_attempts,
                    idempotency_key=idempotency_key,
                    parent_run_id=parent_run_id,
                    delay_seconds=delay_seconds,
                    commit=False,
                )
        except IntegrityError:
            model = self.session.scalar(
                select(QueueJobModel)
                .where(
                    QueueJobModel.idempotency_key == idempotency_key,
                    QueueJobModel.status.in_(
                        [JobStatus.QUEUED.value, JobStatus.RUNNING.value]
                    ),
                )
                .limit(1)
            )
            if model is None:
                raise
        if commit:
            self.session.commit()
            self.session.refresh(model)
        return model

    def claim_next(self) -> QueueJobModel | None:
        priority = case(
            (
                QueueJobModel.type.in_([
                    JobType.MESSAGE_SEND.value,
                    JobType.AUDIENCE_RUN.value,
                    JobType.DEMO_GENERATE.value,
                    JobType.PRODUCT_SEARCH_PLAN.value,
                    JobType.PRODUCT_SEARCH_RUN.value,
                    JobType.PRODUCT_SEARCH_SUGGEST.value,
                    JobType.PRODUCT_SEARCH_REFINE.value,
                ]),
                0,
            ),
            (
                QueueJobModel.type.in_([
                    JobType.SIGNAL_COLLECTION.value,
                    JobType.WEBSITE_CAPTURE.value,
                    JobType.DEMO_VET.value,
                ]),
                20,
            ),
            else_=10,
        )
        statement = (
            select(QueueJobModel)
            .where(QueueJobModel.status == JobStatus.QUEUED.value)
            .where(QueueJobModel.run_after <= utcnow())
            .order_by(priority, QueueJobModel.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        job = self.session.scalar(statement)
        if job is None:
            return None
        job.status = JobStatus.RUNNING.value
        job.attempts += 1
        job.locked_at = utcnow()
        self.session.commit()
        self.session.refresh(job)
        return job

    def recover_stale_running(
        self, *, stale_after_seconds: int = 3600, job_types: tuple[JobType, ...] = (),
    ) -> list[QueueJobModel]:
        cutoff = utcnow() - timedelta(seconds=stale_after_seconds)
        query = select(QueueJobModel).where(
            QueueJobModel.status == JobStatus.RUNNING.value,
            or_(
                QueueJobModel.locked_at <= cutoff,
                and_(
                    QueueJobModel.locked_at.is_(None),
                    QueueJobModel.updated_at <= cutoff,
                )
            ),
        )
        if job_types:
            query = query.where(QueueJobModel.type.in_(job_types))
        jobs = list(self.session.scalars(query.with_for_update(skip_locked=True)))
        for job in jobs:
            job.last_error = "Worker stopped before the job completed."
            if job.attempts < job.max_attempts:
                job.status = JobStatus.QUEUED.value
                job.run_after = utcnow()
                job.locked_at = None
            else:
                job.status = JobStatus.DEAD_LETTER.value
                job.dead_lettered_at = utcnow()
        if jobs:
            self.session.commit()
            for job in jobs:
                self.session.refresh(job)
        return jobs

    def complete(self, job_id: str) -> QueueJobModel:
        job = self._get(job_id)
        job.status = JobStatus.COMPLETED.value
        job.completed_at = utcnow()
        self.session.commit()
        self.session.refresh(job)
        return job

    def defer(self, job_id: str, *, run_after: datetime, reason: str) -> None:
        job = self._get(job_id)
        if job.status != JobStatus.RUNNING.value:
            raise ConflictError("only running jobs can be deferred", {"job_id": job_id})
        job.status = JobStatus.QUEUED.value
        job.attempts = max(0, job.attempts - 1)
        job.run_after = run_after
        job.locked_at = None
        job.last_error = reason
        self.session.commit()

    def fail(
        self,
        job_id: str,
        error: str,
        *,
        retry_delay_seconds: int | None = None,
        retry: bool = True,
        public_error: str | None = None,
    ) -> QueueJobModel:
        job = self._get(job_id)
        if job.status != JobStatus.RUNNING.value:
            raise ConflictError("only running jobs can fail", {"job_id": job_id, "status": job.status})
        job.last_error = error
        if public_error:
            job.payload = {**job.payload, "public_error": public_error}
        if retry and job.attempts < job.max_attempts:
            job.status = JobStatus.QUEUED.value
            delay = retry_delay_seconds if retry_delay_seconds is not None else 30 * job.attempts
            job.run_after = utcnow() + timedelta(seconds=delay)
            job.locked_at = None
        else:
            job.status = JobStatus.DEAD_LETTER.value
            job.dead_lettered_at = utcnow()
        self.session.commit()
        self.session.refresh(job)
        return job

    def _get(self, job_id: str) -> QueueJobModel:
        job = self.session.get(QueueJobModel, job_id)
        if job is None:
            raise NotFoundError("job not found", {"job_id": job_id})
        return job
