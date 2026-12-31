export type ProductIntegration = "gmail_activity" | "gmail_drafts" | "anthropic_drafts" | "sms";

export type Product = {
  integration_preferences?: Record<ProductIntegration, boolean> | null;
  id: string;
  product_name: string;
  product_description?: string | null;
  target_customer: string;
  problem_being_solved?: string | null;
  value_proposition?: string | null;
  target_geography: string;
  validation_goal?: string | null;
  qualification_criteria: QualificationCriterion[];
  preferred_discovery_sources: DiscoverySource[];
  outreach_objective?: string | null;
  constraints: string[];
  offer_summary?: string | null;
  ideal_customer_signals: string[];
  lead_workflow?: AttributeLeadWorkflow | null;
  search_signal_defaults?: AttributeLeadWorkflow | null;
  search_draft?: ProductSearchDraft | null;
  exclusions: string[];
  typical_deal_value?: string | null;
  source_url?: string | null;
  source_fingerprint?: string | null;
  source_last_checked_at?: string | null;
  source_evidence?: Record<string, unknown> | null;
  webhook_url?: string | null;
  webhook_enabled?: boolean;
  archived_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type LeadMatchAttribute = {
  key: string;
  label: string;
  value_type: "boolean" | "number" | "text";
};

export type LeadMatchRule = {
  attribute: string;
  operator: "present" | "equals" | "at_least" | "at_most";
  value: boolean | number | string | null;
  providers: string[];
};

export type AttributeLeadWorkflow = {
  kind: "business_attributes";
  match: "all" | "any";
  rules: LeadMatchRule[];
  exclude_rules?: LeadMatchRule[];
};

export type ProductSignalSuggestion = { rule: LeadMatchRule; reason: string };

export type UnsupportedSearchCriterion = {
  effect: "include" | "exclude";
  label: string;
  evidence_needed: string;
};

export type SearchDraftIntent = {
  schema_version: 1;
  target: string;
  source: "local_businesses" | "needs_source" | null;
  source_label: string | null;
  trade: string | null;
  places: string[];
  country_code: "CA" | "US" | "MX" | null;
  unavailable: UnsupportedSearchCriterion[];
};

export type ProductSearchDraft = Omit<SearchDraftIntent, "schema_version"> & {
  schema_version: 1 | 2;
  generated_from?: string | null;
  customer_kind?: ProfileCustomerKind;
  min_google_rating?: number | null;
  max_google_rating?: number | null;
  min_review_count?: number | null;
  max_review_count?: number | null;
  batch_size?: number;
  refill_policy?: Territory["refill_policy"];
  niche_id: string | null;
  region_code: string;
  city_ids: string[];
  website_services: string[];
  workflow: AttributeLeadWorkflow | null;
};

export type ProductSignalSuggestions = SearchDraftIntent & {
  status: "not_requested" | "pending" | "ready" | "unavailable";
  draft_id?: string | null;
  include: ProductSignalSuggestion[];
  exclude: ProductSignalSuggestion[];
};

export type PreparedCriterion = {
  id: string;
  label: string;
  effect: "required" | "alternative" | "excluded";
  evidence_needed: string;
  verifiable: boolean;
};

export type SearchScopeSelection = {
  offer_ids: string[];
  audience_ids: string[];
  country_code: "CA" | "US" | null;
  city_ids: string[];
  rating: number | null;
  rating_direction: "minimum" | "maximum" | null;
};

export type SearchScope = {
  offers: Array<{ id: string; label: string; evidence?: string | null }>;
  audiences: Array<{
    id: string; label: string; requires_market?: boolean; offers_google_rating?: boolean; has_source?: boolean;
  }>;
  show_market: boolean;
  requires_market: boolean;
  rating?: { question: string; direction: "minimum" | "maximum" } | null;
  questions?: Array<{ field: "audience" | "offer" | "market" | "context"; question: string }>;
  market_kind?: "city" | "region";
  selection: SearchScopeSelection;
};

export type SearchScopeAnswers = Partial<Record<"audience" | "offer" | "context", string>>;

export type PreparedProductSearch = {
  status: "not_requested" | "pending" | "failed" | "ready" | "blocked" | "clarifying";
  version_id: string | null;
  prompt?: string | null;
  target: string | null;
  geography: string | null;
  requires_geography: boolean;
  geography_assumed?: boolean;
  result_limit?: number;
  audience_options?: string[];
  sources: string[];
  google_requests_today?: number | null;
  google_requests_month?: number | null;
  provider_costs?: string[];
  suggested_sources?: Array<{ label: string; evidence: string }>;
  unavailable_filters?: string[];
  unavailable_requirements?: Array<{ id: string; label: string; evidence_needed: string; excluded: boolean }>;
  can_run_with_scope_changes?: boolean;
  criteria: PreparedCriterion[];
  scope?: SearchScope | null;
  latest_run: PreparedProductRun | null;
};

export type PreparedProductRun = Pick<DiscoveryRun, "id" | "status"> & {
  version_id?: string | null;
  geography?: string | null;
  result_limit?: number | null;
  enforced_criteria?: string[];
  released_requirements?: string[];
  scope?: SearchScopeSelection | null;
  progress?: { stage?: string; found?: number; checked?: number; matched?: number; already_seen?: number; unverified?: number };
  resume_at?: string | null;
  source_failures?: number;
  refinement?: string | null;
};

export type RunPreparedSearchInput = {
  version_id: string;
  request_id: string;
  geography?: string;
  result_limit: number;
  enforced_criteria: string[];
  released_requirements?: string[];
  scope?: SearchScopeSelection;
};

export type SearchChatSummary = { id: string; title: string; updated_at: string };

export type SearchChat = {
  id: string;
  turns: Array<{
    id: string;
    message: string | null;
    reply: string | null;
    status: "pending" | "answered" | "failed";
    error?: string | null;
  }>;
  plan: PreparedProductSearch;
  runs: Array<{ id: string; name: string; status: string; created_at: string }>;
  default_location: string | null;
};

export type LeadMatchEvidence = {
  label: string;
  attribute_key: string;
  value: boolean | number | string;
  source: string | null;
  observed_at: string;
};

export type ProductDescriptionInput = {
  product_name: string;
  description: string;
  target_geography?: string;
};

export type ProductProfileInput = {
  product_name: string;
  offer_summary: string;
  target_customer: string;
  problem_being_solved: string;
  target_geography?: string;
  ideal_customer_signals: string[];
  exclusions: string[];
};

export type QualificationCriterion = {
  id?: string | null;
  label: string;
  description?: string | null;
  weight: number;
  required: boolean;
  evidence_required: boolean;
};

export type DiscoverySource = {
  type: "web_search" | "directory" | "seed" | "manual" | "api";
  value: string;
  limit?: number | null;
  notes?: string | null;
};

export type DiscoveryRun = {
  id: string;
  product_id: string;
  territory_id?: string | null;
  name?: string | null;
  goal_type: "learn" | "sell";
  icp_preset_id?: string | null;
  source_preset_id?: string | null;
  source_input?: string | null;
  source_inputs?: Record<string, unknown>;
  status: string;
  stage: string;
  max_leads: number;
  channels: string[];
  discovery_seeds: ResultSeedInput[];
  goal_override?: string | null;
  failure_reason?: string | null;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type DiscoveryRunSource = {
  id: string;
  campaign_id: string;
  slot: "discovery" | "contact" | "verify" | "signal";
  provider_id: string;
  mode: "accumulate" | "first_good";
  input: Record<string, unknown>;
  config: Record<string, unknown>;
  priority: number;
  enabled: boolean;
  budget_limit?: number | null;
  created_at: string;
  updated_at: string;
};

export type DiscoveryRunCreateInput = {
  product_id: string;
  name: string;
  goal_type?: "learn" | "sell";
  icp_preset_id?: string | null;
  source_preset_id?: string | null;
  source_input?: string | null;
  source_inputs?: Record<string, unknown>;
  max_leads: number;
  channels: string[];
  discovery_seeds?: ResultSeedInput[];
  goal_override?: string | null;
};

export type SourceRequestSource = string;

export type SourceProvider = {
  id: string;
  label: string;
  configured: boolean;
  detail?: string | null;
};

export type GmailConnectionStatus = {
  email_sending_available?: boolean;
  sync_enabled?: boolean;
  sync_paused?: boolean;
  last_synced_at?: string | null;
  sync_error?: string | null;
  unmatched_messages?: { id: string; subject: string; sender: string; occurred_at: string; leads: { id: string; name: string }[] }[];
  drafts?: { configured: boolean; connected: boolean; email_address?: string | null; error?: string | null };
  product_id: string | null;
  workspace_id?: string | null;
  provider: "gmail";
  connected: boolean;
  email_address?: string | null;
  scopes: string[];
  last_error?: string | null;
};

export type GmailAuthorizationUrl = {
  authorization_url: string;
};

export type GmailSavedDraft = {
  id: string;
  view_url: string;
};

export type SenderProfile = {
  workspace_id: string;
  sender_legal_name?: string | null;
  sender_mailing_address?: string | null;
  sender_contact?: string | null;
  complete: boolean;
};

export type SourceRequestInput = {
  product_id: string;
  source: SourceRequestSource;
  name?: string;
  prompt: string;
  max_results: number;
  run_immediately?: boolean;
  business_category?: string;
  geography?: string;
  opportunity_type?: "any" | "missing_website" | "missing_or_unavailable_website" | "weak_or_missing_website";
  evidence_max_age_days?: number;
  apply_product_defaults?: boolean;
  intent_override?: SearchIntent;
};

export type SearchCriterionMode = "required" | "alternative" | "excluded";

export type SearchIntentCriterion = {
  id: string;
  description: string;
  mode: SearchCriterionMode;
  fact_key?: string | null;
  operator?: string | null;
  value?: string | number | boolean | string[] | null;
  evidence_requirement: string;
};

export type SearchIntent = {
  schema_version: number;
  business_category: string;
  location: string;
  country?: string;
  included_subcategories: string[];
  criteria: SearchIntentCriterion[];
  contact_requirements: string[];
  required_signals: string[];
  excluded_result_types: string[];
  search_query: string;
  search_url?: string;
  confidence: number;
  rationale: string;
};

export type SourceRequestRun = {
  plan: {
    source: SourceRequestSource;
    action: "list_contacts";
    query: string;
    max_results: number;
    source_preset_id: string;
    explanation: string;
    tasks?: Array<{
      provider_id: string;
      query: string;
      stage: number;
      priority: number;
      max_results: number;
      reason: string;
    }>;
  };
  run: DiscoveryRun;
  state: "ready" | "expanding";
  current_result_count: number;
  requested_result_count: number;
  contract_hash: string;
  interpreted_intent?: SearchIntent | null;
  unsupported_criteria: string[];
  unresolved_criteria: string[];
};

export type ResultSeedInput = {
  company_name: string;
  website_url?: string | null;
  contact_email?: string | null;
  geography?: string | null;
  description?: string | null;
  source?: string | null;
  raw?: Record<string, unknown> | null;
};

export type LeadReviewStatus = "unreviewed" | "good_fit" | "maybe" | "not_fit";
export type AgentFitStatus = "good_fit" | "maybe" | "not_fit";
export type ContactVerificationStatus = "unverified" | "valid" | "risky" | "invalid" | "unknown";
export type ContactPolicyStatus = "allowed" | "suppressed" | "unsubscribed" | "bounced";
export type SuppressionScope = "product" | "workspace" | "global";

export type LeadUpdateInput = {
  review_status?: LeadReviewStatus;
  review_note?: string | null;
  shortlisted?: boolean;
  territory_id?: string | null;
};

export type LeadContactPolicyInput = {
  status: ContactPolicyStatus;
  reason?: string | null;
  scope?: SuppressionScope;
};

export type LeadDemo = {
  enabled: boolean;
  status: "empty" | "ready" | "approved";
  url: string | null;
  slug: string | null;
  features: string[];
  approved_at: string | null;
  tracking_available: boolean;
  generation_status: "idle" | "queued" | "generating" | "failed";
  draft: { html: string; improvements: string[]; model: string; generated_at: string } | null;
  error?: string | null;
};

export type AnthropicConnection = {
  configured: boolean;
  connected: boolean;
  model: string;
  models: {
    id: string;
    label: string;
    input_usd_per_million: number;
    output_usd_per_million: number;
  }[];
};

export type AIWorkflow = "vetting" | "outreach";

export type WorkspaceSpendingLimits = {
  daily_limit_micros: number | null;
  monthly_limit_micros: number | null;
};

export type WorkspaceUsage = WorkspaceSpendingLimits & {
  daily_used_micros: number;
  monthly_used_micros: number;
  products: { product_id: string | null; name: string; calls: number; cost_micros: number }[];
};

export type AISettingsUpdate = {
  daily_limit_micros: number | null;
  monthly_limit_micros: number | null;
};

export type AISettings = AISettingsUpdate & {
  daily_used_micros: number;
  monthly_used_micros: number;
};

export type WorkspaceAIModels = {
  models: Partial<Record<AIWorkflow, string | null>>;
  default_models: Record<AIWorkflow, string | null>;
  options: {
    id: string;
    label: string;
    provider: string;
    input_usd_per_million: number;
    output_usd_per_million: number;
    available: boolean;
  }[];
};

export type AIEstimate = {
  model: string | null;
  label: string | null;
  estimated_micros: number | null;
};

export type DemoVisit = {
  id: string;
  visited_at: string;
  channel: string | null;
  seconds: number;
};

export type VettingReview = {
  business_id: string;
  business_name: string;
  checked_at: string;
  recommendation: "high_potential" | "pass" | "insufficient_evidence";
  reason: string;
};

export type WebsiteFinding = {
  id: string;
  label: string;
  observation: string;
};

export type LeadWebsiteSummary = {
  findings: WebsiteFinding[];
  website_detail: string;
};

export type LeadEvaluation = {
  status: "queued" | "running" | "completed" | "failed" | "dead_letter" | "canceled";
  error?: string | null;
  review: {
    verdict: "qualified" | "medium_fit" | "not_qualified" | "insufficient_evidence";
    reason: string;
    model?: string | null;
    checked_at: string;
    evidence: {
      key: string;
      value: string | number | boolean;
      provider: string;
      source_url: string | null;
      observed_at: string;
    }[];
    rubric_version?: string;
    verdict_stale?: boolean;
    assessment?: {
      website_state: "missing" | "findings" | "no_findings" | "unchecked" | "unverified";
      website_detail: string;
    };
    findings: WebsiteFinding[];
  } | null;
};

export type LeadEvidence = {
  label: EvidenceKind | "category";
  why: string;
  source_url?: string | null;
  observed_at?: string | null;
  event_date?: string | null;
  kinds?: string[];
};
export type DiscoveryResult = {
  google_place_id?: string | null;
  business_details_unavailable?: boolean;
  evidence?: LeadEvidence | null;
  lead_match?: LeadMatchEvidence[] | null;
  buyer_match?: Array<{
    label: string;
    status: "verified" | "contradicted" | "unknown";
    value: string | number | boolean | null;
    source: string | null;
    source_url: string | null;
    evidence_needed: string;
    key?: string | null;
    /** What the finding was read from: "Website", "Domain registration", a public list's name. */
    source_label?: string | null;
  }> | null;
  /** The source that discovered the business; none when a search matched one ScoutLead already had. */
  found_in?: string | null;
  /** Public lists the business is on: evidence of fit, not where it was found. */
  also_listed_in?: Array<{ label: string; url?: string | null }>;
  outreach_stage?: OutreachStage | null;
  next_follow_up_at?: string | null;
  last_touch_at?: string | null;
  last_touch_channel?: LeadOutcomeChannel | null;
  demo_visited?: boolean;
  id: string;
  campaign_id: string;
  territory_id?: string | null;
  product_id: string;
  business_id?: string | null;
  audience_result_id?: string | null;
  outreach_lead_id?: string | null;
  contact_id?: string | null;
  company_name: string;
  website_url?: string;
  contact_email?: string;
  contact_phone?: string | null;
  google_rating?: number | null;
  google_review_count?: number | null;
  geography?: string;
  description?: string;
  source: string;
  raw_sources?: Array<Record<string, unknown>>;
  status: string;
  review_status?: LeadReviewStatus;
  review_note?: string | null;
  reviewed_at?: string | null;
  shortlisted_at?: string | null;
  contact_policy_status?: ContactPolicyStatus;
  contact_policy_reason?: string | null;
  contact_policy_checked_at?: string | null;
  last_contacted_at?: string | null;
  latest_outcome?: string | null;
  latest_outcome_at?: string | null;
  approach?: {
    best_channel: "email" | "phone" | "contact_form" | "visit" | "none";
    channel_reason: string;
    opener?: string | null;
    talk_track?: string[];
    evidence_refs?: string[];
    generated_at?: string | null;
  } | null;
  outcome_adjustment?: number;
  rank_score?: number | null;
  verification_status?: ContactVerificationStatus;
  verification_provider?: string | null;
  verification_checked_at?: string | null;
  verification_reason?: string | null;
  verification_score?: number | null;
  verification_details?: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  research?: {
    summary: string;
    business_type?: string;
    geography?: string | null;
    website_url?: string | null;
    signals: string[];
    pain_indicators: string[];
    disqualifiers?: string[];
    sources?: string[];
    contact_email?: string;
    contact_name?: string;
    confidence: number;
  };
  qualification?: {
    qualified: boolean;
    fit_status?: AgentFitStatus | null;
    score: number;
    score_breakdown?: {
      fit_score: number;
      reachability_score: number;
      source_quality_score: number;
      scoring_notes?: string[];
    } | null;
    rationale: string;
    positive_signals?: string[];
    signal_tags?: string[];
    missing_evidence?: string[];
    risks?: string[];
    recommended_next_step?: string;
    criteria?: Array<{
      criterion_id: string;
      label: string;
      score: number;
      evidence: string[];
      missing_evidence: string[];
    }>;
  };
};

export type Territory = {
  id: string;
  workspace_id: string;
  product_id: string;
  folder_id?: string | null;
  niche_id: string;
  niche_label?: string | null;
  market_key: string;
  city: string;
  place_label?: string | null;
  place_provider?: string | null;
  place_external_id?: string | null;
  country_code?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  radius_km: number;
  locations?: Array<{
    id: string;
    city: string;
    label: string;
    provider: string;
    external_id?: string | null;
    country_code?: string | null;
    region_code?: string | null;
    region_name?: string | null;
    latitude: number;
    longitude: number;
  }>;
  customer_kind: ProfileCustomerKind;
  min_google_rating?: number | null;
  max_google_rating?: number | null;
  min_review_count?: number | null;
  max_review_count?: number | null;
  service_keys: string[];
  attribute_workflow?: AttributeLeadWorkflow | null;
  signal_keys: string[];
  exclusion_keys: string[];
  label: string;
  status: "active" | "paused" | "archived";
  cadence: "weekly";
  refill_policy: "manual" | "when_depleted" | "weekly" | "biweekly" | "monthly";
  criteria_version: number;
  batch_size: number;
  min_fit: "good_fit" | "maybe";
  search_prompt?: string | null;
  search_contract: Record<string, unknown> & { attribute_workflow?: AttributeLeadWorkflow; draft_context?: SearchDraftIntent };
  evidence_max_age_days: number;
  criteria_hash: string;
  next_run_at?: string | null;
  last_run_at?: string | null;
  last_batch_count: number;
  unreviewed_batch_count: number;
  positive_outcome_rate: number;
  created_at: string;
  updated_at: string;
};

export type AudiencePerformance = {
  audience_id: string;
  product_id: string;
  label: string;
  niche_label?: string | null;
  place_label: string;
  radius_km: number;
  location_count?: number;
  state: string;
  lead_count: number;
  shortlisted_count: number;
  contacted_count: number;
  shortlist_rate: number;
  contact_rate: number;
  latest_run_at?: string | null;
};

export type WorkspaceLeadCounts = {
  leads: number;
  shortlisted: number;
  contacted: number;
  dismissed: number;
  all: number;
};

export type RunPerformance = {
  run_id: string;
  product_id: string;
  label: string;
  group_label: string;
  places: string[];
  state: "running" | "completed" | "no_matches" | "failed" | "stopped";
  lead_count: number;
  shortlisted_count: number;
  contacted_count: number;
  shortlist_rate: number;
  contact_rate: number;
  latest_run_at?: string | null;
};

export type WorkspaceAudienceOverview = {
  counts: WorkspaceLeadCounts;
  counts_by_product?: Record<string, WorkspaceLeadCounts>;
  audiences: AudiencePerformance[];
  runs?: RunPerformance[];
};

export type WorkspaceLeadPage = {
  follow_ups_due?: number;
  evaluations?: Record<string, LeadWebsiteSummary>;
  items: DiscoveryResult[];
  total: number;
  limit: number;
  offset: number;
  counts: WorkspaceLeadCounts;
};

export type ProfileCustomerKind = "residential" | "commercial" | "both";
export type ProfileSignal = string;
export type ProfileExclusion = "closed" | "chains" | "franchises" | "directories" | "agencies";

export type ProfileOptions = {
  business_types: Array<{
    id: string;
    key: string;
    label: string;
    category?: string | null;
  }>;
  services: Array<{
    key: string;
    label: string;
    description?: string | null;
    status: "draft" | "active" | "inactive";
    enabled: boolean;
    signals: Array<{
      key: string;
      label: string;
      weight: number;
    }>;
  }>;
  opportunity_signals: Array<{
    key: string;
    label: string;
    category: string;
  }>;
  radius_presets: number[];
  radius_min: number;
  radius_max: number;
  batch_size_presets: number[];
  batch_size_min: number;
  batch_size_max: number;
};

export type TradeCatalogItem = {
  id: string;
  key: string;
  label: string;
  category?: string | null;
  active: boolean;
  display_order: number;
};

export type PlaceOption = {
  label: string;
  provider: string;
  external_id?: string | null;
  country_code?: string | null;
  latitude: number;
  longitude: number;
};

export type LocationCountry = { code: string; name: string };
export type LocationRegion = { code: string; name: string };
export type LocationCity = {
  id: string;
  name: string;
  label: string;
  country_code: string;
  region_code?: string | null;
  region_name?: string | null;
  latitude: number;
  longitude: number;
  population: number;
};

export type ProfileFactChange = {
  id: string;
  business_id: string;
  business_name: string;
  fact_key: string;
  signal_key?: string | null;
  kind: "entered" | "exited" | "updated";
  previous_value?: string | number | boolean | null;
  current_value: string | number | boolean;
  previous_confidence?: number | null;
  current_confidence: number;
  changed_at: string;
};

export type ProfileCreateInput = {
  product_id: string;
  folder_id?: string | null;
  name?: string;
  niche_id: string;
  customer_kind: ProfileCustomerKind;
  min_google_rating?: number | null;
  max_google_rating?: number | null;
  min_review_count?: number | null;
  max_review_count?: number | null;
  market?: {
    place_label: string;
    place_provider: string;
    place_external_id?: string | null;
    country_code?: string | null;
    latitude: number;
    longitude: number;
    radius_km: number;
  };
  markets?: Array<{
    city: string;
    place_label: string;
    place_provider: string;
    place_external_id?: string | null;
    country_code?: string | null;
    region_code?: string | null;
    region_name?: string | null;
    latitude: number;
    longitude: number;
    radius_km?: number;
  }>;
  services: string[];
  attribute_workflow?: AttributeLeadWorkflow | null;
  signals: ProfileSignal[];
  draft_context?: SearchDraftIntent;
  allow_partial?: boolean;
  exclude: ProfileExclusion[];
  limit: number;
  refill_policy: Territory["refill_policy"];
  exclude_already_delivered: true;
  clone_from_id?: string;
};

export type AudienceFolder = {
  id: string;
  workspace_id: string;
  product_id: string;
  niche_id?: string | null;
  name: string;
  sort_order: number;
  audience_count: number;
  created_at: string;
  updated_at: string;
};

export type QueueJob = {
  id: string;
  type: string;
  payload: Record<string, unknown>;
  status: "queued" | "running" | "completed" | "failed";
  attempts: number;
  max_attempts: number;
  run_after: string;
  last_error?: string | null;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type ProfileQueued = {
  audience: Territory;
  audience_run_id: string;
  job?: QueueJob | null;
  batch?: ProfileBatch | null;
};

export type ProfileBatch = {
  audience: Territory;
  audience_run_id?: string | null;
  outreach_campaign_id?: string | null;
  leads: DiscoveryResult[];
  state: "setup" | "scoring" | "retrying" | "ready" | "empty" | "partial" | "failed";
  requested_count: number;
  result_count: number;
  remaining_count: number;
  page_size?: number;
  has_more?: boolean;
  next_cursor?: number | null;
  location_count?: number;
  locations_completed?: number;
  failure_class?: "rate_limit" | "quota" | "other" | null;
  retry_at?: string | null;
};

export type OutreachEvidence = {
  signal_key: string;
  label: string;
  statement: string;
  value?: boolean | number | string | null;
};

export type OutreachChannel = "message" | "call" | "form" | "email";

export type OutreachCallBranch = {
  key: string;
  label: string;
  acknowledgement: string;
  question?: string | null;
  value_hypothesis?: string | null;
  next_step?: string | null;
  terminal: boolean;
};

export type OutreachReplyPath = OutreachCallBranch & {
  keywords: string[];
  channel_replies: Partial<Record<OutreachChannel, string>>;
};

export type OutreachStrategy = {
  strategy_id: string;
  strategy_version: number;
  playbook_id: string;
  playbook_version: number;
  service_key: string;
  primary_signal_key: string;
  primary_signal_value?: boolean | number | string | null;
  goal: string;
  evidence_statement: string;
  observation: string;
  uncertainty_clause?: string | null;
  customer_consequence: string;
  permission: string;
  discovery_question: string;
  seller_positioning: string;
  value_hypothesis: string;
  next_step: string;
  trade_key: string;
  customer_actions: string[];
  permitted_claims: string[];
  prohibited_claims: string[];
  selected_variant: string;
  selected_variants: Record<string, number>;
  experiment_id?: string | null;
  renderer_version: number;
  phrasing_provider: string;
  call_branches: OutreachCallBranch[];
  reply_paths: OutreachReplyPath[];
};

export type OutreachMessageTemplate = {
  business_strength: string;
  lead_reason: string;
  opportunity: string;
  proof_url?: string | null;
};

export type OutreachDraftChannel = "instagram" | "sms" | "email" | "call";

export type OutreachGenerationInput = {
  channels: OutreachDraftChannel[];
  review_notes?: string | null;
  personal_detail?: string | null;
  concept_url?: string | null;
  concept_features: string[];
  persuasion_style: "friendly_adviser" | "direct_specialist" | "curious_consultant" | "visual_demonstrator";
  structure_template_id?: string | null;
  message_structure?: string | null;
  example_message?: string | null;
};

export type OutreachTemplate = {
  id: string;
  name: string;
  structure: string;
  example?: string | null;
  created_at: string;
  updated_at: string;
};

export type FollowUpDraftChannel = "instagram" | "sms" | "email";

export type GeneratedOutreach = {
  proposal: {
    positive_detail: string;
    observed_opportunity: string;
    proposal_angle: string;
    proof_url?: string | null;
  };
  channels: {
    instagram?: { initial: string; follow_up?: string | null } | null;
    sms?: { initial: string; follow_up?: string | null } | null;
    email?: { subject: string; body: string; follow_up_subject?: string | null; follow_up_body?: string | null } | null;
    call?: { opener: string; talking_points: string[]; close: string } | null;
  };
  prompt_version: number;
};

export type OutreachPackageContent = {
  evidence_fingerprint: string;
  observation: string;
  evidence: OutreachEvidence[];
  message_template?: OutreachMessageTemplate | null;
  outreach_input: OutreachGenerationInput;
  generated_outreach?: GeneratedOutreach | null;
  message: { body: string };
  call?: {
    opener: string;
    observation: string;
    ask: string;
    permission?: string | null;
    discovery_question?: string | null;
    branches?: OutreachCallBranch[];
    selected_branch?: string | null;
  } | null;
  form?: { body: string } | null;
  email?: { subject: string; body: string } | null;
  strategy?: OutreachStrategy | null;
  reply_paths: OutreachReplyPath[];
};

export type OutreachPackage = {
  id: string;
  audience_result_id: string;
  business_id: string;
  business_name: string;
  website_url?: string | null;
  phone?: string | null;
  email?: string | null;
  contact_url?: string | null;
  channels: OutreachChannel[];
  content: OutreachPackageContent;
  provider: string;
  model?: string | null;
  usage: Record<string, unknown>;
  sent_channels?: Partial<Record<OutreachDraftChannel, string>>;
  created_at: string;
  updated_at: string;
};

export type OutreachResponseClassification = {
  category: string;
  label: string;
  confidence: number;
  source: "deterministic" | "anthropic" | "openai" | "remote" | "llm" | "fallback";
  suggested_reply?: string | null;
  path?: OutreachReplyPath | null;
};

export type OutreachAnalytics = {
  total_events: number;
  by_event: Record<string, number>;
  by_channel: Record<string, number>;
  by_variant: Record<string, number>;
};

export type AdminOutreachPlaybook = {
  id?: string | null;
  service_key: string;
  version: number;
  status: "default" | "draft" | "active" | "inactive";
  definition: Record<string, unknown>;
  updated_at?: string | null;
};

export type TerritoryResolution = {
  product_id: string;
  request: string;
  niche_id?: string | null;
  niche_slug: string;
  niche_label: string;
  niche_category: string;
  market_key: string;
  market_label: string;
  confidence: number;
  existing_niche: boolean;
  requires_confirmation: boolean;
};

export type TerritoryWeekMetrics = {
  week_start: string;
  delivered: number;
  contacted: number;
  replied: number;
  positive_reply_rate: number;
  meetings: number;
  won: number;
  not_a_fit_rate: number;
  data_quality_issue_rate: number;
  outcome_coverage: number;
};

export type TerritoryMetrics = {
  territory_id: string;
  weeks: number;
  totals: TerritoryWeekMetrics;
  by_week: TerritoryWeekMetrics[];
};

export type LeadOutcomeValue =
  | "contacted"
  | "no_answer"
  | "voicemail"
  | "message_sent"
  | "reached"
  | "no_response"
  | "replied_positive"
  | "replied_negative"
  | "replied"
  | "meeting_booked"
  | "won"
  | "not_a_fit"
  | "wrong_contact"
  | "business_closed"
  | "bounced"
  | "unsubscribed"
  | "lost"
  | "reminder"
  | "demo_visit"
  | "auto_reply"
  | "sms_opt_out"
  | "sms_status"
  | "awaiting_reply"
  | "draft_saved";

export type LeadOutcomeChannel =
  | "email"
  | "phone"
  | "text"
  | "instagram"
  | "visit"
  | "contact_form"
  | "other";

export type ContactedDraftChannel = Exclude<LeadOutcomeChannel, "other">;
export type ContactedDraftContent = { subject?: string | null; body: string };

export type LeadOutcomeRecord = {
  id: string;
  workspace_id: string;
  product_id: string;
  lead_id: string;
  business_id?: string | null;
  territory_id?: string | null;
  niche_id?: string | null;
  market_key?: string | null;
  outcome: LeadOutcomeValue;
  channel: LeadOutcomeChannel;
  source: string;
  note?: string | null;
  occurred_at: string;
  follow_up_at?: string | null;
  recorded_by?: string | null;
  created_at: string;
  updated_at: string;
  details?: TouchDetails | null;
};

export type TouchDetails = {
  sender?: string;
  recipient?: string;
  subject?: string;
  body?: string;
  demo_url?: string;
  reason?: string;
  reminder_action?: string;
  visit_class?: string;
  duration_seconds?: number;
  touch_token?: string;
  sms_status?: SmsStatus;
};

export type SmsStatus = "submitting" | "unknown" | "queued" | "sent" | "delivered" | "failed";

export type TouchInput = {
  outcome: LeadOutcomeValue;
  channel: LeadOutcomeChannel;
  occurred_at?: string;
  note?: string;
  details?: TouchDetails;
  event_key?: string;
  mark_contacted?: boolean;
  close_lead?: boolean;
  backfill?: boolean;
};

export type OutreachStage = "awaiting_reply" | "replied" | "call_booked" | "won" | "lost" | "no_reply"
  // Derived by the API for contacted leads without a logged message, voicemail or conversation.
  | "not_reached" | "details_missing";
export type FollowUpInput = { action: "schedule" | "done" | "snooze" | "skip"; reminder_id?: string; date?: string; channel?: LeadOutcomeChannel };
export type OutreachStatus = {
  stage: OutreachStage;
  reminder: { id: string; due_at: string; channel: LeadOutcomeChannel } | null;
  suggestion: { date: string; channel: LeadOutcomeChannel; step: number } | null;
  timeline: LeadOutcomeRecord[];
};

export type ContactedFilters = { due?: boolean; stage?: OutreachStage | ""; sortDue?: boolean };
/** What one public list gave a Find leads run. */
export type PublicListSummary = {
  name: string;
  url: string;
  status: "read" | "reused" | "dead" | "empty" | "failed" | string;
  rows: number;
  matched: number;
  to_check: Array<{ business_id: string; business_name?: string | null; listed_name?: string | null }>;
};

export type DiscoveryCandidate = {
  id: string;
  campaign_id: string;
  product_id: string;
  lead_id?: string | null;
  query: string;
  title: string;
  url?: string | null;
  snippet?: string | null;
  geography?: string | null;
  contact_email?: string | null;
  source: string;
  raw: Record<string, unknown>;
  candidate_type:
    | "target_business"
    | "competitor"
    | "vendor"
    | "directory"
    | "content"
    | "salary"
    | "job"
    | "social"
    | "irrelevant"
    | "unknown";
  confidence: number;
  rejection_reason?: string | null;
  promoted_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type Message = {
  id: string;
  campaign_id: string;
  lead_id: string;
  product_id: string;
  outreach_package_id?: string | null;
  channel: string;
  subject?: string;
  body: string;
  personalization_notes: string[];
  approach_tag: string;
  status: string;
  approval?: Record<string, unknown> | null;
  sent_at?: string | null;
  provider_message_id?: string | null;
  failure_reason?: string | null;
  created_at: string;
  updated_at: string;
};

export type CampaignOutreachAudience = "selected" | "ready_contacts" | "ready_shortlist";

export type CampaignOutreachDraftInput = {
  audience?: CampaignOutreachAudience;
  lead_ids?: string[];
  subject: string;
  body: string;
  approach_tag?: string;
};

export type CampaignMessageApprovalInput = {
  message_ids?: string[];
  approved_by: string;
  notes?: string | null;
};

export type CampaignMessageSendInput = {
  message_ids?: string[];
};

export type CampaignMessageSkip = {
  lead_id?: string | null;
  message_id?: string | null;
  company_name?: string | null;
  reason: string;
};

export type CampaignMessageBatchResult = {
  messages: Message[];
  skipped: CampaignMessageSkip[];
  created_count: number;
  reused_count: number;
  approved_count: number;
  sent_count: number;
  failed_count: number;
};

export type WebhookDelivery = {
  id: string;
  product_id: string;
  campaign_id: string;
  event: string;
  url: string;
  status: "success" | "failed";
  request_payload: Record<string, unknown>;
  response_status?: number | null;
  response_body?: string | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
};

export type Metrics = {
  goal_type: "learn" | "sell";
  north_star_metric: string;
  north_star_value: number;
  lead_count: number;
  researched_lead_count: number;
  reachable_lead_count: number;
  verified_lead_count: number;
  qualified_lead_count: number;
  good_fit_lead_count: number;
  shortlisted_lead_count: number;
  average_lead_score: number;
  drafted_message_count: number;
  pending_approval_count: number;
  approved_message_count: number;
  sent_count: number;
  response_count: number;
  response_rate: number;
  interview_request_count: number;
  interview_rate: number;
  trial_interest_count: number;
  approach_performance: Array<{
    approach_tag: string;
    sent: number;
    replies: number;
    positive_replies: number;
    response_rate: number;
    positive_response_rate: number;
  }>;
};

export type RunPipelineEvent = {
  id: string;
  campaign_id: string;
  segment_id?: string | null;
  job_id?: string | null;
  stage: string;
  event_type: string;
  status: string;
  provider_id?: string | null;
  business_id?: string | null;
  lead_id?: string | null;
  item_key?: string | null;
  request_payload?: Record<string, unknown> | null;
  response_payload?: Record<string, unknown> | null;
  reason?: string | null;
  created_at: string;
  updated_at: string;
};

export type SourceItemDecision = {
  id: string;
  source_item_id: string;
  stage: "relevance" | "identity" | "opportunity" | "eligibility";
  decision: "accepted" | "rejected" | "needs_review" | "duplicate" | "resolved" | "audited" | "eligible" | "excluded" | "failed";
  reason?: string | null;
  confidence?: number | null;
  details: Record<string, unknown>;
  actor_type: string;
  actor_id?: string | null;
  created_at: string;
  updated_at: string;
};

export type SourceItem = {
  id: string;
  segment_id: string;
  job_id?: string | null;
  provider_id: string;
  external_id?: string | null;
  query: string;
  source_url?: string | null;
  title?: string | null;
  raw_payload: Record<string, unknown>;
  fetched_at: string;
  content_hash: string;
  state: "fetched" | "needs_review" | "relevant" | "resolution_queued" | "rejected" | "audit_pending" | "audited" | "eligible" | "excluded" | "failed";
  business_id?: string | null;
  last_error?: string | null;
  decisions: SourceItemDecision[];
  created_at: string;
  updated_at: string;
};

export type RunSourceDiagnostic = {
  key: string;
  provider_id: string;
  query: string;
  quota: number;
  status: string;
  fetched_count: number;
  accepted_count?: number | null;
  rejected_count?: number | null;
  written_count: number;
  final_count: number;
  failure?: string | null;
  request: Record<string, unknown>;
  state: Record<string, unknown>;
  exact_decisions: boolean;
};

export type RunJobDiagnostic = {
  id: string;
  type: string;
  status: string;
  attempts: number;
  max_attempts: number;
  payload: Record<string, unknown>;
  last_error?: string | null;
  run_after: string;
  completed_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type RunDiagnostics = {
  run_id: string;
  run_name: string;
  run_status: string;
  run_stage: string;
  created_at: string;
  updated_at: string;
  retention: "exact" | "aggregate_only";
  request: Record<string, unknown>;
  segment?: Record<string, unknown> | null;
  summary: {
    requested?: number | null;
    existing_matches?: number | null;
    fetched?: number | null;
    accepted?: number | null;
    rejected?: number | null;
    failed_sources?: number | null;
    final?: number | null;
  };
  sources: RunSourceDiagnostic[];
  jobs: RunJobDiagnostic[];
  events: RunPipelineEvent[];
  final_results: DiscoveryResult[];
  caveats: string[];
};

export type DiscoverySnapshot = {
  run?: DiscoveryRun;
  sourceConfigs: DiscoveryRunSource[];
  results: DiscoveryResult[];
  discoveryCandidates: DiscoveryCandidate[];
  messages: Message[];
  metrics?: Metrics;
};

export type ApiHealth = {
  status: string;
  service: string;
};

export type AdminOverview = {
  total: number;
  active: number;
  quarantined: number;
  archived: number;
  fully_validated: number;
  needs_attention: number;
  incomplete: number;
  searchable: number;
  trade_groups: Array<{
    slug: string;
    label: string;
    count: number;
  }>;
  match_attributes?: Array<{
    key: string;
    label: string;
    category: string;
  }>;
};

export type AdminLeadOpportunity = {
  key: string;
  label: string;
  state: "gap" | "healthy" | "review" | "verified" | "no_gap" | "not_evaluated";
  reason: string;
  value: unknown;
  evidence_confidence?: number | null;
  source_evidence_id?: string | null;
  observed_at?: string | null;
};

export type AdminLeadAssessment = {
  lead_state: "candidate" | "healthy" | "excluded" | "qualified" | "human_review" | "needs_review" | "no_opportunity" | "not_evaluated";
  eligibility: {
    state: "target" | "estimated" | "needs_review" | "excluded";
    checks: Array<{
      key: string;
      label: string;
      state: "passed" | "failed" | "unknown";
      required: boolean;
      reason: string;
    }>;
    reasons: string[];
  };
  opportunities: AdminLeadOpportunity[];
  opportunity_groups: Array<{
    key: string;
    label: string;
    state: "gap" | "healthy" | "review" | "verified" | "no_gap" | "not_evaluated";
    reasons: string[];
    attributes: AdminLeadOpportunity[];
    // A group reads "verified" the moment one member check fails; these
    // fields disclose how much of the group was actually evaluated so a
    // single failed check isn't mistaken for a comprehensive verdict.
    evaluated_count?: number;
    total_count?: number;
    review_reasons?: string[];
    last_evaluated_at?: string | null;
  }>;
  selected_opportunity?: {
    key: string;
    label: string;
    state: "gap" | "healthy" | "review" | "verified" | "no_gap" | "not_evaluated";
    reason: string;
    value: unknown;
    evidence_confidence?: number | null;
    source_evidence_id?: string | null;
  } | null;
  verified_opportunity_count: number;
  evidence_coverage: {
    state: "complete" | "partial" | "missing";
    evaluated: number;
    required: number;
    missing: string[];
  };
};

export type AdminBusinessSummary = {
  id: string;
  display_name: string;
  status: string;
  validation_state: "passed" | "attention" | "incomplete";
  evaluation_state?: "validated" | "not_evaluated" | "not_validated" | "not_valid";
  match_state?: "matched" | "not_evaluated" | "not_validated" | "does_not_match" | "not_qualified" | "not_scoped";
  lead_assessment: AdminLeadAssessment;
  eligibility_state: "target" | "estimated" | "needs_review" | "excluded";
  evidence_coverage_state: "complete" | "partial" | "missing";
  verified_opportunity_count: number;
  website_url?: string | null;
  domain?: string | null;
  phone?: string | null;
  address?: string | null;
  geography?: string | null;
  market_key?: string | null;
  niche_slug?: string | null;
  niche_label?: string | null;
  first_seen_at: string;
  last_seen_at: string;
};

export type AdminRejectionState = "not_qualified" | "medium_fit" | "insufficient_evidence" | "dismissed" | "closed";

export type AdminRejection = {
  id: string;
  business_id: string | null;
  business_name: string;
  market: string | null;
  website_url: string | null;
  address: string | null;
  phone: string | null;
  google_places: {
    name: string | null;
    address: string | null;
    phone: string | null;
    website_url: string | null;
    maps_url: string | null;
    business_status: string | null;
    rating: number | null;
    review_count: number | null;
    categories: string[];
    observed_at: string;
  } | null;
  workspace: string | null;
  website_findings: WebsiteFinding[];
  state: AdminRejectionState;
  reason: string | null;
  review_count: number | null;
  minimum_reviews: number | null;
  decided_at: string;
  current: boolean;
};

export type AdminWorkerFailure = Pick<QueueJob, "id" | "type" | "status" | "attempts" | "last_error" | "updated_at">;

export type AdminBusinessDetail = AdminBusinessSummary & {
  website_findings: WebsiteFinding[];
  normalized_name: string;
  latitude?: number | null;
  longitude?: number | null;
  customer_kind: string;
  is_chain?: boolean | null;
  is_franchise?: boolean | null;
  is_directory?: boolean | null;
  is_agency?: boolean | null;
  memberships: Array<Record<string, unknown>>;
  attributes: Array<Record<string, unknown>>;
  signals: AdminBusinessSignal[];
  sources: Array<Record<string, unknown>>;
  contacts: Array<{
    id: string;
    name?: string | null;
    role?: string | null;
    email?: string | null;
    phone?: string | null;
    verification_status: string;
    verification_provider?: string | null;
    verification_checked_at?: string | null;
    verification_reason?: string | null;
    first_seen_at: string;
    last_seen_at: string;
  }>;
  audit: Array<Record<string, unknown>>;
  delete_dependencies: Record<string, number>;
};

export type AdminBusinessSignal = {
  definition_id: string;
  key: string;
  label: string;
  category: string;
  value_type: "boolean" | "number" | "text";
  unit?: string | null;
  status: "current" | "stale" | "missing";
  value: unknown;
  confidence?: number | null;
  quality_state?: string | null;
  observed_at?: string | null;
  expires_at?: string | null;
};

export type AdminAttributeLineageSignal = {
  definition_id: string;
  key: string;
  label: string;
  category: string;
  status: string;
  opportunity_direction: string;
  matches_opportunity_value: boolean;
  eligible_for_matching: boolean;
};

export type AdminAttributeLineageValue = {
  id: string;
  key: string;
  value: unknown;
  value_type: string;
  evidence_confidence?: number | null;
  confidence: number;
  resolution_state: string;
  evidence_state: string;
  observed_at: string;
  expires_at?: string | null;
  source_evidence_id?: string | null;
  supporting_evidence_ids: string[];
  signal?: AdminAttributeLineageSignal | null;
};

export type AdminAttributeDefinition = {
  key: string;
  label: string;
  category: string;
  category_label: string;
  category_sort_order: number;
  sort_order: number;
  value_type: string;
  status: string;
};

export type AdminEvidenceRecord = {
  id: string;
  source: string;
  external_id?: string | null;
  query_signature?: string | null;
  content_hash: string;
  source_url?: string | null;
  payload: Record<string, unknown>;
  observed_at: string;
};

export type AdminAttributeLineage = {
  business_id: string;
  attribute_definitions: AdminAttributeDefinition[];
  attributes: AdminAttributeLineageValue[];
  evidence_records: AdminEvidenceRecord[];
};

export type AdminBusinessPage = {
  items: AdminBusinessSummary[];
  total: number;
  page: number;
  page_size: number;
  match_state_counts: Record<"matched" | "not_evaluated" | "not_validated" | "does_not_match" | "not_qualified", number>;
  evaluation_state_counts?: Record<"validated" | "not_evaluated" | "not_validated" | "not_valid", number>;
  eligibility_state_counts?: Record<"target" | "estimated" | "needs_review" | "excluded", number>;
};

export type AdminDataSegment = {
  id: string;
  niche_slug: string;
  niche_label: string;
  market_key: string;
  market_label: string;
  status: string;
  source_count: number;
  target_business_count: number;
};

export type AdminDataJobSample = {
  id: string;
  provider: string;
  state: string;
  title?: string | null;
  source_url?: string | null;
  external_id?: string | null;
  business_id?: string | null;
  fetched_at: string;
  address?: string | null;
  phone?: string | null;
  website?: string | null;
};

export type AdminDataJob = {
  id: string;
  segment_id: string;
  segment_label: string;
  processing_mode: "automatic" | "review_first";
  status: string;
  review_state: string;
  reason?: string | null;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  source_job_counts: Record<string, number>;
  source_counts: Record<string, number>;
  state_counts: Record<string, number>;
  total_items: number;
  pending_review: number;
  processing: number;
  validated: number;
  needs_attention: number;
  businesses_created: number;
  completeness: Record<string, number>;
  errors: string[];
  source_items?: AdminDataJobSample[];
  source_items_truncated?: boolean;
};

export type AdminSignalDefinition = {
  id: string;
  key: string;
  label: string;
  description?: string | null;
  value_type: "boolean" | "number" | "text";
  category: string;
  unit?: string | null;
  status: "draft" | "active" | "inactive";
  collector_key?: string | null;
  extractor_key?: string | null;
  freshness_days: number;
  opportunity_direction: string;
  config: Record<string, unknown>;
  version: number;
  created_at: string;
  updated_at: string;
  collection_jobs?: Array<{
    id: string;
    status: string;
    business_count: number;
    batch_number: number;
  }>;
};

export type AdminSignalDefinitionInput = {
  key: string;
  label: string;
  description?: string;
  value_type: "boolean" | "number" | "text";
  category: string;
  unit?: string;
  collector_key?: string;
  extractor_key?: string;
  freshness_days: number;
  opportunity_direction: string;
  config: Record<string, unknown>;
  reason: string;
};
export type BillingStatus = {
  configured: boolean;
  test_mode: boolean;
  subscription_status: string | null;
  cancel_at_period_end: boolean;
};

// Find leads: a product's search, owned by code (see agent/search_specs).
export type SpecChannel = "local" | "web" | "other";
export type SpecSignalMode = "required" | "preferred" | "excluded";
export type SpecAudience = {
  id: string; label: string; keywords: string; channel: SpecChannel; selected: boolean;
  why?: string; strength?: number | null;
};
export type SpecPlace = { kind: "city" | "region"; id: string; label: string };
export type SpecSignal = {
  id: string;
  label: string;
  mode: SpecSignalMode;
  attribute_key?: string | null;
  operator?: string | null;
  value?: string | number | boolean | string[] | null;
  evidence_needed: string;
  enabled: boolean;
  /** How directly it shows the need, 1 to 5, as the AI rated it. */
  strength?: number | null;
};
export type EvidenceKind = "need" | "trigger" | "fit_fact";
export type SpecPublicSource = {
  id: string;
  name: string;
  url: string;
  shows: string;
  filter: string;
  enabled: boolean;
  strength?: number | null;
};
export type SearchSpec = {
  audiences: SpecAudience[];
  country_code: "CA" | "US" | null;
  places: SpecPlace[];
  signals: SpecSignal[];
  limit: number;
  evidence_main?: EvidenceKind | null;
  evidence_second?: EvidenceKind | null;
  sources?: SpecPublicSource[];
};
export type SpecIssue = {
  field: "audiences" | "country" | "places" | "signals" | "limit" | "sources";
  code: string;
  message: string;
  target_id?: string | null;
};
export type SpecCheck = {
  runnable: boolean;
  issues: SpecIssue[];
  searches: { source_id: string; source_label: string; audience_id: string; query: string; place?: string | null; term?: string }[];
  signals: { id: string; verifiable: boolean; read_from_website?: boolean; unavailable_reason?: string | null }[];
};
export type BuyerSuggestions = {
  summary: string;
  buyer_types: { label: string; keywords: string; channel: SpecChannel; why: string; reach: "good" | "weak" | "none"; sources: string[]; strength?: number | null }[];
  signals: SpecSignal[];
  missing_sources: { label: string; why: string }[];
  country_code: "CA" | "US" | null;
  evidence_main?: EvidenceKind | null;
  evidence_second?: EvidenceKind | null;
  public_sources?: SpecPublicSource[];
};
export type SpecRun = {
  id: string;
  name: string;
  status: "running" | "completed" | "no_matches" | "failed" | "stopped";
  created_at: string;
  found: number;
  checked: number;
  matched: number;
  places: string[];
};
export type SearchSpecView = {
  product_id: string;
  version: number;
  spec: SearchSpec;
  check: SpecCheck;
  suggestions_status: "none" | "pending" | "ready" | "failed";
  suggestions: BuyerSuggestions | null;
  suggestions_error: string | null;
  refine_reply: string | null;
  refine_pending: boolean;
  refine_error: string | null;
  runs: SpecRun[];
  source_notices?: string[];
  paused_sources?: string[];
};

/** One lead source as the admin Sources page shows it. */
export type AdminSourceStatus =
  | "working" | "cap" | "bad_key" | "out_of_credits" | "rate_limited" | "provider_down"
  | "not_configured" | "failing" | "not_set_up" | "idle";

export type AdminSourceCounts = { ok: number; failed: number };

export type AdminSource = {
  id: string;
  label: string;
  detail: string;
  enabled: boolean;
  status: AdminSourceStatus;
  status_label: string;
  advice: string;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_error: string | null;
  last_day: AdminSourceCounts;
  last_week: { searches: AdminSourceCounts; background: AdminSourceCounts };
  billing: { label: string; url: string } | null;
  usage: {
    used_today: number;
    daily_limit: number;
    used_month: number;
    monthly_limit: number;
    resets_at: string;
  } | null;
};

export type AdminSourceHealth = { sources: AdminSource[]; checked_at: string };

/** One lead search as the admin Searches page shows it. */
export type AdminSearchRun = {
  id: string;
  name: string;
  product: string;
  workspace: string | null;
  status: "running" | "completed" | "no_matches" | "failed" | "stopped";
  created_at: string;
  completed_at: string | null;
  places: string[];
  found: number;
  reused: number;
  checked: number;
  matched: number;
  already_seen: number;
  limit: number;
  sources: Array<{ id: string; ok: number; failed: number; problem: string | null }>;
  problem: string | null;
};
