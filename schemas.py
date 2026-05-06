from datetime import datetime
from typing import Optional

from pydantic import BaseModel, EmailStr, Field


class ContributorIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    organisation: Optional[str] = None
    role_in_engagement: Optional[str] = None  # used for team_members


class ContributorOut(BaseModel):
    id: str
    full_name: str
    email: str
    organisation: Optional[str] = None
    asset_count: int = 0
    role_in_engagement: Optional[str] = None

    class Config:
        from_attributes = True


class TaxonomyValueOut(BaseModel):
    id: str
    value: str
    status: str

    class Config:
        from_attributes = True


class TaxonomyOut(BaseModel):
    id: str
    name: str
    label: str
    values: list[TaxonomyValueOut]

    class Config:
        from_attributes = True


class EngagementCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    client_name: Optional[str] = None
    client_anonymised: bool = False

    industry_value_id: Optional[str] = None
    industry_custom: Optional[str] = None  # type-your-own when "Other" selected

    function_value_id: Optional[str] = None
    function_custom: Optional[str] = None

    use_case_value_id: Optional[str] = None
    use_case_custom: Optional[str] = None

    platform_value_ids: list[str] = []
    platform_custom: list[str] = []  # custom values typed by user

    tech_stack_value_ids: list[str] = []
    tech_stack_custom: list[str] = []

    cloud_provider_value_ids: list[str] = []
    cloud_provider_custom: list[str] = []

    summary: Optional[str] = None
    business_outcomes: Optional[str] = None

    contributor: ContributorIn  # creator (required)
    team_members: list[ContributorIn] = []  # optional teammates


class EngagementSummary(BaseModel):
    id: str
    name: str
    client_display: str
    industry: Optional[str] = None
    use_case: Optional[str] = None
    platforms: list[str] = []
    tech_stack: list[str] = []
    cloud_providers: list[str] = []
    asset_count: int = 0
    created_at: datetime
    summary_excerpt: Optional[str] = None
    team_member_names: list[str] = []  # short names for compact display
    created_by_username: Optional[str] = None  # used by frontend to show edit/delete


class AssetSummary(BaseModel):
    id: str
    engagement_id: str
    title: str
    description: Optional[str] = None
    asset_type: Optional[str] = None
    tags: list[str] = []
    sensitivity_tier: str
    storage_kind: str = "local"
    uploaded_at: datetime
    uploader_name: Optional[str] = None
    uploaded_by_username: Optional[str] = None  # used by frontend for edit/delete checks
    file_size: Optional[int] = None
    download_count: int = 0


class EngagementDetail(EngagementSummary):
    client_name: Optional[str] = None
    client_anonymised: bool = False
    function: Optional[str] = None
    business_outcomes: Optional[str] = None
    full_summary: Optional[str] = None
    assets: list[AssetSummary] = []
    lessons: list["LessonOut"] = []
    contributors: list[ContributorOut] = []


class LessonOut(BaseModel):
    id: str
    situation: str
    action: str
    outcome: str
    platform_specific_notes: Optional[str] = None
    created_by_name: Optional[str] = None
    created_at: datetime


class LessonCreate(BaseModel):
    situation: str
    action: str
    outcome: str
    platform_specific_notes: Optional[str] = None
    contributor: ContributorIn


class SearchResult(BaseModel):
    engagements: list[EngagementSummary]
    assets: list[AssetSummary]  # kept for API back-compat; UI may ignore
    total: int
    query: str
    used_semantic: bool = False


class FacetCount(BaseModel):
    value_id: str
    value: str
    count: int


class SearchFacets(BaseModel):
    industry: list[FacetCount] = []
    function: list[FacetCount] = []
    platform: list[FacetCount] = []
    tech_stack: list[FacetCount] = []
    cloud_provider: list[FacetCount] = []
    use_case: list[FacetCount] = []
    asset_type: list[FacetCount] = []


class LoginIn(BaseModel):
    username: str
    password: str


class LoginOut(BaseModel):
    username: str
    full_name: str
    email: str
    is_admin: bool


class AISuggestion(BaseModel):
    feature: str
    suggestions: dict
    call_id: Optional[str] = None


class UploaderCreate(BaseModel):
    username: str
    password: str
    full_name: str
    email: EmailStr
    organisation: Optional[str] = None
    is_admin: bool = False


class UploaderUpdate(BaseModel):
    full_name: Optional[str] = None
    email: Optional[EmailStr] = None
    organisation: Optional[str] = None
    is_admin: Optional[bool] = None


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=6, max_length=128)


class UploaderOut(BaseModel):
    username: str
    full_name: str
    email: str
    organisation: Optional[str] = None
    is_admin: bool
    active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class TaxonomyValueCreate(BaseModel):
    taxonomy_name: str
    value: str
    status: str = "canonical"


class AuditOut(BaseModel):
    id: str
    actor_username: Optional[str] = None
    action: str
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    detail_json: Optional[str] = None
    ts: datetime

    class Config:
        from_attributes = True


class AICallOut(BaseModel):
    id: str
    feature_name: str
    model: Optional[str] = None
    latency_ms: Optional[int] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    input_preview: Optional[str] = None
    output_preview: Optional[str] = None
    disposition: Optional[str] = None
    uploader_username: Optional[str] = None
    asset_id: Optional[str] = None
    ts: datetime

    class Config:
        from_attributes = True


class EngagementUpdate(BaseModel):
    name: Optional[str] = None
    client_name: Optional[str] = None
    client_anonymised: Optional[bool] = None
    industry_value_id: Optional[str] = None
    industry_custom: Optional[str] = None
    function_value_id: Optional[str] = None
    function_custom: Optional[str] = None
    use_case_value_id: Optional[str] = None
    use_case_custom: Optional[str] = None
    platform_value_ids: Optional[list[str]] = None
    platform_custom: Optional[list[str]] = None
    tech_stack_value_ids: Optional[list[str]] = None
    tech_stack_custom: Optional[list[str]] = None
    cloud_provider_value_ids: Optional[list[str]] = None
    cloud_provider_custom: Optional[list[str]] = None
    summary: Optional[str] = None
    business_outcomes: Optional[str] = None


class AssetUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    asset_type_value_id: Optional[str] = None
    sensitivity_tier: Optional[str] = None
    tag_value_ids: Optional[list[str]] = None
    custom_tags: Optional[list[str]] = None


class ExternalLinkAssetCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: Optional[str] = None
    asset_type_value_id: Optional[str] = None
    sensitivity_tier: str = "public_to_practice"
    tag_value_ids: list[str] = []
    custom_tags: list[str] = []
    contributor: ContributorIn
    external_url: str = Field(min_length=8)
    external_source: str = "link"  # sharepoint | onedrive | github | other


EngagementDetail.model_rebuild()
