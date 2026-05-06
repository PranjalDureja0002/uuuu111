"""Hybrid search — keyword (multi-field) + faceted + (optional) semantic."""
from __future__ import annotations

import logging
import re
from typing import Iterable

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.adapters.llm import get_llm
from app.adapters.vector import get_vector_store
from app.models import (
    Asset,
    AssetTag,
    Contributor,
    Engagement,
    EngagementCloudProvider,
    EngagementContributor,
    EngagementPlatform,
    EngagementTechStack,
    LessonLearned,
    Taxonomy,
    TaxonomyValue,
)
from app.schemas import AssetSummary, EngagementSummary, FacetCount, SearchFacets

log = logging.getLogger("search")


# --------------------------------------------------------------------------
# Display helpers
# --------------------------------------------------------------------------


def _client_display(eng: Engagement) -> str:
    if eng.client_anonymised or not eng.client_name:
        ind = eng.industry.value if eng.industry else "Engagement"
        return f"{ind} client"
    return eng.client_name


def _engagement_summary(db: Session, eng: Engagement, *, asset_count: int | None = None) -> EngagementSummary:
    if asset_count is None:
        asset_count = db.query(func.count(Asset.id)).filter(Asset.engagement_id == eng.id).scalar() or 0

    platform_values = (
        db.query(TaxonomyValue.value)
        .join(EngagementPlatform, EngagementPlatform.taxonomy_value_id == TaxonomyValue.id)
        .filter(EngagementPlatform.engagement_id == eng.id)
        .all()
    )
    tech_stack_values = (
        db.query(TaxonomyValue.value)
        .join(EngagementTechStack, EngagementTechStack.taxonomy_value_id == TaxonomyValue.id)
        .filter(EngagementTechStack.engagement_id == eng.id)
        .all()
    )
    cloud_values = (
        db.query(TaxonomyValue.value)
        .join(EngagementCloudProvider, EngagementCloudProvider.taxonomy_value_id == TaxonomyValue.id)
        .filter(EngagementCloudProvider.engagement_id == eng.id)
        .all()
    )

    team_member_names = (
        db.query(Contributor.full_name)
        .join(EngagementContributor, EngagementContributor.contributor_id == Contributor.id)
        .filter(EngagementContributor.engagement_id == eng.id)
        .order_by(EngagementContributor.contributor_id)
        .limit(5)
        .all()
    )

    summary_text = eng.summary or ""
    excerpt = (summary_text[:200] + "…") if len(summary_text) > 200 else summary_text or None

    return EngagementSummary(
        id=eng.id,
        name=eng.name,
        client_display=_client_display(eng),
        industry=eng.industry.value if eng.industry else None,
        use_case=eng.use_case.value if eng.use_case else None,
        platforms=[v[0] for v in platform_values],
        tech_stack=[v[0] for v in tech_stack_values],
        cloud_providers=[v[0] for v in cloud_values],
        asset_count=asset_count,
        created_at=eng.created_at,
        summary_excerpt=excerpt,
        team_member_names=[v[0] for v in team_member_names],
        created_by_username=eng.created_by_username,
    )


def _asset_summary(db: Session, asset: Asset) -> AssetSummary:
    tags = (
        db.query(TaxonomyValue.value)
        .join(AssetTag, AssetTag.taxonomy_value_id == TaxonomyValue.id)
        .filter(AssetTag.asset_id == asset.id)
        .all()
    )
    uploader_name = None
    if asset.uploader_contributor:
        uploader_name = asset.uploader_contributor.full_name
    return AssetSummary(
        id=asset.id,
        engagement_id=asset.engagement_id,
        title=asset.title,
        description=asset.description,
        asset_type=asset.asset_type.value if asset.asset_type else None,
        tags=[t[0] for t in tags],
        sensitivity_tier=asset.sensitivity_tier,
        storage_kind=asset.storage_kind or "local",
        uploaded_at=asset.uploaded_at,
        uploader_name=uploader_name,
        uploaded_by_username=asset.uploaded_by_username,
        file_size=asset.file_size,
        download_count=asset.download_count,
    )


# --------------------------------------------------------------------------
# Listings + facets (unchanged)
# --------------------------------------------------------------------------


