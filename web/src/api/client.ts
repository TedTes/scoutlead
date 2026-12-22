import type {
  AdminBusinessDetail,
  AdminAttributeLineage,
  AdminBusinessPage,
  AdminOverview,
  AdminRejection,
  AdminRejectionState,
  AdminWorkerFailure,
  AdminDataJob,
  AdminDataSegment,
  AdminSignalDefinition,
  AdminSignalDefinitionInput,
  ApiHealth,
  BillingStatus,
  DiscoveryRun,
  DiscoveryRunCreateInput,
  DiscoveryRunSource,
  DiscoveryCandidate,
  DiscoveryResult,
  OutreachPackage,
  OutreachChannel,
  OutreachResponseClassification,
  OutreachAnalytics,
  AdminOutreachPlaybook,
  RunDiagnostics,
  SourceItem,
  CampaignMessageApprovalInput,
  CampaignMessageBatchResult,
  CampaignMessageSendInput,
  CampaignOutreachDraftInput,
  LeadContactPolicyInput,
  LeadUpdateInput,
  Message,
  Metrics,
  Product,
  ProductDescriptionInput,
  ProductProfileInput,
  ProfileBatch,
  ProfileCreateInput,
  ProfileOptions,
  ProfileQueued,
  SourceRequestInput,
  SourceRequestRun,
  SourceProvider,
  GmailAuthorizationUrl,
  GmailConnectionStatus,
  GmailSavedDraft,
  WebhookDelivery,
  Territory,
  TerritoryMetrics,
  TerritoryResolution,
  LeadOutcomeChannel,
  LeadOutcomeRecord,
  LeadOutcomeValue,
  SenderProfile,
  QueueJob,
  AdminSearchRun,
  AdminSourceHealth,
} from "../types/domain";

type ApiOptions = {
  baseUrl: string;
  token?: string;
  getToken?: () => Promise<string | null>;
};

export class ApiClient {
  constructor(private options: ApiOptions) {}

  getProducts() {
    return this.request<Product[]>("/products");
  }

  getHealth() {
    return this.request<ApiHealth>("/health");
  }

  getAdminAccess() {
    return this.request<{ is_admin: boolean; email?: string | null }>("/admin/access");
  }

  getAdminOverview() {
    return this.request<AdminOverview>("/admin/businesses/overview");
  }

  getAdminRejections(search: string, state: AdminRejectionState | "", page: number) {
    const query = new URLSearchParams({ page: String(page) });
    if (search.trim()) query.set("q", search.trim());
    if (state) query.set("state", state);
    return this.request<{ items: AdminRejection[]; total: number; page: number; page_size: number }>(
      `/admin/businesses/rejected?${query}`,
    );
  }

  getAdminSources() {
    return this.request<AdminSourceHealth>("/admin/sources");
  }

  getAdminSearches() {
    return this.request<AdminSearchRun[]>("/admin/searches");
  }

  getAdminWorkerFailures() {
    return this.request<AdminWorkerFailure[]>("/admin/jobs/failures");
  }

  getAdminSmsSettings() {
    return this.request<{ sending_paused: boolean }>("/admin/sms-settings");
  }

  setAdminSmsPaused(paused: boolean) {
    return this.request<{ sending_paused: boolean }>("/admin/sms-settings", {
      method: "PUT", body: { sending_paused: paused },
    });
  }

