"""Gated upload endpoints. All require an active uploader session."""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.adapters.storage import get_storage
from app.adapters.vector import get_vector_store
from app.auth import can_edit_asset, can_edit_engagement, current_uploader
from app.db import get_db
from app.ingestion import (
    extract_text,
    index_asset_text,
    suggest_sensitivity,
    suggest_tags,
    suggest_title_description,
)
from app.models import (
    Asset,
    AssetTag,
    AuditLog,
    Contributor,
    Engagement,
    EngagementCloudProvider,
    EngagementContributor,
    EngagementLLM,
    EngagementPlatform,
    EngagementTechStack,
    LessonLearned,
    ReusableComponent,
    Taxonomy,
    TaxonomyValue,
    UploaderAllowlist,
)
from app.schemas import (
    AssetSummary,
    AssetUpdate,
    EngagementCreate,
    EngagementSummary,
    EngagementUpdate,
    ExternalLinkAssetCreate,
    LessonCreate,
    LessonOut,
)
from app.search import _asset_summary, _engagement_summary

log = logging.getLogger("upload")

router = APIRouter(prefix="/api/upload", tags=["upload"])


def _slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60] or "asset"


def _get_or_create_contributor(
    db: Session, full_name: str, email: str, organisation: Optional[str]
) -> Contributor:
    full_name = (full_name or "").strip()
    email = (email or "").strip().lower()
    if not full_name or not email:
        raise HTTPException(status_code=400, detail="Contributor full_name and email are required.")
    existing = (
        db.query(Contributor)
        .filter(Contributor.full_name == full_name, Contributor.email == email)
        .first()
    )
    if existing:
        if organisation and not existing.organisation:
            existing.organisation = organisation
        return existing
    c = Contributor(full_name=full_name, email=email, organisation=organisation)
    db.add(c)
    db.flush()
    return c


def _get_or_create_taxonomy_value(
    db: Session, taxonomy_name: str, value_text: str, *, status: str = "proposed"
) -> Optional[TaxonomyValue]:
    """Resolve a typed-by-user taxonomy value, creating it if not present."""
    value_text = (value_text or "").strip()
    if not value_text:
        return None
    tax = db.query(Taxonomy).filter(Taxonomy.name == taxonomy_name).first()
    if not tax:
        log.warning("Taxonomy '%s' not found while resolving custom value '%s'.", taxonomy_name, value_text)
        return None
    # Case-insensitive existence check to avoid duplicates ("AWS" vs "aws")
    existing = (
        db.query(TaxonomyValue)
        .filter(
            TaxonomyValue.taxonomy_id == tax.id,
            TaxonomyValue.value.ilike(value_text),
        )
        .first()
    )
    if existing:
        return existing
    new_val = TaxonomyValue(taxonomy_id=tax.id, value=value_text, status=status)
    db.add(new_val)
    db.flush()
    log.info("Created taxonomy value '%s' under '%s' (status=%s).", value_text, taxonomy_name, status)
    return new_val


def _resolve_single(
    db: Session, taxonomy_name: str, value_id: Optional[str], custom_text: Optional[str]
) -> Optional[str]:
    if value_id:
        return value_id
    if custom_text:
        v = _get_or_create_taxonomy_value(db, taxonomy_name, custom_text)
        return v.id if v else None
    return None


def _resolve_multi(
    db: Session, taxonomy_name: str, value_ids: list[str], custom_texts: list[str]
) -> list[str]:
    out = list(value_ids or [])
    for txt in custom_texts or []:
        v = _get_or_create_taxonomy_value(db, taxonomy_name, txt)
        if v and v.id not in out:
            out.append(v.id)
    return out


# ---------- Engagement creation ----------


