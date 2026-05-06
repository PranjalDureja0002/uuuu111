export interface TaxonomyValue {
  id: string;
  value: string;
  status: string;
}

export interface Taxonomy {
  id: string;
  name: string;
  label: string;
  values: TaxonomyValue[];
}

export interface FacetCount {
  value_id: string;
  value: string;
  count: number;
}

export interface SearchFacets {
  industry: FacetCount[];
  function: FacetCount[];
  platform: FacetCount[];
  tech_stack: FacetCount[];
  cloud_provider: FacetCount[];
  use_case: FacetCount[];
  asset_type: FacetCount[];
}

export interface EngagementSummary {
  id: string;
  name: string;
  client_display: string;
  industry: string | null;
  use_case: string | null;
  platforms: string[];
  tech_stack: string[];
  cloud_providers: string[];
  asset_count: number;
  created_at: string;
  summary_excerpt: string | null;
  team_member_names: string[];
  created_by_username: string | null;
}

export interface AssetSummary {
  id: string;
  engagement_id: string;
  title: string;
  description: string | null;
  asset_type: string | null;
  tags: string[];
  sensitivity_tier: string;
  storage_kind: string;
  uploaded_at: string;
  uploader_name: string | null;
  uploaded_by_username: string | null;
  file_size: number | null;
  download_count: number;
}

export interface ContributorOut {
  id: string;
  full_name: string;
  email: string;
  organisation: string | null;
  asset_count: number;
  role_in_engagement: string | null;
}

export interface LessonOut {
  id: string;
  situation: string;
  action: string;
  outcome: string;
  platform_specific_notes: string | null;
  created_by_name: string | null;
  created_at: string;
}

export interface EngagementDetail extends EngagementSummary {
  client_name: string | null;
  client_anonymised: boolean;
  function: string | null;
  business_outcomes: string | null;
  full_summary: string | null;
  assets: AssetSummary[];
  lessons: LessonOut[];
  contributors: ContributorOut[];
}

export interface SearchResult {
  engagements: EngagementSummary[];
  assets: AssetSummary[];
  total: number;
  query: string;
  used_semantic: boolean;
}

export interface SessionUser {
  username: string;
  full_name: string;
  email: string;
  is_admin: boolean;
}

export interface UploaderOut {
  username: string;
  full_name: string;
  email: string;
  organisation: string | null;
  is_admin: boolean;
  active: boolean;
  created_at: string;
}

export interface AuditOut {
  id: string;
  actor_username: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  detail_json: string | null;
  ts: string;
}

export interface AICallOut {
  id: string;
  feature_name: string;
  model: string | null;
  latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  input_preview: string | null;
  output_preview: string | null;
  disposition: string | null;
  uploader_username: string | null;
  asset_id: string | null;
  ts: string;
}

export interface ContributorIn {
  full_name: string;
  email: string;
  organisation?: string | null;
  role_in_engagement?: string | null;
}
