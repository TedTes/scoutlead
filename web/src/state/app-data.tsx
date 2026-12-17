import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ApiClient } from "../api/client";
import { getApiBaseUrl, getStaticApiToken } from "../config/env";
import type {
  DiscoveryRun,
  DiscoveryRunCreateInput,
  DiscoveryResult,
  DiscoverySnapshot,
  CampaignMessageBatchResult,
  CampaignOutreachDraftInput,
  AudienceFolder,
  GmailAuthorizationUrl,
  GmailConnectionStatus,
  LeadContactPolicyInput,
  LeadUpdateInput,
  Message,
  Product,
  ProductDescriptionInput,
  ProductProfileInput,
  ProfileBatch,
  ProfileCreateInput,
  ProfileQueued,
  SourceRequestInput,
  SourceRequestRun,
  SourceProvider,
  SourceRequestSource,
  Territory,
  WorkspaceAudienceOverview,
  WorkspaceLeadCounts,
  WorkspaceLeadPage,
} from "../types/domain";
import { normalizeActiveSourceIds } from "../utils/source-providers";

type AppDataContextValue = {
  territoryApi: ApiClient;
  apiHealthy: boolean;
  loading: boolean;
  error: string;
  products: Product[];
  discoveryRuns: DiscoveryRun[];
  selectedProductId: string;
  selectedDiscoveryRunId: string;
  selectedProfileId: string;
  switchingProfileId: string;
  selectedProduct?: Product;
  selectedDiscoveryRun?: DiscoveryRun;
  selectedProfile?: Territory;
  profileBatch: ProfileBatch | null;
  productDiscoveryRuns: DiscoveryRun[];
  productContacts: DiscoveryResult[];
  workspaceOverview: WorkspaceAudienceOverview | null;
  workspaceLeadPage: WorkspaceLeadPage | null;
  workspaceLeadPageProductId: string;
  territories: Territory[];
  audienceFolders: AudienceFolder[];
  snapshot: DiscoverySnapshot;
  sourceProviders: SourceProvider[];
  gmailConnectionStatus: GmailConnectionStatus | null;
  activeSourceIds: SourceRequestSource[];
  setSelectedProductId: (productId: string) => void;
  setSelectedDiscoveryRunId: (runId: string) => void;
  setSelectedProfileId: (profileId: string) => void;
  selectProfile: (profileId: string) => Promise<boolean>;
  setActiveSourceIds: (sourceIds: SourceRequestSource[]) => void;
  refreshAll: (options?: RefreshAllOptions) => Promise<void>;
  refreshDiscoveryRuns: () => Promise<void>;
  refreshWorkspaceOverview: () => Promise<WorkspaceAudienceOverview>;
  loadWorkspaceLeads: (view: string, offset?: number, search?: string, contacted?: import("../types/domain").ContactedFilters, productId?: string, createdAfter?: string, runId?: string) => Promise<WorkspaceLeadPage>;
  refreshSnapshot: (runId?: string) => Promise<void>;
  refreshProfileBatch: (profileId?: string) => Promise<ProfileBatch | null>;
  refreshGmailConnection: (productId?: string) => Promise<void>;
  getGmailAuthorizationUrl: (productId?: string) => Promise<GmailAuthorizationUrl | null>;
  disconnectGmail: (productId?: string) => Promise<void>;
  createProduct: (input: unknown) => Promise<Product | null>;
  createProductFromDescription: (input: ProductDescriptionInput) => Promise<Product | null>;
  createProductFromProfile: (input: ProductProfileInput) => Promise<Product | null>;
  createProfile: (input: ProfileCreateInput) => Promise<ProfileQueued | null>;
  updateProfile: (profileId: string, update: Partial<Territory>) => Promise<Territory>;
  renameProfile: (profileId: string, label: string) => Promise<Territory>;
  deleteProfile: (profileId: string) => Promise<void>;
  createAudienceFolder: (name: string) => Promise<AudienceFolder>;
  renameAudienceFolder: (folderId: string, name: string) => Promise<AudienceFolder>;
  deleteAudienceFolder: (folderId: string) => Promise<void>;
  refillProfile: (profileId?: string) => Promise<ProfileQueued | null>;
  deleteProduct: (productId?: string) => Promise<void>;
  runSourceRequest: (input: SourceRequestInput) => Promise<SourceRequestRun | null>;
  rerunSourceRequest: (runId?: string) => Promise<SourceRequestRun | null>;
  sendApprovedShortlistWebhook: (runId?: string) => Promise<void>;
  autoSaveProduct: (productId: string, update: Partial<Product>) => Promise<void>;
  updateProduct: (productId: string, update: Partial<Product>) => Promise<void>;
  updateSelectedProduct: (update: Partial<Product>) => Promise<void>;
  createDiscoveryRun: (input: DiscoveryRunCreateInput) => Promise<DiscoveryRun | null>;
  renameDiscoveryRun: (runId: string, name: string) => Promise<void>;
  deleteDiscoveryRuns: (runIds: string[]) => Promise<void>;
  pauseDiscoveryRun: (runId?: string) => Promise<void>;
  resumeDiscoveryRun: (runId?: string) => Promise<void>;
  addSeedResults: (seeds: unknown[]) => Promise<void>;
  qualifyLead: (leadId: string) => Promise<void>;
  updateLead: (leadId: string, update: LeadUpdateInput) => Promise<void>;
  updateLeadContactPolicy: (leadId: string, update: LeadContactPolicyInput) => Promise<void>;
  draftShortlist: (runId?: string) => Promise<Message[]>;
  createCampaignOutreachDrafts: (
    input: CampaignOutreachDraftInput,
    runId?: string,
  ) => Promise<CampaignMessageBatchResult | null>;
  approveCampaignOutreachDrafts: (
    input?: { message_ids?: string[]; notes?: string | null },
    runId?: string,
  ) => Promise<CampaignMessageBatchResult | null>;
  sendCampaignOutreachDrafts: (
    input?: { message_ids?: string[] },
    runId?: string,
  ) => Promise<CampaignMessageBatchResult | null>;
  createOutreachDraft: (leadId: string) => Promise<Message | null>;
  updateMessage: (messageId: string, update: Partial<Message>) => Promise<void>;
  approveMessage: (messageId: string) => Promise<void>;
  sendMessage: (messageId: string) => Promise<void>;
  markMessageReplied: (messageId: string, body?: string) => Promise<void>;
  cancelMessage: (messageId: string) => Promise<void>;
};