@router.post("/engagements", response_model=EngagementSummary)
def create_engagement(
    payload: EngagementCreate,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    try:
        contributor = _get_or_create_contributor(
            db,
            payload.contributor.full_name,
            payload.contributor.email,
            payload.contributor.organisation,
        )

        industry_id = _resolve_single(db, "industry", payload.industry_value_id, payload.industry_custom)
        function_id = _resolve_single(db, "function", payload.function_value_id, payload.function_custom)
        use_case_id = _resolve_single(db, "use_case", payload.use_case_value_id, payload.use_case_custom)

        platform_ids = _resolve_multi(db, "platform", payload.platform_value_ids, payload.platform_custom)
        tech_stack_ids = _resolve_multi(db, "tech_stack", payload.tech_stack_value_ids, payload.tech_stack_custom)
        cloud_ids = _resolve_multi(db, "cloud_provider", payload.cloud_provider_value_ids, payload.cloud_provider_custom)

        eng = Engagement(
            name=payload.name.strip(),
            client_name=(payload.client_name or "").strip() or None,
            client_anonymised=payload.client_anonymised,
            industry_value_id=industry_id,
            function_value_id=function_id,
            use_case_value_id=use_case_id,
            summary=payload.summary,
            business_outcomes=payload.business_outcomes,
            created_by_username=user.username,
            status="live",
        )
        db.add(eng)
        db.flush()

        # Creator
        db.add(
            EngagementContributor(
                engagement_id=eng.id,
                contributor_id=contributor.id,
                role_in_engagement="creator",
            )
        )

        # Team members
        seen_ids = {contributor.id}
        for member in payload.team_members or []:
            if not member.full_name or not member.email:
                continue
            mc = _get_or_create_contributor(db, member.full_name, member.email, member.organisation)
            if mc.id in seen_ids:
                continue
            seen_ids.add(mc.id)
            db.add(
                EngagementContributor(
                    engagement_id=eng.id,
                    contributor_id=mc.id,
                    role_in_engagement=member.role_in_engagement or "team_member",
                )
            )

        for pid in platform_ids:
            db.add(EngagementPlatform(engagement_id=eng.id, taxonomy_value_id=pid))
        for tid in tech_stack_ids:
            db.add(EngagementTechStack(engagement_id=eng.id, taxonomy_value_id=tid))
        for cid in cloud_ids:
            db.add(EngagementCloudProvider(engagement_id=eng.id, taxonomy_value_id=cid))

        db.add(
            AuditLog(
                actor_username=user.username,
                action="engagement.create",
                entity_type="engagement",
                entity_id=eng.id,
                detail_json=json.dumps({
                    "name": eng.name,
                    "contributor": contributor.full_name,
                    "team_members": len(payload.team_members or []),
                    "platforms": len(platform_ids),
                }),
            )
        )
        db.commit()
        db.refresh(eng)
        log.info("Engagement created: %s by %s", eng.id, user.username)
        return _engagement_summary(db, eng, asset_count=0)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log.exception("Engagement creation failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to create engagement.")


# ---------- Engagement edit / delete ----------


@router.patch("/engagements/{engagement_id}", response_model=EngagementSummary)
def update_engagement(
    engagement_id: str,
    payload: EngagementUpdate,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    eng = db.get(Engagement, engagement_id)
    if not eng:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    if not can_edit_engagement(user, eng):
        raise HTTPException(status_code=403, detail="You can only edit engagements you created.")

    try:
        # Scalar fields
        if payload.name is not None:
            eng.name = payload.name.strip() or eng.name
        if payload.client_name is not None:
            eng.client_name = (payload.client_name or "").strip() or None
        if payload.client_anonymised is not None:
            eng.client_anonymised = bool(payload.client_anonymised)
        if payload.summary is not None:
            eng.summary = payload.summary or None
        if payload.business_outcomes is not None:
            eng.business_outcomes = payload.business_outcomes or None

        # Single taxonomy fields — only touch if user explicitly sent them
        if payload.industry_value_id is not None or payload.industry_custom is not None:
            eng.industry_value_id = _resolve_single(
                db, "industry", payload.industry_value_id, payload.industry_custom
            )
        if payload.function_value_id is not None or payload.function_custom is not None:
            eng.function_value_id = _resolve_single(
                db, "function", payload.function_value_id, payload.function_custom
            )
        if payload.use_case_value_id is not None or payload.use_case_custom is not None:
            eng.use_case_value_id = _resolve_single(
                db, "use_case", payload.use_case_value_id, payload.use_case_custom
            )

        # Multi-value tax: full replace if either field was sent
        def _replace_multi(taxonomy_name, junction_cls, value_ids, custom_texts):
            if value_ids is None and custom_texts is None:
                return
            resolved = _resolve_multi(db, taxonomy_name, value_ids or [], custom_texts or [])
            db.query(junction_cls).filter(junction_cls.engagement_id == eng.id).delete()
            db.flush()
            for vid in resolved:
                db.add(junction_cls(engagement_id=eng.id, taxonomy_value_id=vid))

        _replace_multi("platform", EngagementPlatform, payload.platform_value_ids, payload.platform_custom)
        _replace_multi("tech_stack", EngagementTechStack, payload.tech_stack_value_ids, payload.tech_stack_custom)
        _replace_multi("cloud_provider", EngagementCloudProvider, payload.cloud_provider_value_ids, payload.cloud_provider_custom)

        eng.updated_at = datetime.utcnow()

        db.add(
            AuditLog(
                actor_username=user.username,
                action="engagement.update",
                entity_type="engagement",
                entity_id=eng.id,
                detail_json=json.dumps(payload.model_dump(exclude_unset=True), default=str)[:1000],
            )
        )
        db.commit()
        db.refresh(eng)
        log.info("Engagement updated: %s by %s", eng.id, user.username)
        return _engagement_summary(db, eng)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log.exception("Engagement update failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to update engagement.")


@router.delete("/engagements/{engagement_id}")
def delete_engagement(
    engagement_id: str,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    eng = db.get(Engagement, engagement_id)
    if not eng:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    if not can_edit_engagement(user, eng):
        raise HTTPException(status_code=403, detail="You can only delete engagements you created.")

    eng_id = eng.id
    eng_name = eng.name

    # Snapshot what we'll need for cleanup AFTER delete (URIs/IDs disappear once row is gone)
    asset_records = [
        (a.id, a.storage_kind, a.storage_uri) for a in eng.assets
    ]

    try:
        # Wipe junctions that don't have ORM cascade configured.
        for jcls in (
            EngagementPlatform,
            EngagementTechStack,
            EngagementCloudProvider,
            EngagementLLM,
            EngagementContributor,
        ):
            db.query(jcls).filter(jcls.engagement_id == eng_id).delete()
        db.flush()

        # ORM cascades wipe assets, asset_chunks, asset_tags, lessons_learned.
        db.delete(eng)

        db.add(
            AuditLog(
                actor_username=user.username,
                action="engagement.delete",
                entity_type="engagement",
                entity_id=eng_id,
                detail_json=json.dumps({"name": eng_name, "asset_count": len(asset_records)}),
            )
        )
        db.commit()
    except Exception as e:
        db.rollback()
        log.exception("Engagement delete failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to delete engagement.")

    # Best-effort cleanup of vector store and local files.
    try:
        vec = get_vector_store()
        for aid, _kind, _uri in asset_records:
            try:
                vec.delete_by_asset(aid)
            except Exception:
                log.exception("Vector cleanup failed for asset %s", aid)
    except Exception:
        log.exception("Vector store unavailable for cleanup")

    try:
        storage = get_storage()
        for _aid, kind, uri in asset_records:
            if kind == "external_link":
                continue
            try:
                storage.delete(uri)
            except Exception:
                log.exception("Storage cleanup failed for %s", uri)
    except Exception:
        log.exception("Storage unavailable for cleanup")

    log.info("Engagement deleted: %s (%d assets) by %s", eng_id, len(asset_records), user.username)
    return {"ok": True, "deleted_assets": len(asset_records)}


# ---------- Asset edit / delete ----------


@router.patch("/assets/{asset_id}", response_model=AssetSummary)
def update_asset(
    asset_id: str,
    payload: AssetUpdate,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    if not can_edit_asset(user, asset):
        raise HTTPException(status_code=403, detail="You can only edit assets you uploaded.")

    try:
        if payload.title is not None:
            asset.title = payload.title.strip() or asset.title
        if payload.description is not None:
            asset.description = payload.description or None
        if payload.asset_type_value_id is not None:
            asset.asset_type_value_id = payload.asset_type_value_id or None
        if payload.sensitivity_tier is not None:
            asset.sensitivity_tier = payload.sensitivity_tier or "public_to_practice"

        # Tag replacement: only if user sent either field
        if payload.tag_value_ids is not None or payload.custom_tags is not None:
            db.query(AssetTag).filter(AssetTag.asset_id == asset.id).delete()
            db.flush()
            for tid in (payload.tag_value_ids or []):
                if tid:
                    db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=tid))
            for ctn in (payload.custom_tags or []):
                v = _get_or_create_taxonomy_value(db, "keyword", ctn, status="canonical")
                if v:
                    db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=v.id))

        asset.last_edited_by_username = user.username
        asset.last_edited_at = datetime.utcnow()
        asset.version = (asset.version or 1) + 1

        db.add(
            AuditLog(
                actor_username=user.username,
                action="asset.update",
                entity_type="asset",
                entity_id=asset.id,
                detail_json=json.dumps(payload.model_dump(exclude_unset=True), default=str)[:1000],
            )
        )
        db.commit()
        db.refresh(asset)
        log.info("Asset updated: %s by %s", asset.id, user.username)
        return _asset_summary(db, asset)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log.exception("Asset update failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to update asset.")