  getAdminBusinesses(params: Record<string, string | number | undefined>) {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== "") query.set(key, String(value));
    });
    return this.request<AdminBusinessPage>(`/admin/businesses?${query.toString()}`);
  }

  getAdminBusiness(id: string, nicheSlug = "", marketKey = "") {
    const query = new URLSearchParams();
    if (nicheSlug) query.set("niche_slug", nicheSlug);
    if (marketKey) query.set("market_key", marketKey);
    const suffix = query.size ? `?${query.toString()}` : "";
    return this.request<AdminBusinessDetail>(`/admin/businesses/${id}${suffix}`);
  }

  getAdminBusinessAttributeLineage(id: string) {
    return this.request<AdminAttributeLineage>(`/admin/businesses/${id}/attribute-lineage`);
  }

  getAdminBusinessJson(id: string) {
    return this.request<Record<string, unknown>>(`/admin/businesses/${id}/json`);
  }

  captureAdminBusinessWebsite(id: string) {
    return this.request<QueueJob>(`/admin/businesses/${id}/website-capture`, {
      method: "POST",
    });
  }

  labelAdminBusinessWebsite(id: string, body: Record<string, unknown>) {
    return this.request<AdminBusinessDetail>(`/admin/businesses/${id}/website-assessment-label`, {
      method: "PUT",
      body,
    });
  }

  exportAdminBusinessesJson(businessIds: string[]) {
    return this.request<Record<string, unknown>>("/admin/businesses/export", {
      method: "POST",
      body: { business_ids: businessIds },
    });
  }

  createAdminBusiness(body: Record<string, unknown>) {
    return this.request<AdminBusinessDetail>("/admin/businesses", { method: "POST", body });
  }

  updateAdminBusiness(id: string, body: Record<string, unknown>) {
    return this.request<AdminBusinessDetail>(`/admin/businesses/${id}`, { method: "PATCH", body });
  }

  revalidateAdminBusiness(id: string, reason: string) {
    return this.request<AdminBusinessDetail>(`/admin/businesses/${id}/revalidate`, {
      method: "POST",
      body: { reason },
    });
  }

  getAdminBusinessDeleteDependencies(id: string) {
    return this.request<Record<string, number>>(`/admin/businesses/${id}/delete-dependencies`);
  }

  deleteAdminBusiness(id: string, confirmation: string, reason: string) {
    return this.request<void>(`/admin/businesses/${id}`, {
      method: "DELETE",
      body: { confirmation, reason },
    });
  }

  bulkDeleteAdminBusinesses(businessIds: string[], confirmation: string, reason: string) {
    return this.request<{ deleted_businesses: number }>("/admin/businesses/bulk-delete", {
      method: "POST",
      body: { business_ids: businessIds, confirmation, reason },
    });
  }

  getAdminDataSegments() {
    return this.request<AdminDataSegment[]>("/admin/data-jobs/segments");
  }

  getAdminDataJobs() {
    return this.request<AdminDataJob[]>("/admin/data-jobs");
  }

  getAdminDataJob(id: string) {
    return this.request<AdminDataJob>(`/admin/data-jobs/${id}`);
  }

  createAdminDataJob(body: { segment_id: string; processing_mode: "automatic" | "review_first"; reason: string }) {
    return this.request<AdminDataJob>("/admin/data-jobs", { method: "POST", body });
  }

  validateAdminDataJob(id: string, reason: string, sourceItemIds: string[] = []) {
    return this.request<AdminDataJob>(`/admin/data-jobs/${id}/validate`, {
      method: "POST",
      body: { reason, source_item_ids: sourceItemIds },
    });
  }

  discardAdminDataJob(id: string, reason: string) {
    return this.request<AdminDataJob>(`/admin/data-jobs/${id}/discard`, {
      method: "POST",
      body: { reason },
    });
  }

  cancelAdminDataJob(id: string, reason: string) {
    return this.request<AdminDataJob>(`/admin/data-jobs/${id}/cancel`, {
      method: "POST",
      body: { reason },
    });
  }

  retryAdminDataJob(id: string, reason: string) {
    return this.request<AdminDataJob>(`/admin/data-jobs/${id}/retry`, {
      method: "POST",
      body: { reason },
    });
  }

  getAdminSignals(status = "") {
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    return this.request<AdminSignalDefinition[]>(`/admin/signals${query}`);
  }

  createAdminSignal(body: AdminSignalDefinitionInput) {
    return this.request<AdminSignalDefinition>("/admin/signals", { method: "POST", body });
  }

  changeAdminSignalStatus(id: string, status: "draft" | "active" | "inactive", reason: string) {
    return this.request<AdminSignalDefinition>(`/admin/signals/${id}/status`, {
      method: "POST",
      body: { status, reason, scope: "all", batch_size: 25 },
    });
  }

  collectAdminSignal(id: string, reason: string, businessIds: string[] = []) {
    return this.request<{ signal: AdminSignalDefinition; collection_jobs: AdminSignalDefinition["collection_jobs"] }>(`/admin/signals/${id}/collect`, {
      method: "POST",
      body: {
        reason,
        scope: businessIds.length ? "selected" : "all",
        business_ids: businessIds,
        batch_size: 25,
      },
    });
  }

  collectActiveAdminSignals(reason: string) {
    return this.request<{ definition_count: number; job_count: number }>("/admin/signals/collect-active", {
      method: "POST",
      body: { reason, scope: "all", batch_size: 10 },
    });
  }

  validateAdminSignal(id: string, decision: "approve" | "reject", reason: string, businessIds: string[] = []) {
    return this.request<{ signal: AdminSignalDefinition; decision: string; affected_count: number; business_ids: string[] }>(`/admin/signals/${id}/validate`, {
      method: "POST",
      body: {
        decision,
        reason,
        scope: businessIds.length ? "selected" : "all",
        business_ids: businessIds,
      },
    });
  }

  createProduct(product: unknown) {
    return this.request<Product>("/products", { method: "POST", body: product });
  }

  getProductSignalSuggestions(productId: string, draftId?: string) {
    const query = draftId ? `?${new URLSearchParams({ draft_id: draftId })}` : "";
    return this.request<import("../types/domain").ProductSignalSuggestions>(`/products/${productId}/signal-suggestions${query}`);
  }

  requestProductSearchDraft(productId: string) {
    return this.request<import("../types/domain").ProductSignalSuggestions>(`/products/${productId}/signal-suggestions`, {
      method: "POST", body: {},
    });
  }

  getSearchSpec(productId: string) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec`);
  }

  saveSearchSpec(productId: string, baseVersion: number, spec: import("../types/domain").SearchSpec) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec`, {
      method: "PUT", body: { base_version: baseVersion, spec },
    });
  }

  refreshSearchSuggestions(productId: string) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec/suggestions`, {
      method: "POST", body: {},
    });
  }

  refineSearchSpec(productId: string, baseVersion: number, message: string) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec/refine`, {
      method: "POST", body: { base_version: baseVersion, message },
    });
  }

  restoreSearchSpec(productId: string, baseVersion: number, runId: string) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec/restore`, {
      method: "POST", body: { base_version: baseVersion, run_id: runId },
    });
  }

  runSearchSpec(productId: string, baseVersion: number, requestId: string) {
    return this.request<import("../types/domain").SearchSpecView>(`/products/${productId}/search-spec/runs`, {
      method: "POST", body: { base_version: baseVersion, request_id: requestId },
    });
  }

  getPreparedProductSearch(productId: string, versionId?: string, runId?: string) {
    const params = new URLSearchParams();
    if (versionId) params.set("version_id", versionId);
    if (runId) params.set("run_id", runId);
    const query = params.size ? `?${params}` : "";
    return this.request<import("../types/domain").PreparedProductSearch>(`/products/${productId}/search-plan${query}`);
  }

  getSearchChats(productId: string) {
    return this.request<import("../types/domain").SearchChatSummary[]>(`/products/${productId}/search-chats`);
  }

  getSearchChat(productId: string, chatId: string) {
    return this.request<import("../types/domain").SearchChat>(`/products/${productId}/search-chats/${chatId}`);
  }

  sendSearchChatMessage(productId: string, chatId: string, requestId: string, message?: string,
    search?: {
      version_id: string; scope: import("../types/domain").SearchScopeSelection; geography?: string; confirm_scope?: boolean;
    }) {
    return this.request<import("../types/domain").SearchChat>(`/products/${productId}/search-chats/${chatId}/messages`, {
      method: "POST", body: { request_id: requestId, message, ...search },
    });
  }

  saveSearchChatLocation(productId: string, location: string | null) {
    return this.request<{ location: string | null }>(`/products/${productId}/search-chat-preferences`, {
      method: "PUT", body: { location },
    });
  }

  saveSearchChatScope(productId: string, versionId: string, scope: import("../types/domain").SearchScopeSelection,
    location: string | null) {
    return this.request(`/products/${productId}/search-chat-preferences`, {
      method: "PUT", body: { version_id: versionId, scope, location },
    });
  }

  previewProductWebsite(sourceUrl: string) {
    return this.request<{ product_name: string; product_description: string }>("/products/website-preview", {
      method: "POST", body: { source_url: sourceUrl },
    });
  }

  prepareProductSearch(productId: string, prompt?: string, previousVersionId?: string) {
    return this.request<import("../types/domain").PreparedProductSearch>(`/products/${productId}/search-plan`, {
      method: "POST", body: prompt ? { prompt, previous_version_id: previousVersionId } : undefined,
    });
  }

  runPreparedProductSearch(productId: string, input: import("../types/domain").RunPreparedSearchInput) {
    return this.request<import("../types/domain").PreparedProductRun>(`/products/${productId}/searches`, { method: "POST", body: input });
  }

  createProductFromDescription(input: ProductDescriptionInput) {
    return this.request<Product>("/products/from-description", { method: "POST", body: input });
  }

  createProductFromProfile(input: ProductProfileInput) {
    return this.request<Product>("/products/from-profile", { method: "POST", body: input });
  }

  updateProduct(id: string, product: unknown) {
    return this.request<Product>(`/products/${id}`, { method: "PATCH", body: product });
  }

  getLeadMatchAttributes() {
    return this.request<import("../types/domain").LeadMatchAttribute[]>(
      "/products/lead-match-attributes",
    );
  }

  deleteProduct(id: string) {
    return this.request<void>(`/products/${id}`, { method: "DELETE" });
  }

  archiveProduct(id: string) {
    return this.request<Product>(`/products/${id}/archive`, { method: "POST" });
  }

  duplicateProduct(id: string, name: string) {
    return this.request<Product>(`/products/${id}/duplicate`, { method: "POST", body: { product_name: name } });
  }

  getGmailConnectionStatus(productId?: string) {
    return this.request<GmailConnectionStatus>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/status`);
  }

  getGmailAuthorizationUrl(productId?: string) {
    return this.request<GmailAuthorizationUrl>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/connect`);
  }

  connectGmailDrafts(productId?: string) {
    return this.request<GmailAuthorizationUrl>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/draft-connection`, { method: "POST" });
  }

  disconnectGmailDrafts(productId?: string) {
    return this.request<GmailConnectionStatus>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/draft-connection`, { method: "DELETE" });
  }

  syncGmail(productId?: string) {
    return this.request(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/sync`, { method: "POST" });
  }

  setGmailSyncPaused(paused: boolean, productId?: string) {
    return this.request<GmailConnectionStatus>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/sync`, {
      method: "PUT", body: { paused },
    });
  }

  linkGmailMessage(messageId: string, leadId: string, productId?: string) {
    return this.request<GmailConnectionStatus>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail/messages/${encodeURIComponent(messageId)}/link`, {
      method: "POST", body: { lead_id: leadId },
    });
  }

  getSenderProfile() {
    return this.request<SenderProfile>("/workspace/sender-profile");
  }

  updateSenderProfile(update: Partial<Omit<SenderProfile, "workspace_id" | "complete">>) {
    return this.request<SenderProfile>("/workspace/sender-profile", {
      method: "PATCH",
      body: update,
    });
  }

  disconnectGmail(productId?: string) {
    return this.request<GmailConnectionStatus>(`${productId ? `/products/${productId}` : "/workspace"}/email/gmail`, { method: "DELETE" });
  }

  getDiscoveryRuns() {
    return this.request<DiscoveryRun[]>("/discovery-runs");
  }

  getTerritories() {
    return this.request<Territory[]>("/audiences");
  }

  getAudienceFolders(productId: string) {
    return this.request<import("../types/domain").AudienceFolder[]>(
      `/audience-folders?product_id=${encodeURIComponent(productId)}`,
    );
  }

  createAudienceFolder(productId: string, name: string) {
    return this.request<import("../types/domain").AudienceFolder>("/audience-folders", {
      method: "POST",
      body: { product_id: productId, name },
    });
  }

  renameAudienceFolder(folderId: string, name: string) {
    return this.request<import("../types/domain").AudienceFolder>(`/audience-folders/${folderId}`, {
      method: "PATCH",
      body: { name },
    });
  }

  deleteAudienceFolder(folderId: string) {
    return this.request<void>(`/audience-folders/${folderId}`, { method: "DELETE" });
  }

  getAudiencePerformance(productId?: string) {
    const query = productId ? `?product_id=${encodeURIComponent(productId)}` : "";
    return this.request<import("../types/domain").AudiencePerformance[]>(
      `/audiences/summary${query}`,
    );
  }

  getWorkspaceOverview() {
    return this.request<import("../types/domain").WorkspaceAudienceOverview>(
      "/audiences/overview",
    );
  }

  getWorkspaceLeads(input: {
    view?: string;
    limit?: number;
    offset?: number;
    search?: string;
    contacted?: import("../types/domain").ContactedFilters;
    includeEvaluations?: boolean;
    productId?: string;
    createdAfter?: string;
    runId?: string;
  } = {}) {
    const params = new URLSearchParams();
    if (input.view) params.set("view", input.view);
    if (input.productId) params.set("product_id", input.productId);
    if (input.runId) params.set("run_id", input.runId);
    if (input.createdAfter) params.set("created_after", input.createdAfter);
    if (input.limit !== undefined) params.set("limit", String(input.limit));
    if (input.offset !== undefined) params.set("offset", String(input.offset));
    if (input.search?.trim()) params.set("search", input.search.trim());
    if (input.contacted?.due) params.set("follow_up", "true");
    if (input.contacted?.stage) params.set("outreach_stage", input.contacted.stage);
    if (input.contacted?.sortDue) params.set("sort_due", "true");
    if (input.includeEvaluations) params.set("include_evaluations", "true");
    const query = params.toString();
    return this.request<import("../types/domain").WorkspaceLeadPage>(
      `/leads${query ? `?${query}` : ""}`,
    );
  }

  getLeadEvaluationStatus(keys: string[]) {
    return this.request<Record<string, import("../types/domain").LeadEvaluation>>("/leads/evaluations/status", {
      method: "POST",
      body: { keys },
    });
  }

  async getAllWorkspaceLeads(input: { view: string; search?: string; productId?: string; contacted?: import("../types/domain").ContactedFilters }) {
    const leads = new Map<string, DiscoveryResult>();
    let offset = 0;
    while (true) {
      const page = await this.getWorkspaceLeads({ ...input, limit: 100, offset });
      for (const lead of page.items) leads.set(lead.id, lead);
      offset += page.limit;
      if (!page.items.length || offset >= page.total) return [...leads.values()];
    }
  }

  getProfileOptions() {
    return this.request<ProfileOptions>("/audiences/options");
  }

  createTrade(label: string) {
    return this.request<import("../types/domain").TradeCatalogItem>("/audiences/trades", {
      method: "POST",
      body: { label },
    });
  }

  updateTrade(id: string, update: { active: boolean }) {
    return this.request<import("../types/domain").TradeCatalogItem>(`/audiences/trades/${id}`, {
      method: "PATCH",
      body: update,
    });
  }

  createProfile(input: ProfileCreateInput) {
    return this.request<ProfileQueued>("/audiences", { method: "POST", body: input });
  }

  updateProfile(id: string, update: Partial<Territory>) {
    return this.request<Territory>(`/audiences/${id}`, { method: "PATCH", body: update });
  }

  searchPlaces(query: string) {
    return this.request<import("../types/domain").PlaceOption[]>(`/audiences/places?q=${encodeURIComponent(query)}`);
  }

  listLocationCountries() {
    return this.request<import("../types/domain").LocationCountry[]>("/audiences/location-catalog/countries");
  }

  listLocationRegions(countryCode: string) {
    return this.request<import("../types/domain").LocationRegion[]>(`/audiences/location-catalog/regions?country_code=${encodeURIComponent(countryCode)}`);
  }

  listLocationCities(countryCode: string, regionCode?: string) {
    const params = new URLSearchParams({ country_code: countryCode });
    if (regionCode) params.set("region_code", regionCode);
    return this.request<import("../types/domain").LocationCity[]>(`/audiences/location-catalog/cities?${params.toString()}`);
  }

  deleteProfile(id: string) {
    return this.request<void>(`/audiences/${id}`, { method: "DELETE" });
  }

  refillProfile(id: string) {
    return this.request<ProfileQueued>(`/audiences/${id}/refill`, { method: "POST" });
  }

  getProfileBatch(id: string, options?: { pageSize?: number; cursor?: number | null }) {
    const params = new URLSearchParams();
    if (options?.pageSize) params.set("page_size", String(options.pageSize));
    if (options?.cursor != null) params.set("cursor", String(options.cursor));
    const query = params.size ? `?${params.toString()}` : "";
    return this.request<ProfileBatch>(`/audiences/${id}/current-batch${query}`);
  }

  getOutreachPackage(resultId: string) {
    return this.request<OutreachPackage | null>(`/outreach-packages/by-result/${resultId}`);
  }

  listOutreachTemplates() {
    return this.request<import("../types/domain").OutreachTemplate[]>("/outreach-packages/templates");
  }

  getAdminAISettings() {
    return this.request<import("../types/domain").AISettings>("/admin/ai-settings");
  }

  saveAdminAISettings(settings: import("../types/domain").AISettingsUpdate) {
    return this.request<import("../types/domain").AISettings>("/admin/ai-settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    });
  }

  getWorkspaceAIModels() {
    return this.request<import("../types/domain").WorkspaceAIModels>("/workspace/ai-models");
  }

  getBilling() {
    return this.request<BillingStatus>("/workspace/billing");
  }

  getWorkspaceUsage() {
    return this.request<import("../types/domain").WorkspaceUsage>("/workspace/billing/usage");
  }

  saveWorkspaceSpendingLimits(limits: import("../types/domain").WorkspaceSpendingLimits) {
    return this.request<import("../types/domain").WorkspaceUsage>("/workspace/billing/usage", { method: "PUT", body: limits });
  }

  createBillingCheckout() {
    return this.request<{ url: string }>("/workspace/billing/checkout", { method: "POST" });
  }

  createBillingPortal() {
    return this.request<{ url: string }>("/workspace/billing/portal", { method: "POST" });
  }

  saveWorkspaceAIModels(models: import("../types/domain").WorkspaceAIModels["models"]) {
    return this.request<import("../types/domain").WorkspaceAIModels>("/workspace/ai-models", {
      method: "PUT",
      body: { models },
    });
  }

  getAIEstimates() {
    return this.request<Record<"outreach", import("../types/domain").AIEstimate>>("/lead-demos/ai-estimates");
  }

  getLeadDemo(leadId: string) {
    return this.request<import("../types/domain").LeadDemo>(`/lead-demos/${leadId}`);
  }

  createDemoTrackingLink(leadId: string, channel: "email" | "text" | "instagram") {
    return this.request<{ url: string }>(`/lead-demos/${leadId}/tracking-link?channel=${channel}`, { method: "POST" });
  }

  getAnthropicConnection() {
    return this.request<import("../types/domain").AnthropicConnection>("/workspace/anthropic");
  }

  saveAnthropicConnection(model: string, apiKey?: string) {
    return this.request<import("../types/domain").AnthropicConnection>("/workspace/anthropic", {
      method: "PUT",
      body: { model, api_key: apiKey || undefined },
    });
  }

  disconnectAnthropic() {
    return this.request<import("../types/domain").AnthropicConnection>("/workspace/anthropic", { method: "DELETE" });
  }

  listLeadVetting(audienceId: string) {
    return this.request<import("../types/domain").VettingReview[]>(`/lead-demos/vetting/${audienceId}`);
  }

  attachLeadDemo(leadId: string, url: string, features: string[]) {
    return this.request<import("../types/domain").LeadDemo>(`/lead-demos/${leadId}`, {
      method: "PUT", body: { url, features },
    });
  }

  requestDemoDraft(leadId: string) {
    return this.request<import("../types/domain").LeadDemo>(`/lead-demos/${leadId}/draft`, { method: "POST" });
  }

  approveLeadDemo(leadId: string) {
    return this.request<import("../types/domain").LeadDemo>(`/lead-demos/${leadId}/approve`, { method: "POST" });
  }

  listDemoVisits(leadId: string) {
    return this.request<import("../types/domain").DemoVisit[]>(`/lead-demos/${leadId}/visits`);
  }

  createOutreachTemplate(input: { name: string; structure: string; example?: string | null }) {
    return this.request<import("../types/domain").OutreachTemplate>("/outreach-packages/templates", {
      method: "POST",
      body: input,
    });
  }

  updateOutreachTemplate(id: string, input: { name?: string; structure?: string; example?: string | null }) {
    return this.request<import("../types/domain").OutreachTemplate>(`/outreach-packages/templates/${id}`, {
      method: "PATCH",
      body: input,
    });
  }

  deleteOutreachTemplate(id: string) {
    return this.request<void>(`/outreach-packages/templates/${id}`, { method: "DELETE" });
  }

  generateOutreachPackage(resultId: string, outreachInput?: import("../types/domain").OutreachGenerationInput) {
    return this.request<OutreachPackage>(`/outreach-packages/from-result/${resultId}`, {
      method: "POST",
      body: { outreach_input: outreachInput || { channels: ["instagram"], concept_features: [], persuasion_style: "friendly_adviser" } },
    });
  }

  generateOutreachFollowUp(packageId: string, channel: import("../types/domain").FollowUpDraftChannel) {
    return this.request<OutreachPackage>(`/outreach-packages/${packageId}/follow-up`, {
      method: "POST", body: { channel },
    });
  }

  saveOutreachContext(resultId: string, outreachInput: import("../types/domain").OutreachGenerationInput) {
    return this.request<OutreachPackage>(`/outreach-packages/from-result/${resultId}/context`, {
      method: "PUT",
      body: { outreach_input: outreachInput },
    });
  }

  updateOutreachPackage(id: string, content: OutreachPackage["content"]) {
    return this.request<OutreachPackage>(`/outreach-packages/${id}`, {
      method: "PATCH",
      body: { content },
    });
  }

  saveGmailDraft(packageId: string) {
    return this.request<GmailSavedDraft>(`/outreach-packages/${packageId}/gmail-draft`, { method: "POST" });
  }

  markOutreachSent(id: string, channel: import("../types/domain").OutreachDraftChannel) {
    return this.request<OutreachPackage>(`/outreach-packages/${id}/mark-sent`, {
      method: "POST",
      body: { channel },
    });
  }

  classifyOutreachResponse(id: string, channel: OutreachChannel, responseText: string) {
    return this.request<OutreachResponseClassification>(`/outreach-packages/${id}/classify-response`, {
      method: "POST",
      body: { channel, response_text: responseText },
    });
  }

  recordOutreachEvent(
    id: string,
    event: { channel: OutreachChannel; event_type: string; variant_id?: string | null; metadata?: Record<string, unknown> },
  ) {
    return this.request(`/outreach-packages/${id}/events`, { method: "POST", body: event });
  }

  prepareOutreachMessage(id: string) {
    return this.request<Message>(`/outreach-packages/${id}/message`, { method: "POST" });
  }

  getOutreachAnalytics() {
    return this.request<OutreachAnalytics>("/outreach-packages/analytics/summary");
  }

  getAdminOutreachPlaybooks() {
    return this.request<AdminOutreachPlaybook[]>("/admin/outreach-playbooks");
  }

  updateAdminOutreachPlaybook(serviceKey: string, definition: Record<string, unknown>, reason: string) {
    return this.request<AdminOutreachPlaybook>(`/admin/outreach-playbooks/${encodeURIComponent(serviceKey)}`, {
      method: "PUT",
      body: { definition, reason },
    });
  }

  changeAdminOutreachPlaybookStatus(serviceKey: string, status: "draft" | "active" | "inactive", reason: string) {
    return this.request<AdminOutreachPlaybook>(`/admin/outreach-playbooks/${encodeURIComponent(serviceKey)}/status`, {
      method: "POST",
      body: { status, reason },
    });
  }

  resolveTerritory(productId: string, request: string) {
    return this.request<TerritoryResolution>("/audiences/resolve", {
      method: "POST",
      body: { product_id: productId, request },
    });
  }

  createTerritory(
    resolution: TerritoryResolution,
    settings: Partial<
      Pick<
        Territory,
        "label" | "batch_size" | "min_fit" | "refill_policy" | "search_contract" | "evidence_max_age_days"
      >
    > = {},
  ) {
    return this.request<Territory>("/audiences/from-resolution", {
      method: "POST",
      body: { ...resolution, ...settings, confirmed: true },
    });
  }

  updateTerritory(id: string, update: Partial<Pick<Territory, "label" | "status" | "batch_size" | "min_fit" | "refill_policy">>) {
    return this.request<Territory>(`/audiences/${id}`, { method: "PATCH", body: update });
  }

  refreshTerritory(id: string) {
    return this.request<ProfileQueued>(`/audiences/${id}/refill`, { method: "POST" });
  }

  getTerritoryMetrics(id: string, weeks = 8) {
    return this.request<TerritoryMetrics>(`/audiences/${id}/metrics?weeks=${weeks}`);
  }

  async recordLeadOutcome(
    leadId: string,
    outcome: LeadOutcomeValue,
    channel: LeadOutcomeChannel = "other",
    note?: string | null,
    followUpAt?: string | null,
  ) {
    const resolvedId = leadId.startsWith("audience_result_")
      ? (await this.promoteAudienceResult(leadId)).id
      : leadId;
    return this.request<LeadOutcomeRecord>(`/leads/${resolvedId}/outcomes`, {
      method: "POST",
      body: {
        outcome,
        channel,
        note: note || null,
        follow_up_at: followUpAt || null,
      },
    });
  }

  async listLeadOutcomes(leadId: string) {
    const resolvedId = leadId.startsWith("audience_result_")
      ? (await this.promoteAudienceResult(leadId)).id
      : leadId;
    return this.request<LeadOutcomeRecord[]>(`/leads/${resolvedId}/outcomes`);
  }

  async recordOutreachTouch(leadId: string, input: import("../types/domain").TouchInput) {
    const resolvedId = leadId.startsWith("audience_result_") ? (await this.promoteAudienceResult(leadId)).id : leadId;
    return this.request<LeadOutcomeRecord>(`/leads/${resolvedId}/outcomes`, { method: "POST", body: input });
  }

  getOutreachStatus(leadId: string) {
    return this.request<import("../types/domain").OutreachStatus>(`/leads/${leadId}/outreach-status`);
  }

  previewContactedDraft(leadId: string, body: {
    channel: import("../types/domain").ContactedDraftChannel;
    instructions?: string;
  }) {
    return this.request<import("../types/domain").ContactedDraftContent>(
      `/leads/${leadId}/outreach-drafts/preview`, { method: "POST", body },
    );
  }

  saveContactedDraft(leadId: string, body: import("../types/domain").ContactedDraftContent & {
    channel: import("../types/domain").ContactedDraftChannel;
    request_id: string;
  }) {
    return this.request<LeadOutcomeRecord>(`/leads/${leadId}/outreach-drafts`, { method: "POST", body });
  }

  changeFollowUp(leadId: string, input: import("../types/domain").FollowUpInput) {
    return this.request<import("../types/domain").OutreachStatus>(`/leads/${leadId}/follow-up`, { method: "POST", body: input });
  }

  getSmsAvailability() {
    return this.request<{ enabled: boolean; sender?: string | null }>("/sms/status");
  }

  async sendSms(leadId: string, input: {
    request_id: string; recipient: string; body: string; consent_confirmed: true;
  }) {
    const resolvedId = leadId.startsWith("audience_result_") ? (await this.promoteAudienceResult(leadId)).id : leadId;
    return this.request<{ status: import("../types/domain").SmsStatus }>(`/leads/${resolvedId}/sms`, { method: "POST", body: input });
  }

  async generateLeadApproach(leadId: string) {
    const resolvedId = leadId.startsWith("audience_result_")
      ? (await this.promoteAudienceResult(leadId)).id
      : leadId;
    return this.request<DiscoveryResult>(`/leads/${resolvedId}/approach`, { method: "POST" });
  }

  createDiscoveryRun(input: DiscoveryRunCreateInput) {
    return this.request<DiscoveryRun>("/discovery-runs", { method: "POST", body: input });
  }

  createSourceRequest(input: SourceRequestInput) {
    return this.request<SourceRequestRun>("/discovery-runs/source-request", { method: "POST", body: input });
  }

  rerunSourceRequest(runId: string) {
    return this.request<SourceRequestRun>(`/discovery-runs/${runId}/rerun`, { method: "POST" });
  }

  getSourceProviders() {
    return this.request<SourceProvider[]>("/discovery-runs/source-providers");
  }

  getDiscoveryRun(id: string) {
    return this.request<DiscoveryRun>(`/discovery-runs/${id}`);
  }

  /** Rename a Find leads search, or move it into a folder (null takes it out). All its runs change together. */
  updateSearch(productId: string, searchKey: string, body: { name?: string; folder_id?: string | null }) {
    return this.request<void>(`/products/${productId}/searches/${encodeURIComponent(searchKey)}`, { method: "PATCH", body });
  }

  updateDiscoveryRun(id: string, body: Partial<Pick<DiscoveryRun, "name" | "territory_id">>) {
    return this.request<DiscoveryRun>(`/discovery-runs/${id}`, { method: "PATCH", body });
  }

  getDiscoveryRunSources(id: string) {
    return this.request<DiscoveryRunSource[]>(`/discovery-runs/${id}/sources`);
  }

  deleteDiscoveryRun(id: string) {
    return this.request<void>(`/discovery-runs/${id}`, { method: "DELETE" });
  }

  getDiscoveryRunPublicLists(runId: string) {
    return this.request<import("../types/domain").PublicListSummary[]>(`/discovery-runs/${runId}/public-lists`);
  }

  getDiscoveryRunDiagnostics(runId: string) {
    return this.request<RunDiagnostics>(`/discovery-runs/${runId}/diagnostics`);
  }

  getDiscoveryRunSourceItems(runId: string) {
    return this.request<SourceItem[]>(`/discovery-runs/${runId}/source-items`);
  }

  reviewDiscoveryRunSourceItem(
    runId: string,
    sourceItemId: string,
    action: "accept" | "reject" | "duplicate" | "reaudit",
  ) {
    return this.request<SourceItem>(`/discovery-runs/${runId}/source-items/${sourceItemId}/review`, {
      method: "POST",
      body: { action },
    });
  }

  pauseDiscoveryRun(id: string) {
    return this.request<DiscoveryRun>(`/discovery-runs/${id}/pause`, { method: "POST" });
  }

  resumeDiscoveryRun(id: string) {
    return this.request<DiscoveryRun>(`/discovery-runs/${id}/resume`, { method: "POST" });
  }

  addSeedResults(runId: string, seeds: unknown[]) {
    return this.request<DiscoveryResult[]>(`/discovery-runs/${runId}/results/seeds`, {
      method: "POST",
      body: seeds,
    });
  }

  getResults(runId: string) {
    return this.request<DiscoveryResult[]>(`/discovery-runs/${runId}/results`);
  }

  updateLead(id: string, body: LeadUpdateInput) {
    const path = id.startsWith("audience_result_")
      ? `/audiences/results/${id}`
      : `/leads/${id}`;
    return this.request<DiscoveryResult>(path, { method: "PATCH", body });
  }

  updateLeadContactPolicy(id: string, body: LeadContactPolicyInput) {
    const path = id.startsWith("audience_result_")
      ? `/audiences/results/${id}/contact-policy`
      : `/leads/${id}/contact-policy`;
    return this.request<DiscoveryResult>(path, { method: "PATCH", body });
  }

  qualifyLead(id: string) {
    if (id.startsWith("audience_result_")) {
      return this.updateLead(id, { review_status: "good_fit" });
    }
    return this.request<DiscoveryResult>(`/leads/${id}/qualify`, { method: "POST" });
  }

  getDiscoveryCandidates(runId: string) {
    return this.request<DiscoveryCandidate[]>(`/discovery-runs/${runId}/discovery-candidates`);
  }

  getMessages(runId: string) {
    return this.request<Message[]>(`/discovery-runs/${runId}/messages`);
  }

  sendApprovedShortlistWebhook(runId: string) {
    return this.request<WebhookDelivery>(`/discovery-runs/${runId}/webhook-deliveries`, {
      method: "POST",
      body: { event: "approved_shortlist.ready" },
    });
  }

  draftShortlist(runId: string) {
    return this.request<Message[]>(`/discovery-runs/${runId}/draft-shortlist`, { method: "POST" });
  }

  createCampaignDrafts(runId: string, input: CampaignOutreachDraftInput) {
    return this.request<CampaignMessageBatchResult>(`/discovery-runs/${runId}/campaign-drafts`, {
      method: "POST",
      body: input,
    });
  }

  approveCampaignDrafts(runId: string, input: CampaignMessageApprovalInput) {
    return this.request<CampaignMessageBatchResult>(`/discovery-runs/${runId}/campaign-drafts/approve`, {
      method: "POST",
      body: input,
    });
  }

  sendCampaignDrafts(runId: string, input: CampaignMessageSendInput = {}) {
    return this.request<CampaignMessageBatchResult>(`/discovery-runs/${runId}/campaign-drafts/send`, {
      method: "POST",
      body: input,
    });
  }

  createLeadOutreachDraft(leadId: string) {
    return this.request<Message>(`/leads/${leadId}/outreach-draft`, { method: "POST" });
  }

  promoteAudienceResult(resultId: string) {
    return this.request<DiscoveryResult>(
      `/audiences/results/${resultId}/outreach-lead`,
      { method: "POST" },
    );
  }

  updateMessage(id: string, body: Partial<Message>) {
    return this.request<Message>(`/messages/${id}`, { method: "PATCH", body });
  }

  approveMessage(id: string, approvedBy: string) {
    return this.request<Message>(`/messages/${id}/approve`, {
      method: "POST",
      body: { approved_by: approvedBy },
    });
  }

  sendMessage(id: string) {
    return this.request<Message>(`/messages/${id}/send`, { method: "POST" });
  }

  markMessageReplied(id: string, body?: string) {
    return this.request<Message>(`/messages/${id}/mark-replied`, {
      method: "POST",
      body: { body: body || undefined },
    });
  }

  cancelMessage(id: string) {
    return this.request<Message>(`/messages/${id}/cancel`, { method: "POST" });
  }

  getMetrics(runId: string) {
    return this.request<Metrics>(`/discovery-runs/${runId}/metrics`);
  }

  private async request<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
    const authToken = (await this.options.getToken?.()) || this.options.token;
    const response = await fetch(`${this.options.baseUrl.replace(/\/$/, "")}${path}`, {
      method: init.method ?? "GET",
      headers: {
        "content-type": "application/json",
        ...(authToken ? { authorization: `Bearer ${authToken}` } : {}),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
    const payload = response.status === 204 ? undefined : await response.json().catch(() => undefined);
    if (!response.ok) {
      const details = payload?.error?.details;
      const userMessage = details && typeof details === "object" ? details.user_message : undefined;
      const detailText =
        !userMessage && details && typeof details === "object"
          ? [details.required_shape, details.query ? `Query: ${details.query}` : undefined]
              .filter(Boolean)
              .join(" ")
          : "";
      const message = [userMessage ?? payload?.error?.message ?? `Request failed with ${response.status}`, detailText]
        .filter(Boolean)
        .join(" ");
      throw new Error(message);
    }
    return payload as T;
  }
}