def list_recent_engagements(db: Session, limit: int = 12, offset: int = 0) -> list[EngagementSummary]:
    engs = (
        db.query(Engagement)
        .filter(Engagement.status == "live")
        .order_by(Engagement.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [_engagement_summary(db, e) for e in engs]


def get_facets(db: Session) -> SearchFacets:
    facets = SearchFacets()
    for category, dest in (
        ("industry", facets.industry),
        ("function", facets.function),
        ("use_case", facets.use_case),
    ):
        rows = (
            db.query(TaxonomyValue.id, TaxonomyValue.value, func.count(Engagement.id))
            .join(Taxonomy, TaxonomyValue.taxonomy_id == Taxonomy.id)
            .outerjoin(
                Engagement,
                getattr(Engagement, f"{category}_value_id") == TaxonomyValue.id,
            )
            .filter(Taxonomy.name == category, TaxonomyValue.status == "canonical")
            .group_by(TaxonomyValue.id, TaxonomyValue.value)
            .all()
        )
        for vid, val, count in rows:
            dest.append(FacetCount(value_id=vid, value=val, count=int(count or 0)))

    for taxonomy_name, junction_cls, dest in (
        ("platform", EngagementPlatform, facets.platform),
        ("tech_stack", EngagementTechStack, facets.tech_stack),
        ("cloud_provider", EngagementCloudProvider, facets.cloud_provider),
    ):
        rows = (
            db.query(TaxonomyValue.id, TaxonomyValue.value, func.count(junction_cls.engagement_id))
            .join(Taxonomy, TaxonomyValue.taxonomy_id == Taxonomy.id)
            .outerjoin(junction_cls, junction_cls.taxonomy_value_id == TaxonomyValue.id)
            .filter(Taxonomy.name == taxonomy_name, TaxonomyValue.status == "canonical")
            .group_by(TaxonomyValue.id, TaxonomyValue.value)
            .all()
        )
        for vid, val, count in rows:
            dest.append(FacetCount(value_id=vid, value=val, count=int(count or 0)))

    asset_rows = (
        db.query(TaxonomyValue.id, TaxonomyValue.value, func.count(Asset.id))
        .join(Taxonomy, TaxonomyValue.taxonomy_id == Taxonomy.id)
        .outerjoin(Asset, Asset.asset_type_value_id == TaxonomyValue.id)
        .filter(Taxonomy.name == "asset_type", TaxonomyValue.status == "canonical")
        .group_by(TaxonomyValue.id, TaxonomyValue.value)
        .all()
    )
    for vid, val, count in asset_rows:
        facets.asset_type.append(FacetCount(value_id=vid, value=val, count=int(count or 0)))

    return facets


# --------------------------------------------------------------------------
# Multi-field keyword search
# --------------------------------------------------------------------------


def _tokenize(query: str) -> list[str]:
    """Split a search query into individual tokens (whitespace), lowercased."""
    return [t for t in re.split(r"\s+", (query or "").strip()) if t]


def _engagements_matching_term(db: Session, like: str) -> set[str]:
    """Return the set of engagement IDs that match the given LIKE pattern in ANY searchable field."""
    ids: set[str] = set()

    # 1. Direct engagement fields
    rows = (
        db.query(Engagement.id)
        .filter(
            Engagement.status == "live",
            or_(
                Engagement.name.ilike(like),
                Engagement.summary.ilike(like),
                Engagement.business_outcomes.ilike(like),
                Engagement.client_name.ilike(like),
            ),
        )
        .all()
    )
    ids.update(r[0] for r in rows)

    # 2. Industry / function / use_case taxonomy values
    for fk_attr in ("industry_value_id", "function_value_id", "use_case_value_id"):
        col = getattr(Engagement, fk_attr)
        rows = (
            db.query(Engagement.id)
            .join(TaxonomyValue, TaxonomyValue.id == col)
            .filter(TaxonomyValue.value.ilike(like))
            .all()
        )
        ids.update(r[0] for r in rows)

    # 3. Multi-value taxonomy junctions: platforms, tech stack, cloud provider
    for junction_cls in (EngagementPlatform, EngagementTechStack, EngagementCloudProvider):
        rows = (
            db.query(junction_cls.engagement_id)
            .join(TaxonomyValue, TaxonomyValue.id == junction_cls.taxonomy_value_id)
            .filter(TaxonomyValue.value.ilike(like))
            .all()
        )
        ids.update(r[0] for r in rows)

    # 4. Asset fields
    rows = (
        db.query(Asset.engagement_id)
        .filter(
            or_(
                Asset.title.ilike(like),
                Asset.description.ilike(like),
                Asset.extracted_text.ilike(like),
            )
        )
        .all()
    )
    ids.update(r[0] for r in rows)

    # 5. Asset type (taxonomy value via asset_type_value_id)
    rows = (
        db.query(Asset.engagement_id)
        .join(TaxonomyValue, TaxonomyValue.id == Asset.asset_type_value_id)
        .filter(TaxonomyValue.value.ilike(like))
        .all()
    )
    ids.update(r[0] for r in rows)

    # 6. Asset tags (any taxonomy value attached to the asset)
    rows = (
        db.query(Asset.engagement_id)
        .join(AssetTag, AssetTag.asset_id == Asset.id)
        .join(TaxonomyValue, TaxonomyValue.id == AssetTag.taxonomy_value_id)
        .filter(TaxonomyValue.value.ilike(like))
        .all()
    )
    ids.update(r[0] for r in rows)

    # 7. Lessons learned
    rows = (
        db.query(LessonLearned.engagement_id)
        .filter(
            or_(
                LessonLearned.situation.ilike(like),
                LessonLearned.action.ilike(like),
                LessonLearned.outcome.ilike(like),
                LessonLearned.platform_specific_notes.ilike(like),
            )
        )
        .all()
    )
    ids.update(r[0] for r in rows)

    # 8. Contributors (name / email / org)
    rows = (
        db.query(EngagementContributor.engagement_id)
        .join(Contributor, Contributor.id == EngagementContributor.contributor_id)
        .filter(
            or_(
                Contributor.full_name.ilike(like),
                Contributor.email.ilike(like),
                Contributor.organisation.ilike(like),
            )
        )
        .all()
    )
    ids.update(r[0] for r in rows)

    return ids


def _assets_matching_term(db: Session, like: str) -> set[str]:
    """Return asset IDs whose own fields, type, or tags match the LIKE pattern."""
    ids: set[str] = set()

    rows = (
        db.query(Asset.id)
        .filter(
            or_(
                Asset.title.ilike(like),
                Asset.description.ilike(like),
                Asset.extracted_text.ilike(like),
            )
        )
        .all()
    )
    ids.update(r[0] for r in rows)

    rows = (
        db.query(Asset.id)
        .join(TaxonomyValue, TaxonomyValue.id == Asset.asset_type_value_id)
        .filter(TaxonomyValue.value.ilike(like))
        .all()
    )
    ids.update(r[0] for r in rows)

    rows = (
        db.query(Asset.id)
        .join(AssetTag, AssetTag.asset_id == Asset.id)
        .join(TaxonomyValue, TaxonomyValue.id == AssetTag.taxonomy_value_id)
        .filter(TaxonomyValue.value.ilike(like))
        .all()
    )
    ids.update(r[0] for r in rows)

    return ids


def _intersect_token_matches(
    db: Session,
    tokens: list[str],
    matcher,
) -> set[str] | None:
    """Run the matcher per token; AND the resulting ID sets across tokens.

    Returns:
      None  → no tokens (caller should not filter)
      set() → at least one token matched nothing (caller should return empty)
      set   → IDs that match every token in some field
    """
    if not tokens:
        return None
    matching: set[str] | None = None
    for token in tokens:
        # Escape SQL-LIKE wildcards in user input so they don't match unintentionally.
        safe = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pattern = f"%{safe}%"
        term_ids = matcher(db, like_pattern)
        if matching is None:
            matching = term_ids
        else:
            matching &= term_ids
        if not matching:
            break
    return matching or set()


# --------------------------------------------------------------------------
# Main search
# --------------------------------------------------------------------------


def search(
    db: Session,
    *,
    query: str = "",
    industry: list[str] | None = None,
    function: list[str] | None = None,
    use_case: list[str] | None = None,
    platform: list[str] | None = None,
    tech_stack: list[str] | None = None,
    cloud_provider: list[str] | None = None,
    asset_type: list[str] | None = None,
    limit: int = 24,
    offset: int = 0,
) -> tuple[list[EngagementSummary], list[AssetSummary], bool]:
    query = (query or "").strip()
    used_semantic = False
    tokens = _tokenize(query)

    # ----- Engagement filtering (faceted) -----
    eng_q = db.query(Engagement).filter(Engagement.status == "live")
    if industry:
        eng_q = eng_q.filter(Engagement.industry_value_id.in_(industry))
    if function:
        eng_q = eng_q.filter(Engagement.function_value_id.in_(function))
    if use_case:
        eng_q = eng_q.filter(Engagement.use_case_value_id.in_(use_case))
    if platform:
        eng_q = eng_q.join(EngagementPlatform, EngagementPlatform.engagement_id == Engagement.id).filter(
            EngagementPlatform.taxonomy_value_id.in_(platform)
        )
    if tech_stack:
        eng_q = eng_q.join(EngagementTechStack, EngagementTechStack.engagement_id == Engagement.id).filter(
            EngagementTechStack.taxonomy_value_id.in_(tech_stack)
        )
    if cloud_provider:
        eng_q = eng_q.join(EngagementCloudProvider, EngagementCloudProvider.engagement_id == Engagement.id).filter(
            EngagementCloudProvider.taxonomy_value_id.in_(cloud_provider)
        )

    # ----- Engagement keyword pass -----
    eng_rows: list[Engagement] = []
    if tokens:
        matching_eng_ids = _intersect_token_matches(db, tokens, _engagements_matching_term)
        if matching_eng_ids is not None and matching_eng_ids:
            eng_rows = (
                eng_q.filter(Engagement.id.in_(list(matching_eng_ids)))
                .order_by(Engagement.created_at.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
        log.debug(
            "engagement search: tokens=%s matched=%d", tokens, len(matching_eng_ids or set())
        )
    else:
        eng_rows = (
            eng_q.order_by(Engagement.created_at.desc()).offset(offset).limit(limit).all()
        )

    # ----- Asset listing (kept for back-compat in API; UI can ignore) -----
    asset_q = (
        db.query(Asset)
        .join(Engagement, Asset.engagement_id == Engagement.id)
        .filter(Engagement.status == "live")
    )
    if asset_type:
        asset_q = asset_q.filter(Asset.asset_type_value_id.in_(asset_type))
    if industry:
        asset_q = asset_q.filter(Engagement.industry_value_id.in_(industry))
    if function:
        asset_q = asset_q.filter(Engagement.function_value_id.in_(function))
    if use_case:
        asset_q = asset_q.filter(Engagement.use_case_value_id.in_(use_case))

    asset_rows: list[Asset] = []
    if tokens:
        matching_asset_ids = _intersect_token_matches(db, tokens, _assets_matching_term)
        if matching_asset_ids is not None and matching_asset_ids:
            asset_rows = (
                asset_q.filter(Asset.id.in_(list(matching_asset_ids)))
                .order_by(Asset.uploaded_at.desc())
                .limit(limit)
                .all()
            )
    else:
        asset_rows = asset_q.order_by(Asset.uploaded_at.desc()).limit(limit).all()

    # ----- Semantic boost -----
    llm = get_llm()
    if query and llm.enabled:
        try:
            embeddings = llm.embed([query])
            if embeddings and embeddings[0]:
                vec = get_vector_store()
                hits = vec.query(embeddings[0], k=20)
                if hits:
                    used_semantic = True
                    seen_eng = {e.id for e in eng_rows}
                    semantic_eng_ids: list[str] = []
                    for h in hits:
                        eng_id = (h.get("metadata") or {}).get("engagement_id")
                        if eng_id and eng_id not in seen_eng and eng_id not in semantic_eng_ids:
                            semantic_eng_ids.append(eng_id)
                    if semantic_eng_ids:
                        # Apply the same faceted filters when surfacing semantic-only matches.
                        extra_q = db.query(Engagement).filter(
                            Engagement.id.in_(semantic_eng_ids), Engagement.status == "live"
                        )
                        if industry:
                            extra_q = extra_q.filter(Engagement.industry_value_id.in_(industry))
                        if function:
                            extra_q = extra_q.filter(Engagement.function_value_id.in_(function))
                        if use_case:
                            extra_q = extra_q.filter(Engagement.use_case_value_id.in_(use_case))
                        extra_engs = extra_q.all()
                        if extra_engs:
                            eng_rows = list(extra_engs) + eng_rows
                            eng_rows = eng_rows[:limit]
        except Exception:
            log.exception("Semantic boost failed; falling back to keyword/faceted only.")

    eng_summaries = [_engagement_summary(db, e) for e in eng_rows]
    asset_summaries = [_asset_summary(db, a) for a in asset_rows]
    return eng_summaries, asset_summaries, used_semantic