@router.delete("/assets/{asset_id}")
def delete_asset(
    asset_id: str,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    if not can_edit_asset(user, asset):
        raise HTTPException(status_code=403, detail="You can only delete assets you uploaded.")

    # Snapshot before delete
    snap_id = asset.id
    snap_kind = asset.storage_kind
    snap_uri = asset.storage_uri
    snap_title = asset.title

    try:
        db.delete(asset)
        db.add(
            AuditLog(
                actor_username=user.username,
                action="asset.delete",
                entity_type="asset",
                entity_id=snap_id,
                detail_json=json.dumps({"title": snap_title}),
            )
        )
        db.commit()
    except Exception as e:
        db.rollback()
        log.exception("Asset delete failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to delete asset.")

    # Best-effort cleanup
    try:
        get_vector_store().delete_by_asset(snap_id)
    except Exception:
        log.exception("Vector cleanup failed for asset %s", snap_id)

    if snap_kind != "external_link":
        try:
            get_storage().delete(snap_uri)
        except Exception:
            log.exception("Storage cleanup failed for asset %s", snap_id)

    log.info("Asset deleted: %s by %s", snap_id, user.username)
    return {"ok": True}


# ---------- Lessons ----------


@router.post("/engagements/{engagement_id}/lessons", response_model=LessonOut)
def add_lesson(
    engagement_id: str,
    payload: LessonCreate,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    eng = db.get(Engagement, engagement_id)
    if not eng:
        raise HTTPException(status_code=404, detail="Engagement not found.")
    contributor = _get_or_create_contributor(
        db, payload.contributor.full_name, payload.contributor.email, payload.contributor.organisation
    )
    lesson = LessonLearned(
        engagement_id=eng.id,
        situation=payload.situation,
        action=payload.action,
        outcome=payload.outcome,
        platform_specific_notes=payload.platform_specific_notes,
        created_by_contributor_id=contributor.id,
    )
    db.add(lesson)
    db.add(
        AuditLog(
            actor_username=user.username,
            action="lesson.create",
            entity_type="engagement",
            entity_id=eng.id,
        )
    )
    db.commit()
    db.refresh(lesson)
    return LessonOut(
        id=lesson.id,
        situation=lesson.situation,
        action=lesson.action,
        outcome=lesson.outcome,
        platform_specific_notes=lesson.platform_specific_notes,
        created_by_name=contributor.full_name,
        created_at=lesson.created_at,
    )


# ---------- Asset upload (file) ----------


@router.post("/engagements/{engagement_id}/assets", response_model=AssetSummary)
async def upload_asset(
    engagement_id: str,
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    asset_type_value_id: Optional[str] = Form(None),
    sensitivity_tier: str = Form("public_to_practice"),
    tag_value_ids: str = Form(""),
    custom_tags: str = Form(""),  # comma-separated free-form tags
    contributor_full_name: str = Form(...),
    contributor_email: str = Form(...),
    contributor_organisation: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    try:
        eng = db.get(Engagement, engagement_id)
        if not eng:
            raise HTTPException(status_code=404, detail="Engagement not found.")

        contributor = _get_or_create_contributor(
            db, contributor_full_name, contributor_email, contributor_organisation
        )

        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty file.")

        storage = get_storage()
        safe_name = _slug(Path(file.filename or "asset").stem)
        ext = Path(file.filename or "").suffix.lower()
        key = f"{eng.id}/{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{safe_name}{ext}"

        storage_uri, size, content_hash = storage.upload(key, io.BytesIO(raw))

        asset = Asset(
            engagement_id=eng.id,
            title=(title or Path(file.filename or "Untitled").stem).strip(),
            description=description,
            asset_type_value_id=asset_type_value_id,
            sensitivity_tier=sensitivity_tier or "public_to_practice",
            storage_kind=storage.kind(),
            storage_uri=storage_uri,
            content_hash=content_hash,
            file_size=size,
            mime_type=file.content_type,
            uploaded_by_username=user.username,
            uploaded_by_contributor_id=contributor.id,
        )
        db.add(asset)
        db.flush()

        # Tag IDs (canonical) + custom tags (free-form, go under "keyword")
        tag_ids = [t.strip() for t in (tag_value_ids or "").split(",") if t.strip()]
        for tid in tag_ids:
            db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=tid))
        custom_tag_names = [t.strip() for t in (custom_tags or "").split(",") if t.strip()]
        for ctn in custom_tag_names:
            v = _get_or_create_taxonomy_value(db, "keyword", ctn, status="canonical")
            if v:
                db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=v.id))

        # Text extraction + indexing
        text = extract_text(file.filename or "", file.content_type or "", raw)
        try:
            index_asset_text(db, asset, text)
        except Exception:
            log.exception("Indexing failed for asset %s; continuing without embeddings.", asset.id)

        contributor.asset_count = (contributor.asset_count or 0) + 1

        db.add(
            AuditLog(
                actor_username=user.username,
                action="asset.upload",
                entity_type="asset",
                entity_id=asset.id,
                detail_json=json.dumps(
                    {
                        "engagement_id": eng.id,
                        "title": asset.title,
                        "size": size,
                        "mime": asset.mime_type,
                        "contributor": contributor.full_name,
                    }
                ),
            )
        )
        db.commit()
        db.refresh(asset)
        log.info("Asset uploaded: %s (%s bytes) to %s", asset.id, size, eng.id)
        return _asset_summary(db, asset)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log.exception("Asset upload failed: %s", e)
        raise HTTPException(status_code=500, detail="Asset upload failed.")


