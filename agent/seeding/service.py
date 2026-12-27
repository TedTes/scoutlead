from __future__ import annotations

from collections.abc import Iterable
from sqlalchemy.orm import Session

from agents.embeddings import EmbeddingClient
from canonical.semantics import semantic_key
from seeding.repository import BusinessSeedRepository
from seeding.schemas import BusinessSeedImportSummary, BusinessSeedInput
from source_providers.places_retirement import GOOGLE_PAUSED_MESSAGE, GOOGLE_PLACES_SOURCES


class BusinessSeedService:
    def __init__(self, session: Session, *, embedding: EmbeddingClient | None = None) -> None:
        self.session = session
        self.repository = BusinessSeedRepository(session, embedding=embedding)

    def import_seeds(
        self,
        seeds: Iterable[BusinessSeedInput],
        *,
        batch_id: str,
        dry_run: bool = False,
        limit: int | None = None,
    ) -> BusinessSeedImportSummary:
        summary = BusinessSeedImportSummary(batch_id=batch_id, dry_run=dry_run)
        seed_rows = list(seeds)
        if limit is not None:
            seed_rows = seed_rows[:limit]
        if (self.session.info.get("google_places_paused") and not dry_run
                and any(seed.source in GOOGLE_PLACES_SOURCES for seed in seed_rows)):
            raise ValueError(GOOGLE_PAUSED_MESSAGE)
        _validate_batch_scope(seed_rows, batch_id=batch_id)
        known_business_ids = self.repository.business_ids()
        known_contact_ids = self.repository.contact_ids()
        before_evidence_count = self.repository.evidence_record_count()

        for seed in seed_rows:
            summary.rows_read += 1
            summary.rows_valid += 1
            if dry_run:
                continue

            link = self.repository.upsert(seed, batch_id=batch_id)
            if link.business_id:
                if link.business_id in known_business_ids:
                    summary.businesses_updated += 1
                else:
                    summary.businesses_created += 1
                    known_business_ids.add(link.business_id)
            if link.contact_id and link.contact_id not in known_contact_ids:
                summary.contacts_created += 1
                known_contact_ids.add(link.contact_id)

        if dry_run:
            self.session.rollback()
            return summary

        summary.evidence_records_created = max(
            0,
            self.repository.evidence_record_count() - before_evidence_count,
        )
        self.repository.complete_seed_batch(
            batch_id=batch_id,
            found_count=summary.rows_valid,
            inserted_count=summary.businesses_created,
            updated_count=summary.businesses_updated,
            evidence_record_count=summary.evidence_records_created,
        )
        self.session.commit()
        return summary


def _validate_batch_scope(seeds: list[BusinessSeedInput], *, batch_id: str) -> None:
    niches = {semantic_key(seed.seed_niche) for seed in seeds}
    markets = {semantic_key(seed.seed_market or seed.geography) or "unknown" for seed in seeds}
    if len(niches) > 1:
        raise ValueError(f"seed batch {batch_id} cannot contain more than one niche")
    if len(markets) > 1:
        raise ValueError(f"seed batch {batch_id} cannot contain more than one market")
