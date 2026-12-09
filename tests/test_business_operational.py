from datetime import timedelta
from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from business_attributes.operational import assess_business_operational
from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue
from business_attributes.service import reconcile_business_attributes
from business_attributes.source_payloads import source_payload_attribute_key
from business_index.eligibility import searchable_business_conditions
from canonical.repository import CanonicalRepository
from db.models import BusinessAttributeModel, BusinessModel
from db.session import create_database
from shared.utils import new_id, utcnow


def _assessment(status: str, **fields):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        now = utcnow()
        business = BusinessModel(
            id=new_id("business"),
            display_name="Mobile Painter",
            normalized_name="mobile painter",
            market_key="toronto",
            status="active",
            first_seen_at=now,
            last_seen_at=now,
        )
        payload = {"businessStatus": status, **fields}
        observation = BusinessAttributeModel(
            id=new_id("observation"),
            business_id=business.id,
            attribute_key=source_payload_attribute_key("google_places"),
            value_type="json",
            value_json=payload,
            confidence=100,
            source="google_places",
            source_external_id="places/mobile-painter",
            source_query_signature=None,
            evidence_hash="b" * 64,
            source_url="https://maps.example/mobile-painter",
            evidence=payload,
            observed_at=now,
        )
        session.add_all([business, observation])
        session.commit()
        return assess_business_operational(
            session,
            business=business,
        )


def test_operational_provider_status_is_positive_evidence() -> None:
    assessment = _assessment("OPERATIONAL")

    assert assessment.value is True
    assert assessment.confidence == 100


def test_permanent_closure_is_negative_evidence() -> None:
    assessment = _assessment("CLOSED_PERMANENTLY")

    assert assessment.value is False
    assert assessment.confidence == 100


def test_temporary_closure_is_negative_evidence_while_current() -> None:
    assessment = _assessment("CLOSED_TEMPORARILY")

    assert assessment.value is False
    assert assessment.expires_at == assessment.observed_at + timedelta(days=90)


def test_google_closure_for_another_business_is_ignored() -> None:
    assert _assessment(
        "CLOSED_PERMANENTLY",
        verification_target_business_id="different-business",
    ) is None


def test_cached_google_closure_wins_over_newer_provider_status() -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with Session(engine) as session:
        canonical = CanonicalRepository(session)
        link = canonical.upsert_from_discovery_result(
            company_name="Mobile Painter",
            source="google_places",
            raw={"id": "place-painter", "businessStatus": "CLOSED_PERMANENTLY"},
        )
        business = session.get(BusinessModel, link.business_id)
        google = session.get(BusinessAttributeModel, link.source_evidence_id)
        google.observed_at = utcnow() - timedelta(days=1)
        for source in ("openstreetmap", "apify"):
            canonical.record_business_evidence(
                business=business,
                source=source,
                raw={"businessStatus": "OPERATIONAL"},
            )

        fact = BusinessAttributeRepository(session).map_for_businesses([business.id])[
            business.id
        ]["business_operational"]
        assert fact.value_boolean is False
        assert fact.source_provider == "google_places"
        assert session.scalars(
            select(BusinessModel).where(*searchable_business_conditions())
        ).all() == []

        canonical.record_business_evidence(
            business=business,
            source="google_places",
            raw={"id": "place-painter", "businessStatus": "OPERATIONAL"},
        )
        assert fact.value_boolean is True
        assert session.scalars(
            select(BusinessModel).where(*searchable_business_conditions())
        ).one() == business


def test_stale_google_and_legacy_osm_status_leave_operation_unverified() -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with Session(engine) as session:
        canonical = CanonicalRepository(session)
        link = canonical.upsert_from_discovery_result(
            company_name="Mobile Painter",
            source="openstreetmap",
            raw={"external_id": "osm:node:42", "businessStatus": "OPERATIONAL"},
        )
        session.add(
            BusinessAttributeModel(
                id=new_id("observation"),
                business_id=link.business_id,
                attribute_key=source_payload_attribute_key("google_places"),
                value_type="text",
                source_provider="google_places",
                source_external_id="place-painter",
                evidence={"businessStatus": "CLOSED_PERMANENTLY"},
                observed_at=utcnow() - timedelta(days=91),
            )
        )

        assert "business_operational" not in reconcile_business_attributes(session, link.business_id)
        assert "business_operational" not in BusinessAttributeRepository(
            session
        ).map_for_businesses([link.business_id]).get(link.business_id, {})


def test_migration_restores_cached_closure_and_invalidates_assumed_osm_status(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with engine.begin() as bind, Session(bind) as session:
        canonical = CanonicalRepository(session)
        repository = BusinessAttributeRepository(session)
        ids = []
        for name in ("Mobile Painter", "Another Painter"):
            link = canonical.upsert_from_discovery_result(
                company_name=name,
                source="openstreetmap",
                raw={"businessStatus": "OPERATIONAL"},
            )
            repository.upsert(link.business_id, BusinessAttributeValue(
                key="business_operational",
                value=True,
                observed_at=utcnow(),
                source_evidence_id=link.source_evidence_id,
            ))
            ids.append(link.business_id)
        google = BusinessAttributeModel(
            id=new_id("observation"),
            business_id=ids[0],
            attribute_key=source_payload_attribute_key("google_places_seed"),
            value_type="text",
            source_provider="google_places_seed",
            source_external_id="place-painter",
            evidence_hash="a" * 64,
            evidence={"raw": {"businessStatus": "CLOSED_PERMANENTLY"}},
            observed_at=utcnow() - timedelta(days=1),
        )
        session.add(google)
        session.flush()

        migration = import_module("db.migrations.versions.20261209_0106_google_operating_status")
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(bind)))
        migration.upgrade()
        session.expire_all()

        facts = repository.map_for_businesses(ids)
        assert facts[ids[0]]["business_operational"].value_boolean is False
        assert facts[ids[0]]["business_operational"].evidence_hash == "a" * 64
        assert "business_operational" not in facts.get(ids[1], {})
        assert session.scalars(
            select(BusinessModel.id).where(*searchable_business_conditions())
        ).all() == [ids[1]]


def test_migration_writes_cached_statuses_in_batches(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    migration = import_module("db.migrations.versions.20261209_0106_google_operating_status")
    rows = migration.BATCH_SIZE * 2 + 1
    now = utcnow()
    with engine.begin() as bind:
        bind.execute(BusinessModel.__table__.insert(), [
            {
                "id": f"business-{i}",
                "display_name": f"Painter {i}",
                "normalized_name": f"painter {i}",
                "status": "active",
                "first_seen_at": now,
                "last_seen_at": now,
            }
            for i in range(rows)
        ])
        bind.execute(BusinessAttributeModel.__table__.insert(), [
            {
                "id": f"source-{i}",
                "business_id": f"business-{i}",
                "attribute_key": source_payload_attribute_key("google_places"),
                "value_type": "text",
                "source_provider": "google_places",
                "source_external_id": f"place-{i}",
                "evidence": {"businessStatus": "CLOSED_PERMANENTLY"},
                "observed_at": now,
            }
            for i in range(rows)
        ])
        writes = []

        def count_backfill_writes(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("INSERT INTO business_attributes"):
                writes.append(statement)

        event.listen(bind, "before_cursor_execute", count_backfill_writes)
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(bind)))
        migration.upgrade()

        assert len(writes) == 3
        assert bind.scalar(select(func.count()).where(
            BusinessAttributeModel.attribute_key == "business_operational",
            BusinessAttributeModel.value_boolean.is_(False),
        )) == rows