# ---------- Asset upload (external link, e.g. SharePoint / OneDrive) ----------


@router.post("/engagements/{engagement_id}/assets/link", response_model=AssetSummary)
def upload_asset_link(
    engagement_id: str,
    payload: ExternalLinkAssetCreate,
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    try:
        eng = db.get(Engagement, engagement_id)
        if not eng:
            raise HTTPException(status_code=404, detail="Engagement not found.")

        if not payload.external_url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="external_url must start with http:// or https://")

        contributor = _get_or_create_contributor(
            db,
            payload.contributor.full_name,
            payload.contributor.email,
            payload.contributor.organisation,
        )

        # Detect source from URL
        url_lower = payload.external_url.lower()
        source = payload.external_source or "link"
        if "sharepoint.com" in url_lower:
            source = "sharepoint"
        elif "onedrive" in url_lower or "1drv.ms" in url_lower:
            source = "onedrive"
        elif "github.com" in url_lower:
            source = "github"
        elif "drive.google.com" in url_lower:
            source = "google_drive"

        asset = Asset(
            engagement_id=eng.id,
            title=payload.title.strip(),
            description=payload.description,
            asset_type_value_id=payload.asset_type_value_id,
            sensitivity_tier=payload.sensitivity_tier or "public_to_practice",
            storage_kind="external_link",
            storage_uri=payload.external_url,
            external_source=source,
            uploaded_by_username=user.username,
            uploaded_by_contributor_id=contributor.id,
        )
        db.add(asset)
        db.flush()

        for tid in payload.tag_value_ids:
            db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=tid))
        for ctn in payload.custom_tags or []:
            v = _get_or_create_taxonomy_value(db, "keyword", ctn, status="canonical")
            if v:
                db.add(AssetTag(asset_id=asset.id, taxonomy_value_id=v.id))

        contributor.asset_count = (contributor.asset_count or 0) + 1

        db.add(
            AuditLog(
                actor_username=user.username,
                action="asset.link",
                entity_type="asset",
                entity_id=asset.id,
                detail_json=json.dumps(
                    {"engagement_id": eng.id, "url": payload.external_url, "source": source}
                ),
            )
        )
        db.commit()
        db.refresh(asset)
        log.info("Asset link added: %s (%s) to %s", asset.id, source, eng.id)
        return _asset_summary(db, asset)
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log.exception("Asset link creation failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to add link asset.")