const AppDataContext = createContext<AppDataContextValue | null>(null);

const emptySnapshot: DiscoverySnapshot = {
  sourceConfigs: [],
  results: [],
  discoveryCandidates: [],
  messages: [],
};

const activeSourcesStorageKey = "scoutlead.activeSourceIds";

type AppDataProviderProps = {
  approverLabel?: string;
  children: React.ReactNode;
  getAuthToken?: () => Promise<string | null>;
};

type RefreshAllOptions = {
  showLoading?: boolean;
};

function readStoredActiveSourceIds() {
  try {
    const parsed = JSON.parse(localStorage.getItem(activeSourcesStorageKey) || "[]");
    return Array.isArray(parsed) ? parsed.filter((value): value is SourceRequestSource => typeof value === "string") : [];
  } catch {
    return [];
  }
}

export function AppDataProvider({ approverLabel, children, getAuthToken }: AppDataProviderProps) {
  const [apiHealthy, setApiHealthy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [products, setProducts] = useState<Product[]>([]);
  const [discoveryRuns, setDiscoveryRuns] = useState<DiscoveryRun[]>([]);
  const [selectedProductIdState, setSelectedProductIdState] = useState(
    localStorage.getItem("selectedProductId") || "",
  );
  const [selectedDiscoveryRunIdState, setSelectedDiscoveryRunIdState] = useState(
    localStorage.getItem("selectedDiscoveryRunId") || "",
  );
  const [selectedProfileIdState, setSelectedProfileIdState] = useState(
    localStorage.getItem("selectedProfileId") || "",
  );
  const selectedProfileIdRef = useRef(selectedProfileIdState);
  const selectedDiscoveryRunIdRef = useRef(selectedDiscoveryRunIdState);
  const profileSelectionRequestRef = useRef(0);
  const leadMutationVersionRef = useRef(new Map<string, number>());
  const leadMutationEpochRef = useRef(0);
  const productSaveRequests = useRef(new Map<string, Promise<void>>());
  const [snapshot, setSnapshot] = useState<DiscoverySnapshot>(emptySnapshot);
  const [productContacts, setProductContacts] = useState<DiscoveryResult[]>([]);
  const [workspaceOverview, setWorkspaceOverview] = useState<WorkspaceAudienceOverview | null>(null);
  const [workspaceLeadPage, setWorkspaceLeadPage] = useState<WorkspaceLeadPage | null>(null);
  const [workspaceLeadPageProductId, setWorkspaceLeadPageProductId] = useState("");
  const latestLeadCounts = useRef(new Map<string, WorkspaceLeadCounts>());
  const overviewRequestId = useRef(0);
  const leadPageRequest = useRef(0);
  const [territories, setTerritories] = useState<Territory[]>([]);
  const [audienceFolders, setAudienceFolders] = useState<AudienceFolder[]>([]);
  const [profileBatch, setProfileBatch] = useState<ProfileBatch | null>(null);
  const [switchingProfileId, setSwitchingProfileId] = useState("");
  const [sourceProviders, setSourceProviders] = useState<SourceProvider[]>([]);
  const [gmailConnectionStatus, setGmailConnectionStatus] = useState<GmailConnectionStatus | null>(null);
  const [activeSourceIds, setActiveSourceIdsState] = useState<SourceRequestSource[]>(readStoredActiveSourceIds);

  const apiBaseUrl = useMemo(() => getApiBaseUrl(), []);
  const api = useMemo(
    () => new ApiClient({ baseUrl: apiBaseUrl, token: getStaticApiToken(), getToken: getAuthToken }),
    [apiBaseUrl, getAuthToken],
  );

  const selectedProduct = products.find((product) => product.id === selectedProductIdState && !product.archived_at);
  const productDiscoveryRuns = discoveryRuns.filter((run) => run.product_id === selectedProductIdState);
  const selectedDiscoveryRun = selectedDiscoveryRunIdState
    ? snapshot.run?.id === selectedDiscoveryRunIdState
      ? snapshot.run
      : discoveryRuns.find((run) => run.id === selectedDiscoveryRunIdState)
    : undefined;
  const selectedProfile = territories.find((profile) => profile.id === selectedProfileIdState);

  const persistSelectedProductId = useCallback(
    (productId: string, nextRuns = discoveryRuns) => {
      localStorage.setItem("selectedProductId", productId);
      setSelectedProductIdState(productId);
      profileSelectionRequestRef.current += 1;
      setSwitchingProfileId("");
      leadPageRequest.current += 1;
      setWorkspaceLeadPage(null);
      setProductContacts([]);

      const firstProfile = territories.find((profile) => profile.product_id === productId);
      const nextProfileId = firstProfile?.id || "";
      localStorage.setItem("selectedProfileId", nextProfileId);
      selectedProfileIdRef.current = nextProfileId;
      setSelectedProfileIdState(nextProfileId);
      const firstRunForProduct = nextProfileId
        ? nextRuns.find(
            (run) => run.product_id === productId && run.territory_id === nextProfileId,
          )
        : undefined;
      const nextRunId = firstRunForProduct?.id || "";
      localStorage.setItem("selectedDiscoveryRunId", nextRunId);
      selectedDiscoveryRunIdRef.current = nextRunId;
      setSelectedDiscoveryRunIdState(nextRunId);
    },
    [discoveryRuns, territories],
  );

  const persistSelectedDiscoveryRunId = useCallback((runId: string) => {
    localStorage.setItem("selectedDiscoveryRunId", runId);
    selectedDiscoveryRunIdRef.current = runId;
    setSelectedDiscoveryRunIdState(runId);
    if (!runId) setSnapshot(emptySnapshot);
  }, []);

  const persistSelectedProfileId = useCallback((profileId: string) => {
    localStorage.setItem("selectedProfileId", profileId);
    selectedProfileIdRef.current = profileId;
    setSelectedProfileIdState(profileId);
    if (!profileId) setProfileBatch(null);
  }, []);

  const persistActiveSourceIds = useCallback(
    (sourceIds: SourceRequestSource[]) => {
      const normalized = normalizeActiveSourceIds(sourceIds, sourceProviders);
      localStorage.setItem(activeSourcesStorageKey, JSON.stringify(normalized));
      setActiveSourceIdsState(normalized);
    },
    [sourceProviders],
  );

  const refreshWorkspaceOverview = useCallback(async () => {
    const requestId = ++overviewRequestId.current;
    const countsAtStart = new Map(latestLeadCounts.current);
    const overview = await api.getWorkspaceOverview();
    if (requestId !== overviewRequestId.current) return overview;
    const countsByProduct = overview.counts_by_product && { ...overview.counts_by_product };
    let counts = overview.counts;
    for (const [productId, latest] of latestLeadCounts.current) {
      if (countsAtStart.get(productId) === latest) continue;
      if (!productId) counts = latest;
      else if (countsByProduct) countsByProduct[productId] = latest;
    }
    setWorkspaceOverview({ ...overview, counts, counts_by_product: countsByProduct });
    return overview;
  }, [api]);

  const refreshDiscoveryRuns = useCallback(async () => {
    setDiscoveryRuns(await api.getDiscoveryRuns());
    // A finished run may have been filed into a new folder.
    if (selectedProductIdState) setAudienceFolders(await api.getAudienceFolders(selectedProductIdState));
  }, [api, selectedProductIdState]);

  const loadWorkspaceLeads = useCallback(async (
    view: string,
    offset = 0,
    search = "",
    contacted?: import("../types/domain").ContactedFilters,
    productId?: string,
    createdAfter?: string,
    runId?: string,
  ) => {
    const request = ++leadPageRequest.current;
    const page = await api.getWorkspaceLeads({
      view, limit: 25, offset, search, contacted, productId, createdAfter, runId, includeEvaluations: view === "inbox",
    });
    if (request !== leadPageRequest.current) return page;
    if (runId) {
      // One run's counts are not the product's: keep them out of the sidebar and overview totals.
      setWorkspaceLeadPage(page);
      setWorkspaceLeadPageProductId(`run:${runId}`);
      setProductContacts(page.items);
      return page;
    }
    latestLeadCounts.current.set(productId ?? "", page.counts);
    setWorkspaceLeadPage(page);
    setWorkspaceLeadPageProductId(productId ?? "");
    setProductContacts(page.items);
    setWorkspaceOverview((current) => {
      if (!current) return current;
      if (!productId) return { ...current, counts: page.counts };
      return current.counts_by_product
        ? { ...current, counts_by_product: { ...current.counts_by_product, [productId]: page.counts } }
        : current;
    });
    return page;
  }, [api]);

  const fetchSnapshot = useCallback(
    async (targetRunId: string): Promise<DiscoverySnapshot> => {
      const [
        run,
        sourceConfigs,
        results,
        discoveryCandidates,
        messages,
        metrics,
      ] = await Promise.all([
        api.getDiscoveryRun(targetRunId),
        api.getDiscoveryRunSources(targetRunId).catch(() => []),
        api.getResults(targetRunId),
        api.getDiscoveryCandidates(targetRunId).catch(() => []),
        api.getMessages(targetRunId),
        api.getMetrics(targetRunId),
      ]);
      return {
        run,
        sourceConfigs,
        results,
        discoveryCandidates,
        messages,
        metrics,
      };
    },
    [api],
  );

  const refreshSnapshot = useCallback(
    async (runId?: string, resultOverride?: DiscoveryResult[]) => {
      const targetRunId = runId ?? selectedDiscoveryRunIdRef.current;
      if (!targetRunId) {
        setSnapshot(emptySnapshot);
        return;
      }
      const nextSnapshot = await fetchSnapshot(targetRunId);
      if (targetRunId === selectedDiscoveryRunIdRef.current) {
        setSnapshot(
          resultOverride === undefined
            ? nextSnapshot
            : { ...nextSnapshot, results: resultOverride },
        );
      }
    },
    [fetchSnapshot],
  );

  const selectProfile = useCallback(
    async (profileId: string) => {
      if (!profileId) return false;
      if (profileId === selectedProfileIdRef.current) return true;
      const requestId = ++profileSelectionRequestRef.current;
      setSwitchingProfileId(profileId);
      try {
        const batch = await api.getProfileBatch(profileId);
        if (requestId !== profileSelectionRequestRef.current) return false;
        const runId = batch.outreach_campaign_id || "";

        localStorage.setItem("selectedProfileId", profileId);
        selectedProfileIdRef.current = profileId;
        setSelectedProfileIdState(profileId);
        setProfileBatch(batch);

        localStorage.setItem("selectedDiscoveryRunId", runId);
        selectedDiscoveryRunIdRef.current = runId;
        setSelectedDiscoveryRunIdState(runId);
        setSnapshot({ ...emptySnapshot, results: batch.leads });

        // The current batch is the visible first page. Do not hold it behind
        // the heavier campaign/source/message snapshot required by details.
        if (runId) {
          void fetchSnapshot(runId)
            .then((nextSnapshot) => {
              if (
                requestId !== profileSelectionRequestRef.current
                || profileId !== selectedProfileIdRef.current
              ) return;
              setSnapshot({ ...nextSnapshot, results: batch.leads });
              if (nextSnapshot.run) {
                setDiscoveryRuns((current) => upsertDiscoveryRun(current, nextSnapshot.run!));
              }
            })
            .catch((err) => {
              if (requestId === profileSelectionRequestRef.current) {
                setError(err instanceof Error ? err.message : String(err));
              }
            });
        }
        return true;
      } catch (err) {
        if (requestId !== profileSelectionRequestRef.current) return false;
        setError(err instanceof Error ? err.message : String(err));
        throw err;
      } finally {
        if (requestId === profileSelectionRequestRef.current) setSwitchingProfileId("");
      }
    },
    [api, fetchSnapshot],
  );

  const refreshProfileBatch = useCallback(
    async (profileId?: string) => {
      const mutationEpoch = leadMutationEpochRef.current;
      const targetProfileId = profileId ?? selectedProfileIdRef.current;
      if (!targetProfileId) {
        setProfileBatch(null);
        return null;
      }
      const batch = await api.getProfileBatch(targetProfileId);
      if (mutationEpoch !== leadMutationEpochRef.current) return batch;
      if (targetProfileId === selectedProfileIdRef.current) {
        setProfileBatch(batch);
        if (!batch.outreach_campaign_id) {
          localStorage.setItem("selectedDiscoveryRunId", "");
          selectedDiscoveryRunIdRef.current = "";
          setSelectedDiscoveryRunIdState("");
          setSnapshot({ ...emptySnapshot, results: batch.leads });
        }
      }
      if (
        batch.outreach_campaign_id
        && targetProfileId === selectedProfileIdRef.current
      ) {
        const runId = batch.outreach_campaign_id;
        const run = await api.getDiscoveryRun(runId);
        setDiscoveryRuns((current) => upsertDiscoveryRun(current, run));
        localStorage.setItem("selectedDiscoveryRunId", run.id);
        selectedDiscoveryRunIdRef.current = run.id;
        setSelectedDiscoveryRunIdState(run.id);
        await refreshSnapshot(run.id, batch.leads);
      }
      return batch;
    },
    [api, refreshSnapshot],
  );

  const refreshGmailConnection = useCallback(
    async (productId?: string) => {
      try {
        const status = await api.getGmailConnectionStatus(productId);
        setGmailConnectionStatus(status);
      } catch {
        setGmailConnectionStatus({
          product_id: productId || null,
          provider: "gmail",
          connected: false,
          scopes: [],
          last_error: "Unable to load Gmail connection status.",
        });
      }
    },
    [api],
  );

  const refreshAll = useCallback(async ({ showLoading = true }: RefreshAllOptions = {}) => {
    const mutationEpoch = leadMutationEpochRef.current;
    if (showLoading) setLoading(true);
    setError("");
    const overviewRequest = refreshWorkspaceOverview().catch((err) => {
      setError(err instanceof Error ? err.message : String(err));
    });
    try {
      const [health, nextProducts, nextRuns, nextSourceProviders, nextTerritories] = await Promise.all([
        api.getHealth().then(
          () => true,
          () => false,
        ),
        api.getProducts(),
        api.getDiscoveryRuns(),
        api.getSourceProviders().catch(() => []),
        api.getTerritories().catch(() => []),
      ]);
      setApiHealthy(health);
      setProducts(nextProducts);
      setDiscoveryRuns(nextRuns);
      setSourceProviders(nextSourceProviders);
      setTerritories(nextTerritories);
      const nextActiveSourceIds = normalizeActiveSourceIds(readStoredActiveSourceIds(), nextSourceProviders);
      localStorage.setItem(activeSourcesStorageKey, JSON.stringify(nextActiveSourceIds));
      setActiveSourceIdsState(nextActiveSourceIds);
      const storedProductId = localStorage.getItem("selectedProductId") || "";
      const storedProfileId = localStorage.getItem("selectedProfileId") || "";
      const storedRunId = localStorage.getItem("selectedDiscoveryRunId") || "";
      const activeProducts = nextProducts.filter((product) => !product.archived_at);
      const nextProductId =
        (storedProductId && activeProducts.some((product) => product.id === storedProductId)
          ? storedProductId
          : activeProducts[0]?.id) || "";
      setSelectedProductIdState(nextProductId);
      localStorage.setItem("selectedProductId", nextProductId);

      const productProfiles = nextTerritories.filter(
        (profile) => profile.product_id === nextProductId,
      );
      const nextProfileId = productProfiles.some((profile) => profile.id === storedProfileId)
        ? storedProfileId
        : "";
      setSelectedProfileIdState(nextProfileId);
      selectedProfileIdRef.current = nextProfileId;
      localStorage.setItem("selectedProfileId", nextProfileId);

      const productRunList = nextRuns.filter((run) => run.product_id === nextProductId);
      const nextRunId = nextProfileId
        ? storedRunId && productRunList.some(
            (run) => run.id === storedRunId && run.territory_id === nextProfileId,
          )
          ? storedRunId
          : productRunList.find((run) => run.territory_id === nextProfileId)?.id || ""
        : "";
      setSelectedDiscoveryRunIdState(nextRunId);
      selectedDiscoveryRunIdRef.current = nextRunId;
      localStorage.setItem("selectedDiscoveryRunId", nextRunId);

      const nextBatch = nextProfileId
        ? await api.getProfileBatch(nextProfileId).catch(() => null)
        : null;
      if (mutationEpoch === leadMutationEpochRef.current) {
        setProfileBatch(nextBatch);
      }
      const effectiveRunId = nextBatch
        ? nextBatch.outreach_campaign_id || ""
        : nextRunId;
      if (effectiveRunId !== nextRunId) {
        setSelectedDiscoveryRunIdState(effectiveRunId);
        selectedDiscoveryRunIdRef.current = effectiveRunId;
        localStorage.setItem("selectedDiscoveryRunId", effectiveRunId);
      }
      if (effectiveRunId && mutationEpoch === leadMutationEpochRef.current) {
        await refreshSnapshot(effectiveRunId, nextBatch?.leads);
      } else if (mutationEpoch === leadMutationEpochRef.current) {
        setSnapshot({ ...emptySnapshot, results: nextBatch?.leads || [] });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (showLoading) setLoading(false);
    }
    await overviewRequest;
  }, [api, refreshSnapshot, refreshWorkspaceOverview]);

  const mutate = useCallback(
    async (action: () => Promise<unknown>) => {
      setError("");
      try {
        await action();
        await refreshAll({ showLoading: false });
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [refreshAll],
  );

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    void refreshGmailConnection();
  }, [refreshGmailConnection]);

  useEffect(() => {
    if (!selectedProductIdState) {
      setAudienceFolders([]);
      return;
    }
    let active = true;
    void api.getAudienceFolders(selectedProductIdState).then(
      (folders) => { if (active) setAudienceFolders(folders); },
      () => { if (active) setAudienceFolders([]); },
    );
    return () => { active = false; };
  }, [api, selectedProductIdState]);

  const value = useMemo<AppDataContextValue>(
    () => ({
      territoryApi: api,
      apiHealthy,
      loading,
      error,
      products,
      discoveryRuns,
      selectedProductId: selectedProductIdState,
      selectedDiscoveryRunId: selectedDiscoveryRunIdState,
      selectedProfileId: selectedProfileIdState,
      switchingProfileId,
      selectedProduct,
      selectedDiscoveryRun,
      selectedProfile,
      profileBatch,
      productDiscoveryRuns,
      productContacts,
      workspaceOverview,
      workspaceLeadPage,
      workspaceLeadPageProductId,
      territories,
      audienceFolders,
      snapshot,
      activeSourceIds,
      sourceProviders,
      gmailConnectionStatus,
      setSelectedProductId: persistSelectedProductId,
      setSelectedDiscoveryRunId: persistSelectedDiscoveryRunId,
      setSelectedProfileId: persistSelectedProfileId,
      selectProfile,
      setActiveSourceIds: persistActiveSourceIds,
      refreshAll,
      refreshDiscoveryRuns,
      refreshWorkspaceOverview,
      loadWorkspaceLeads,
      refreshSnapshot,
      refreshProfileBatch,
      refreshGmailConnection,
      getGmailAuthorizationUrl: async (productId = selectedProductIdState) => {
        if (!productId) return null;
        return api.getGmailAuthorizationUrl(productId);
      },
      disconnectGmail: (productId = selectedProductIdState) =>
        mutate(async () => {
          if (!productId) return;
          const status = await api.disconnectGmail(productId);
          setGmailConnectionStatus(status);
        }),
      createProduct: async (input) => {
        const product = await api.createProduct(input);
        localStorage.setItem("selectedProductId", product.id);
        await refreshAll({ showLoading: false });
        return product;
      },
      createProductFromDescription: async (input) => {
        let created: Product | null = null;
        await mutate(async () => {
          const product = await api.createProductFromDescription(input);
          localStorage.setItem("selectedProductId", product.id);
          localStorage.setItem("selectedDiscoveryRunId", "");
          created = product;
        });
        return created;
      },
      createProductFromProfile: async (input) => {
        let created: Product | null = null;
        await mutate(async () => {
          const product = await api.createProductFromProfile(input);
          localStorage.setItem("selectedProductId", product.id);
          localStorage.setItem("selectedDiscoveryRunId", "");
          created = product;
        });
        return created;
      },
      createProfile: async (input) => {
        setError("");
        const created = await api.createProfile(input);
        persistSelectedProfileId(created.audience.id);
        setTerritories((current) => [
          created.audience,
          ...current.filter((profile) => profile.id !== created.audience.id),
        ]);
        if (created.batch) {
          setProfileBatch(created.batch);
          persistSelectedDiscoveryRunId(created.batch.outreach_campaign_id || "");
          setSnapshot({ ...emptySnapshot, results: created.batch.leads });
        } else {
          await refreshProfileBatch(created.audience.id);
        }
        void api.getAudienceFolders(input.product_id)
          .then(setAudienceFolders)
          .catch((err) => setError(err instanceof Error ? err.message : String(err)));
        return created;
      },
      updateProfile: async (profileId, update) => {
        setError("");
        try {
          const updated = await api.updateProfile(profileId, update);
          setTerritories((current) => current.map((profile) => (
            profile.id === profileId ? updated : profile
          )));
          setProfileBatch((current) => (
            current?.audience.id === profileId
              ? { ...current, audience: updated }
              : current
          ));
          await refreshProfileBatch(profileId);
          return updated;
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
      },
      createAudienceFolder: async (name) => {
        if (!selectedProductIdState) throw new Error("Select a product first.");
        const folder = await api.createAudienceFolder(selectedProductIdState, name);
        setAudienceFolders((current) => [...current, folder]);
        return folder;
      },
      renameAudienceFolder: async (folderId, name) => {
        const folder = await api.renameAudienceFolder(folderId, name);
        setAudienceFolders((current) => current.map((item) => item.id === folder.id ? folder : item));
        return folder;
      },
      deleteAudienceFolder: async (folderId) => {
        await api.deleteAudienceFolder(folderId);
        setAudienceFolders((current) => current.filter((item) => item.id !== folderId));
        setTerritories((current) => current.map((profile) => (
          profile.folder_id === folderId ? { ...profile, folder_id: null } : profile
        )));
      },
      renameProfile: async (profileId, label) => {
        setError("");
        try {
          const updated = await api.updateProfile(profileId, { label });
          setTerritories((current) => current.map((profile) => (
            profile.id === profileId ? updated : profile
          )));
          setProfileBatch((current) => (
            current?.audience.id === profileId
              ? { ...current, audience: updated }
              : current
          ));
          return updated;
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
      },
      deleteProfile: async (profileId) => {
        setError("");
        try {
          await api.deleteProfile(profileId);
          const remaining = territories.filter((profile) => profile.id !== profileId);
          setTerritories(remaining);
          if (profileId === selectedProfileIdState) {
            persistSelectedProfileId("");
            persistSelectedDiscoveryRunId("");
            setProfileBatch(null);
          }
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
      },
      refillProfile: async (profileId = selectedProfileIdState) => {
        if (!profileId) return null;
        setError("");
        try {
          const queued = await api.refillProfile(profileId);
          if (queued.batch) {
            setProfileBatch(queued.batch);
            setSnapshot({ ...emptySnapshot, results: queued.batch.leads });
          } else {
            await refreshProfileBatch(profileId);
          }
          return queued;
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
      },
      deleteProduct: (productId = selectedProductIdState) =>
        mutate(async () => {
          if (!productId) return;
          await api.deleteProduct(productId);
          if (productId === selectedProductIdState) {
            localStorage.removeItem("selectedProductId");
            localStorage.setItem("selectedDiscoveryRunId", "");
          }
        }),
      runSourceRequest: async (input) => {
        let created: SourceRequestRun | null = null;
        setError("");
        try {
          const result = await api.createSourceRequest(input);
          localStorage.setItem("selectedDiscoveryRunId", result.run.id);
          selectedDiscoveryRunIdRef.current = result.run.id;
          setSelectedDiscoveryRunIdState(result.run.id);
          setDiscoveryRuns((current) => upsertDiscoveryRun(current, result.run));
          created = result;
          await refreshAll({ showLoading: false });
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
        return created;
      },
      rerunSourceRequest: async (runId = selectedDiscoveryRunIdState) => {
        let created: SourceRequestRun | null = null;
        setError("");
        try {
          if (!runId) return null;
          const result = await api.rerunSourceRequest(runId);
          localStorage.setItem("selectedDiscoveryRunId", result.run.id);
          selectedDiscoveryRunIdRef.current = result.run.id;
          setSelectedDiscoveryRunIdState(result.run.id);
          setDiscoveryRuns((current) => upsertDiscoveryRun(current, result.run));
          created = result;
          await refreshAll({ showLoading: false });
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        }
        return created;
      },
      sendApprovedShortlistWebhook: (runId = selectedDiscoveryRunIdState) =>
        mutate(async () => {
          if (!runId) return;
          await api.sendApprovedShortlistWebhook(runId);
        }),
      autoSaveProduct: async (productId, update) => {
        if (!productId) return;
        const previous = productSaveRequests.current.get(productId);
        const request = (previous?.catch(() => {}) ?? Promise.resolve()).then(async () => {
          setError("");
          const product = await api.updateProduct(productId, update);
          setProducts((current) =>
            current.map((existing) => (existing.id === product.id ? product : existing)),
          );
        });
        productSaveRequests.current.set(productId, request);
        try {
          await request;
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
          throw err;
        } finally {
          if (productSaveRequests.current.get(productId) === request) productSaveRequests.current.delete(productId);
        }
      },
      updateProduct: (productId, update) =>
        mutate(async () => {
          if (!productId) return;
          await api.updateProduct(productId, update);
        }),
      updateSelectedProduct: (update) =>
        mutate(async () => {
          if (!selectedProductIdState) return;
          await api.updateProduct(selectedProductIdState, update);
        }),
      createDiscoveryRun: async (input) => {
        let created: DiscoveryRun | null = null;
        await mutate(async () => {
          const run = await api.createDiscoveryRun(input);
          localStorage.setItem("selectedDiscoveryRunId", run.id);
          created = run;
        });
        return created;
      },
      renameDiscoveryRun: (runId, name) =>
        mutate(async () => {
          if (!runId || !name.trim()) return;
          await api.updateDiscoveryRun(runId, { name: name.trim() });
        }),
      deleteDiscoveryRuns: (runIds) =>
        mutate(async () => {
          await Promise.all(runIds.map((runId) => api.deleteDiscoveryRun(runId)));
          if (runIds.includes(selectedDiscoveryRunIdState)) {
            localStorage.setItem("selectedDiscoveryRunId", "");
          }
        }),
      pauseDiscoveryRun: (runId = selectedDiscoveryRunIdState) =>
        mutate(async () => {
          if (runId) await api.pauseDiscoveryRun(runId);
        }),
      resumeDiscoveryRun: (runId = selectedDiscoveryRunIdState) =>
        mutate(async () => {
          if (runId) await api.resumeDiscoveryRun(runId);
        }),
      addSeedResults: (seeds) =>
        mutate(async () => {
          if (selectedDiscoveryRunIdState) await api.addSeedResults(selectedDiscoveryRunIdState, seeds);
        }),
      qualifyLead: (leadId) =>
        mutate(async () => {
          await api.qualifyLead(leadId);
        }),
      updateLead: (leadId, update) =>
        (async () => {
          setError("");
          leadMutationEpochRef.current += 1;
          const mutationVersion = (leadMutationVersionRef.current.get(leadId) || 0) + 1;
          leadMutationVersionRef.current.set(leadId, mutationVersion);
          const optimisticTimestamp = new Date().toISOString();
          updateLeadInState(leadId, (lead) => ({
            ...lead,
            ...(update.review_status !== undefined ? { review_status: update.review_status } : {}),
            ...(update.review_note !== undefined ? { review_note: update.review_note } : {}),
            ...(update.shortlisted !== undefined
              ? { shortlisted_at: update.shortlisted ? lead.shortlisted_at || optimisticTimestamp : null }
              : {}),
            ...(update.territory_id !== undefined ? { territory_id: update.territory_id } : {}),
            updated_at: optimisticTimestamp,
          }), setProductContacts, setSnapshot, setProfileBatch);
          try {
            const saved = await api.updateLead(leadId, update);
            leadMutationEpochRef.current += 1;
            if (leadMutationVersionRef.current.get(leadId) !== mutationVersion) return;
            updateLeadInState(leadId, () => saved, setProductContacts, setSnapshot, setProfileBatch);
            await refreshWorkspaceOverview();
          } catch (err) {
            leadMutationEpochRef.current += 1;
            if (leadMutationVersionRef.current.get(leadId) !== mutationVersion) return;
            setError(err instanceof Error ? err.message : String(err));
            await refreshAll({ showLoading: false });
            throw err;
          }
        })(),
      updateLeadContactPolicy: (leadId, update) =>
        mutate(async () => {
          await api.updateLeadContactPolicy(leadId, update);
        }),
      draftShortlist: async (runId = selectedDiscoveryRunIdState) => {
        let created: Message[] = [];
        await mutate(async () => {
          if (!runId) return;
          created = await api.draftShortlist(runId);
        });
        return created;
      },
      createCampaignOutreachDrafts: async (input, runId) => {
        let result: CampaignMessageBatchResult | null = null;
        await mutate(async () => {
          let targetRunId = runId || selectedDiscoveryRunIdRef.current;
          const leadIds: string[] = [];
          for (const leadId of input.lead_ids || []) {
            if (!leadId.startsWith("audience_result_")) {
              leadIds.push(leadId);
              continue;
            }
            const promoted = await api.promoteAudienceResult(leadId);
            leadIds.push(promoted.id);
            targetRunId = promoted.campaign_id;
          }
          if (!targetRunId) return;
          selectedDiscoveryRunIdRef.current = targetRunId;
          result = await api.createCampaignDrafts(targetRunId, {
            ...input,
            lead_ids: leadIds,
          });
        });
        return result;
      },
      approveCampaignOutreachDrafts: async (input = {}, runId) => {
        let result: CampaignMessageBatchResult | null = null;
        await mutate(async () => {
          const targetRunId = runId || selectedDiscoveryRunIdRef.current;
          if (!targetRunId) return;
          result = await api.approveCampaignDrafts(targetRunId, {
            message_ids: input.message_ids ?? [],
            approved_by: approverLabel || "operator",
            notes: input.notes,
          });
        });
        return result;
      },
      sendCampaignOutreachDrafts: async (input = {}, runId) => {
        let result: CampaignMessageBatchResult | null = null;
        await mutate(async () => {
          const targetRunId = runId || selectedDiscoveryRunIdRef.current;
          if (!targetRunId) return;
          result = await api.sendCampaignDrafts(targetRunId, {
            message_ids: input.message_ids ?? [],
          });
        });
        return result;
      },
      createOutreachDraft: async (leadId) => {
        let created: Message | null = null;
        await mutate(async () => {
          const outreachLead = leadId.startsWith("audience_result_")
            ? await api.promoteAudienceResult(leadId)
            : null;
          created = await api.createLeadOutreachDraft(outreachLead?.id || leadId);
        });
        return created;
      },
      updateMessage: (messageId, update) =>
        mutate(async () => {
          await api.updateMessage(messageId, update);
        }),
      approveMessage: (messageId) =>
        mutate(async () => {
          await api.approveMessage(messageId, approverLabel || "operator");
        }),
      sendMessage: async (messageId) => {
        setError("");
        try {
          await api.sendMessage(messageId);
        } catch (err) {
          await refreshAll({ showLoading: false });
          throw err;
        }
        await refreshAll({ showLoading: false });
      },
      markMessageReplied: (messageId, body) =>
        mutate(async () => {
          await api.markMessageReplied(messageId, body);
        }),
      cancelMessage: (messageId) =>
        mutate(async () => {
          await api.cancelMessage(messageId);
        }),
    }),
    [
      api,
      apiHealthy,
      approverLabel,
      discoveryRuns,
      error,
      loading,
      mutate,
      persistSelectedDiscoveryRunId,
      persistSelectedProfileId,
      persistSelectedProductId,
      persistActiveSourceIds,
      productDiscoveryRuns,
      productContacts,
      workspaceOverview,
      workspaceLeadPage,
      workspaceLeadPageProductId,
      territories,
      audienceFolders,
      products,
      refreshAll,
      refreshDiscoveryRuns,
      refreshWorkspaceOverview,
      loadWorkspaceLeads,
      refreshGmailConnection,
      refreshProfileBatch,
      refreshSnapshot,
      selectedDiscoveryRun,
      selectedDiscoveryRunIdState,
      selectedProfile,
      selectedProfileIdState,
      selectProfile,
      selectedProduct,
      selectedProductIdState,
      sourceProviders,
      gmailConnectionStatus,
      activeSourceIds,
      snapshot,
      profileBatch,
      switchingProfileId,
    ],
  );

  return <AppDataContext.Provider value={value}>{children}</AppDataContext.Provider>;
}

export function dedupeContacts(contacts: DiscoveryResult[]) {
  const unique = new Map<string, DiscoveryResult>();
  const order: string[] = [];
  for (const contact of contacts) {
    const key = contactKey(contact);
    const existing = unique.get(key);
    if (!existing) {
      unique.set(key, contact);
      order.push(key);
      continue;
    }
    if (leadRecordPriority(contact) > leadRecordPriority(existing)) {
      unique.set(key, contact);
    }
  }
  return order.map((key) => unique.get(key)).filter((contact): contact is DiscoveryResult => Boolean(contact));
}

export function isActiveLead(contact: DiscoveryResult) {
  return contact.review_status !== "not_fit"
    && (!contact.contact_policy_status || contact.contact_policy_status === "allowed");
}

function updateLeadInState(
  leadId: string,
  update: (lead: DiscoveryResult) => DiscoveryResult,
  setProductContacts: React.Dispatch<React.SetStateAction<DiscoveryResult[]>>,
  setSnapshot: React.Dispatch<React.SetStateAction<DiscoverySnapshot>>,
  setProfileBatch: React.Dispatch<React.SetStateAction<ProfileBatch | null>>,
) {
  const updateList = (contacts: DiscoveryResult[]) =>
    contacts.map((contact) => (contact.id === leadId ? update(contact) : contact));
  setProductContacts(updateList);
  setSnapshot((current) => ({ ...current, results: updateList(current.results) }));
  setProfileBatch((current) => current ? { ...current, leads: updateList(current.leads) } : current);
}

function upsertDiscoveryRun(runs: DiscoveryRun[], nextRun: DiscoveryRun) {
  const withoutExisting = runs.filter((run) => run.id !== nextRun.id);
  return [nextRun, ...withoutExisting];
}

function contactKey(contact: DiscoveryResult) {
  if (contact.business_id) return `business:${contact.business_id}`;
  const website = (contact.website_url || contact.research?.website_url || "").trim();
  try {
    const domain = new URL(website).hostname.replace(/^www\./, "").toLowerCase();
    if (domain) return `domain:${domain}`;
  } catch {
    // Continue with canonical and public-listing identity fields.
  }
  const name = contact.company_name.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  const phone = contactRawValue(contact, [
    "normalized_contact_phone",
    "contact_phone",
    "nationalPhoneNumber",
    "phone",
    "telephone",
  ]).replace(/\D+/g, "");
  if (name && phone) return `name-phone:${name}|${phone}`;
  const geography = (contact.geography || contact.research?.geography || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  return `name:${name}|${geography}`;
}

function leadRecordPriority(contact: DiscoveryResult) {
  const updatedAt = new Date(contact.updated_at || contact.created_at).getTime();
  return Number(Boolean(contact.shortlisted_at)) * 10_000
    + Number(Boolean(contact.last_contacted_at)) * 5_000
    + Number(isActiveLead(contact)) * 2_000
    + Number(contact.id.startsWith("audience_result_")) * 1_000
    + (Number.isFinite(updatedAt) ? updatedAt / 1_000_000_000_000 : 0);
}

function contactRawValue(contact: DiscoveryResult, keys: string[]) {
  const wanted = new Set(keys.map((key) => key.toLowerCase()));
  const stack: unknown[] = [...(contact.raw_sources || [])];
  while (stack.length) {
    const value = stack.pop();
    if (Array.isArray(value)) {
      stack.push(...value);
      continue;
    }
    if (!value || typeof value !== "object") continue;
    for (const [key, item] of Object.entries(value)) {
      if (wanted.has(key.toLowerCase()) && typeof item === "string" && item.trim()) {
        return item.trim();
      }
      if (item && typeof item === "object") stack.push(item);
    }
  }
  return "";
}

export function useAppData() {
  const value = useContext(AppDataContext);
  if (!value) {
    throw new Error("useAppData must be used inside AppDataProvider");
  }
  return value;
}