# ---------- AI suggestion endpoints ----------


@router.post("/ai/title-draft")
async def ai_title_draft(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    raw = await file.read()
    text = extract_text(file.filename or "", file.content_type or "", raw)
    out = suggest_title_description(
        db, filename=file.filename or "", text=text, uploader_username=user.username, asset_id=None
    )
    db.commit()
    return {"feature": "title_draft", "suggestions": out, "extracted_text_preview": text[:1000]}


@router.post("/ai/tag-suggest")
async def ai_tag_suggest(
    file: UploadFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    raw = await file.read()
    text = extract_text(file.filename or "", file.content_type or "", raw)
    suggestions = suggest_tags(
        db, title=title, description=description, text=text, uploader_username=user.username, asset_id=None
    )
    db.commit()
    return {"feature": "tag_suggest", "suggestions": suggestions}


@router.post("/ai/sensitivity-suggest")
async def ai_sensitivity_suggest(
    file: UploadFile = File(...),
    title: str = Form(""),
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    raw = await file.read()
    text = extract_text(file.filename or "", file.content_type or "", raw)
    suggestions = suggest_sensitivity(
        db, title=title, text=text, uploader_username=user.username, asset_id=None
    )
    db.commit()
    return {"feature": "sensitivity_suggest", "suggestions": suggestions}


@router.post("/reusables")
def add_reusable(
    name: str = Form(...),
    component_type: str = Form(...),
    description: str = Form(""),
    content_uri: str = Form(""),
    sensitivity_tier: str = Form("public_to_practice"),
    contributor_full_name: str = Form(...),
    contributor_email: str = Form(...),
    contributor_organisation: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: UploaderAllowlist = Depends(current_uploader),
):
    contributor = _get_or_create_contributor(
        db, contributor_full_name, contributor_email, contributor_organisation
    )
    rc = ReusableComponent(
        name=name.strip(),
        component_type=component_type,
        description=description or None,
        content_uri=content_uri or None,
        sensitivity_tier=sensitivity_tier,
        created_by_contributor_id=contributor.id,
    )
    db.add(rc)
    db.add(
        AuditLog(
            actor_username=user.username,
            action="reusable.create",
            entity_type="reusable",
            entity_id=rc.id,
            detail_json=json.dumps({"name": rc.name, "type": rc.component_type}),
        )
    )
    db.commit()
    db.refresh(rc)
    return {
        "id": rc.id,
        "name": rc.name,
        "type": rc.component_type,
        "description": rc.description,
        "content_uri": rc.content_uri,
        "sensitivity_tier": rc.sensitivity_tier,
    }
