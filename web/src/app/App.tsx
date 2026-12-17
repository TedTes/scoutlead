import {
  ArrowLeft,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  CircleX,
  Folder,
  FolderOpen,
  ChartPie,
  List,
  LoaderCircle,
  Menu,
  MoreVertical,
  Pencil,
  PlayCircle,
  RotateCcw,
  Plus,
  Send,
  Star,
  Trash2,
  Users,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { AccountMenu } from "../components/AccountMenu";
import { ProductSwitcher } from "../components/ProductSwitcher";
import { SearchRunHeader, runEmptyCopy, specRunState } from "../components/SearchRunHeader";
import { renderScreen } from "../routes/screen-router";
import { AccountSettingsNavigation, AccountSettingsScreen, settingsSections, type SettingsSection } from "../screens/AccountSettingsScreen";
import { TraceDebugScreen } from "../screens/TraceDebugScreen";
import { ExportBusinessesDialog, Modal, ToastProvider, useToast } from "../shared-ui";
import { AppDataProvider, useAppData } from "../state/app-data";
import type {
  AudienceFolder,
  DiscoveryRun,
  Product,
  Territory,
  WorkspaceLeadCounts,
} from "../types/domain";
import type { LeadWorkflowView, Screen } from "../types/navigation";
import { defaultExportFileName } from "../utils/export-file";

type AppProps = {
  getAuthToken?: () => Promise<string | null>;
  accountImageUrl?: string;
  onManageProfile?: () => void;
  onSignOut?: () => Promise<unknown>;
  accountId?: string;
  accountEmail?: string;
  accountName?: string;
  approverLabel?: string;
};

type AppViewMode = "auto" | Screen;

const RAIL_WIDTH_DEFAULT = 244;
const RAIL_WIDTH_MIN = 220;
const RAIL_WIDTH_MAX = 420;
const EMPTY_LEAD_COUNTS: WorkspaceLeadCounts = { leads: 0, shortlisted: 0, contacted: 0, dismissed: 0, all: 0 };

export function App({ getAuthToken, accountImageUrl, accountId, accountEmail, accountName, approverLabel, onManageProfile, onSignOut }: AppProps = {}) {
  return (
    <ToastProvider>
      <AppDataProvider getAuthToken={getAuthToken} approverLabel={approverLabel}>
        <AppShell accountId={accountId} accountEmail={accountEmail} accountName={accountName || approverLabel}
          accountImageUrl={accountImageUrl} onManageProfile={onManageProfile} onSignOut={onSignOut} />
      </AppDataProvider>
    </ToastProvider>
  );
}

function AppShell({
  accountId,
  accountEmail,
  accountName,
  accountImageUrl,
  onManageProfile,
  onSignOut,
}: {
  accountId?: string;
  accountEmail?: string;
  accountName?: string;
  accountImageUrl?: string;
  onManageProfile?: () => void;
  onSignOut?: () => Promise<unknown>;
}) {
  const navigationStorageKey = `scoutlead:last-view:${accountId || "local"}`;
  const workflowStorageKey = `scoutlead:last-workflow:${accountId || "local"}`;
  const accountStorageKey = `scoutlead:account-section:${accountId || "local"}`;
  const visitStorageKey = `scoutlead:last-visit:${accountId || "local"}`;
  const [previousVisit] = useState(() => {
    try {
      const value = localStorage.getItem(visitStorageKey);
      return value && Number.isFinite(Date.parse(value)) ? value : undefined;
    } catch {
      return undefined;
    }
  });
  const [newLeadsSince, setNewLeadsSince] = useState<string>();
  const visitHandled = useRef(false);
  const [viewMode, setViewMode] = useState<AppViewMode>(() => readStoredAppView(navigationStorageKey));
  const settingsReturnView = useRef<AppViewMode>("audiences");
  const [leadWorkflowView, setLeadWorkflowView] = useState<LeadWorkflowView>(() =>
    readStoredWorkflowView(workflowStorageKey),
  );
  const [accountSection, setAccountSection] = useState<SettingsSection>(() => {
    if (viewMode === "integrations") return "integrations";
    try {
      const stored = localStorage.getItem(accountStorageKey);
      return settingsSections.find(({ id }) => id === stored)?.id ?? "products";
    } catch {
      return "products";
    }
  });
  const [leadListRequestId, setLeadListRequestId] = useState(0);
  const [showAllProducts, setShowAllProducts] = useState(false);
  const [fallbackLeadCounts, setFallbackLeadCounts] = useState<{ productId: string; counts: WorkspaceLeadCounts }>();
  const [isCreatingProduct, setIsCreatingProduct] = useState(false);
  const [renameAudience, setRenameAudience] = useState<Territory | null>(null);
  const [deleteAudience, setDeleteAudience] = useState<Territory | null>(null);
  const [editFolder, setEditFolder] = useState<AudienceFolder | "new" | null>(null);
  const [deleteFolder, setDeleteFolder] = useState<AudienceFolder | null>(null);
  const [moveAudience, setMoveAudience] = useState<Territory | null>(null);
  const [newAudienceFolderId, setNewAudienceFolderId] = useState("");
  const [savedPromptRunId, setSavedPromptRunId] = useState<string>();
  const [openRunId, setOpenRunId] = useState("");
  // A run's page lists all its leads at once; dismissed ones are a second view.
  const [runView, setRunView] = useState<"all" | "dismissed">("all");
  const [savedSearchChatId, setSavedSearchChatId] = useState<string>();
  const [searchViewKey, setSearchViewKey] = useState(0);
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({});
  const [folderPage, setFolderPage] = useState(0);
  const [historyPage, setHistoryPage] = useState(0);
  const [runMenuId, setRunMenuId] = useState("");
  const [renameRun, setRenameRun] = useState<DiscoveryRun | null>(null);
  const [audienceMenuId, setAudienceMenuId] = useState("");
  const [folderMenuId, setFolderMenuId] = useState("");
  const [mobileRailOpen, setMobileRailOpen] = useState(false);
  const [workflowToolbarHost, setWorkflowToolbarHost] = useState<HTMLDivElement | null>(null);
  const [exportDialogOpen, setExportDialogOpen] = useState(false);
  const [localProfileOpen, setLocalProfileOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const contentRef = useRef<HTMLElement>(null);
  const [routePath, setRoutePath] = useState(() => window.location.pathname);
  const [railWidth, setRailWidth] = useState(() =>
    readStoredDimension("scoutlead:rail-width", RAIL_WIDTH_DEFAULT, RAIL_WIDTH_MIN, RAIL_WIDTH_MAX),
  );
  const { showToast } = useToast();
  const onboardingStorageKey = `scoutlead:product-onboarding:${accountId || "local"}`;
  const {
    loading,
    error,
    products,
    selectedProductId,
    setSelectedProductId,
    selectedDiscoveryRunId,
    setSelectedDiscoveryRunId,
    selectedProfileId,
    setSelectedProfileId,
    selectProfile,
    switchingProfileId,
    profileBatch,
    productDiscoveryRuns,
    refreshDiscoveryRuns,
    territoryApi,
    workspaceOverview,
    workspaceLeadPage,
    workspaceLeadPageProductId,
    territories,
    audienceFolders,
    createProduct,
    renameProfile,
    deleteProfile,
    createAudienceFolder,
    renameAudienceFolder,
    deleteAudienceFolder,
    updateProfile,
  } = useAppData();
  const activeProducts = products.filter((product) => !product.archived_at);
  const selectedProductName = activeProducts.find((product) => product.id === selectedProductId)?.product_name;
  const isTraceRoute =
    routePath === "/trace" ||
    routePath === "/debug/trace" ||
    routePath === "/app/trace" ||
    routePath === "/app/debug/trace";
  const productProfiles = territories.filter((profile) => profile.product_id === selectedProductId);
  const specRuns = productDiscoveryRuns
    .filter((run) => run.source_inputs?.search_spec_version != null)
    .sort((left, right) => Date.parse(right.created_at) - Date.parse(left.created_at));
  const savedPromptSearches = productDiscoveryRuns.filter((run) =>
    run.source_inputs?.buyer_search_prompt && !run.source_inputs.search_chat_id
    && run.source_inputs.search_spec_version == null);
  const selectedRun = productDiscoveryRuns.find((run) => run.id === selectedDiscoveryRunId);
  const selectedRunExists = Boolean(
    selectedProfileId && selectedRun?.territory_id === selectedProfileId,
  );
  const activeScreen = resolveActiveScreen(viewMode, selectedRunExists || Boolean(selectedProfileId));
  const accountSettingsOpen = activeScreen === "account" || activeScreen === "integrations";
  const settingsNavigationOpen = !isTraceRoute && accountSettingsOpen;
  const isGlobalResultsView = activeScreen === "results" && !isTraceRoute && (loading || activeProducts.length > 0)
    && !selectedProfileId && !selectedDiscoveryRunId;
  // A Find leads run's page: the Leads screen narrowed to the leads that run produced.
  const runPageId = isGlobalResultsView && openRunId ? openRunId : "";
  const runPageRun = runPageId ? specRuns.find((run) => run.id === runPageId) : undefined;
  const isOverview = activeScreen === "audiences";
  const canChooseAllProducts = isOverview || (isGlobalResultsView && !runPageId);
  const allProductsSelected = canChooseAllProducts && showAllProducts;
  const leadProductId = allProductsSelected ? "" : selectedProductId;
  const countsByProduct = workspaceOverview?.counts_by_product;
  const overviewLeadCounts = allProductsSelected ? workspaceOverview?.counts
    : countsByProduct && (countsByProduct[leadProductId] ?? EMPTY_LEAD_COUNTS);
  const hasLeadScope = allProductsSelected || Boolean(leadProductId);
  const leadCounts = hasLeadScope ? overviewLeadCounts
    ?? (workspaceLeadPageProductId === leadProductId ? workspaceLeadPage?.counts : undefined)
    ?? (fallbackLeadCounts?.productId === leadProductId ? fallbackLeadCounts.counts : undefined) : undefined;
  // Older saved searches plus Find leads runs, the same rows the Overview page lists.
  const overviewRunCount = (workspaceOverview?.runs ?? []).filter((row) =>
    allProductsSelected || row.product_id === leadProductId).length;
  const savedSearchCount = loading ? (workspaceOverview ? workspaceOverview.audiences.filter((row) =>
    allProductsSelected || row.product_id === leadProductId).length + overviewRunCount : undefined)
    : (allProductsSelected ? territories.length : productProfiles.length) + overviewRunCount;
  const savedSearchLabel = savedSearchCount === undefined ? undefined
    : `${savedSearchCount} ${savedSearchCount === 1 ? "search" : "searches"}`;
  const needsLeadCountFallback = Boolean(hasLeadScope && activeProducts.length && (workspaceOverview || error) &&
    !leadCounts && !isGlobalResultsView && !isTraceRoute);
  const leadWorkflowItems: Array<{ id: LeadWorkflowView; label: string; count?: number; icon: ReactNode }> = [
    {
      id: "inbox",
      label: "Leads",
      count: leadCounts?.leads,
      icon: <List size={17} />,
    },
    {
      id: "shortlisted",
      label: "Shortlisted",
      count: leadCounts?.shortlisted,
      icon: <Star size={17} />,
    },
    {
      id: "contacted",
      label: "Contacted",
      count: leadCounts?.contacted,
      icon: <Send size={17} />,
    },
    {
      id: "dismissed",
      label: "Dismissed",
      count: leadCounts?.dismissed,
      icon: <CircleX size={17} />,
    },
  ];
  const sidebarFolders = useMemo(() => {
    const groups: SidebarFolder[] = audienceFolders.map((folder) => ({
      id: folder.id, name: folder.name, folder, runs: [],
      profiles: productProfiles.filter((profile) => profile.folder_id === folder.id),
    }));
    // The server files a run that found leads into its audiences' folder when it finishes.
    const byId = new Map(groups.map((group) => [group.id, group]));
    for (const run of specRuns) {
      const folderId = run.source_inputs?.folder_id;
      if (typeof folderId === "string") byId.get(folderId)?.runs.push(run);
    }
    const latest = (group: SidebarFolder) => Math.max(0,
      ...group.runs.map((run) => Date.parse(run.created_at)),
      ...group.profiles.map((profile) => Date.parse(profile.updated_at)));
    return groups.sort((left, right) => latest(right) - latest(left));
  }, [audienceFolders, productProfiles, specRuns]);
  const searchHistory = useMemo(() => [
    ...specRuns.map((run) => ({ kind: "run" as const, key: run.id, at: run.created_at, run })),
    ...productProfiles.map((profile) => ({ kind: "profile" as const, key: profile.id, at: profile.updated_at, profile })),
    ...savedPromptSearches.map((run) => ({ kind: "prompt" as const, key: run.id, at: run.created_at, run })),
  ].sort((left, right) => Date.parse(right.at) - Date.parse(left.at)), [productProfiles, savedPromptSearches, specRuns]);
  const folderPages = Math.max(1, Math.ceil(sidebarFolders.length / SIDEBAR_PAGE_SIZE));
  const historyPages = Math.max(1, Math.ceil(searchHistory.length / SIDEBAR_PAGE_SIZE));
  const shownFolderPage = Math.min(folderPage, folderPages - 1);
  const shownHistoryPage = Math.min(historyPage, historyPages - 1);
  useEffect(() => { setFolderPage(0); setHistoryPage(0); }, [selectedProductId]);
  const reuseRunSettings = async (run: DiscoveryRun) => {
    setRunMenuId("");
    if (!selectedProductId) return;
    try {
      const current = await territoryApi.getSearchSpec(selectedProductId);
      await territoryApi.restoreSearchSpec(selectedProductId, current.version, run.id);
      startNewAudience();
      showToast({ title: "Search settings loaded", message: "Review them in Find leads, then run the search.", tone: "green" });
    } catch (cause) {
      showToast({ title: "Couldn’t load these settings", message: cause instanceof Error ? cause.message : String(cause), tone: "red" });
    }
  };
  const bumpLeadList = useCallback(() => setLeadListRequestId((requestId) => requestId + 1), []);
  const stopSpecRun = async (run: DiscoveryRun) => {
    try {
      await territoryApi.pauseDiscoveryRun(run.id);
      await refreshDiscoveryRuns();
    } catch (cause) {
      showToast({ title: "Couldn’t stop this search", message: cause instanceof Error ? cause.message : String(cause), tone: "red" });
    }
  };
  // A run opened from the Overview of another product may not be listed yet.
  useEffect(() => {
    if (runPageId && !runPageRun) void refreshDiscoveryRuns().catch(() => {});
  }, [runPageId, runPageRun, refreshDiscoveryRuns]);
  const openWorkflowView = (nextView: LeadWorkflowView) => {
    visitHandled.current = true;
    setOpenRunId("");
    setNewLeadsSince(undefined);
    setLeadWorkflowView(nextView);
    setLeadListRequestId((requestId) => requestId + 1);
    setSelectedProfileId("");
    setSelectedDiscoveryRunId("");
    selectScreen("results");
    setMobileRailOpen(false);
  };

  const openSpecRun = (runId: string) => {
    visitHandled.current = true;
    setNewLeadsSince(undefined);
    setShowAllProducts(false);
    setRunMenuId("");
    setRunView("all");
    setLeadListRequestId((requestId) => requestId + 1);
    setSelectedProfileId("");
    setSelectedDiscoveryRunId("");
    setOpenRunId(runId);
    selectScreen("results");
    setMobileRailOpen(false);
  };

  const openAudienceOverview = () => {
    visitHandled.current = true;
    setOpenRunId("");
    setSelectedProfileId("");
    setSelectedDiscoveryRunId("");
    setViewMode("audiences");
    setMobileRailOpen(false);
  };

  const openAudienceProfile = (profile: Territory) => {
    visitHandled.current = true;
    setOpenRunId("");
    setShowAllProducts(false);
    setAudienceMenuId("");
    setFolderMenuId("");
    setLeadWorkflowView("inbox");
    setMobileRailOpen(false);
    void selectProfile(profile.id)
      .then((selected) => { if (selected) setViewMode("auto"); })
      .catch((cause) => showToast({
        title: "Saved search could not be opened",
        message: cause instanceof Error ? cause.message : String(cause),
        tone: "red",
      }));
  };

  const returnToApp = () => {
    window.history.pushState(null, "", "/app");
    setRoutePath("/app");
  };

  const startNewAudience = (folderId = "", savedRunId?: string, chatId?: string) => {
    visitHandled.current = true;
    setOpenRunId("");
    setNewLeadsSince(undefined);
    if (isTraceRoute) returnToApp();
    setShowAllProducts(false);
    setMobileRailOpen(false);
    setIsCreatingProduct(false);
    setViewMode("overview");
    setSelectedProfileId("");
    setSelectedDiscoveryRunId("");
    setAudienceMenuId("");
    setFolderMenuId("");
    setNewAudienceFolderId(folderId);
    setSavedPromptRunId(savedRunId);
    setSavedSearchChatId(chatId);
    setSearchViewKey((value) => value + 1);
  };

  const selectScreen = (screen: AppViewMode) => {
    if (isTraceRoute) returnToApp();
    setViewMode(screen);
    setMobileRailOpen(false);
  };

  const handleRenameAudience = async (profile: Territory, label: string) => {
    await renameProfile(profile.id, label);
    setRenameAudience(null);
    showToast({ title: "Search renamed", tone: "green" });
  };

  const handleDeleteAudience = async (profile: Territory) => {
    await deleteProfile(profile.id);
    setDeleteAudience(null);
    if (selectedProfileId === profile.id) {
      setSelectedProfileId("");
      setSelectedDiscoveryRunId("");
      setViewMode("audiences");
    }
    showToast({
      title: "Search deleted",
      message: `${profile.label} was removed.`,
      tone: "green",
    });
  };

  const resetSettingsScroll = () => {
    contentRef.current?.scrollTo({ top: 0 });
    if (window.scrollY) window.scrollTo({ top: 0 });
  };

  const selectSettingsSection = (section: SettingsSection) => {
    setAccountSection(section);
    selectScreen("account");
    resetSettingsScroll();
  };

  const openSettings = (section?: SettingsSection) => {
    if (!accountSettingsOpen) settingsReturnView.current = viewMode;
    if (section) setAccountSection(section);
    selectScreen("account");
    resetSettingsScroll();
  };

  const backFromSettings = () => {
    selectScreen(settingsReturnView.current);
    resetSettingsScroll();
  };

  const openProfile = () => {
    setMobileRailOpen(false);
    if (onManageProfile) onManageProfile();
    else setLocalProfileOpen(true);
  };

  const signOut = async () => {
    if (!onSignOut || signingOut) return;
    setSigningOut(true);
    try {
      await onSignOut();
    } catch (cause) {
      showToast({
        title: "Could not sign out",
        message: cause instanceof Error ? cause.message : undefined,
        tone: "red",
      });
    } finally {
      setSigningOut(false);
    }
  };

  const changeActiveProduct = (productId: string) => {
    visitHandled.current = true;
    setNewLeadsSince(undefined);
    setShowAllProducts(false);
    if (productId === selectedProductId) return;
    setOpenRunId("");
    setSelectedProductId(productId);
    setSelectedProfileId("");
    setSelectedDiscoveryRunId("");
    setNewAudienceFolderId("");
    setSavedPromptRunId(undefined);
    setSavedSearchChatId(undefined);
    if (activeScreen === "results") setViewMode("results");
  };

  const loadWorkspaceBusinessesForExport = useCallback(async () => {
    const [active, dismissed] = await Promise.all([
      territoryApi.getAllWorkspaceLeads({ view: "all" }),
      territoryApi.getAllWorkspaceLeads({ view: "dismissed" }),
    ]);
    return [...active, ...dismissed];
  }, [territoryApi]);

  useEffect(() => {
    if (!error) return;
    showToast({ title: "Request failed", message: error, tone: "red" });
  }, [error, showToast]);

  useEffect(() => {
    if (!needsLeadCountFallback) return;
    let active = true;
    void territoryApi.getWorkspaceLeads({ productId: leadProductId || undefined, limit: 1 }).then(
      ({ counts }) => {
        if (active) setFallbackLeadCounts({ productId: leadProductId, counts });
      },
      () => {},
    );
    return () => { active = false; };
  }, [leadProductId, needsLeadCountFallback, territoryApi]);

  useEffect(() => {
    const handlePopState = () => setRoutePath(window.location.pathname);
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    writeStoredValue(visitStorageKey, new Date().toISOString());
  }, [visitStorageKey]);

  useEffect(() => {
    if (loading || !selectedProductId || !previousVisit || visitHandled.current || accountSettingsOpen || isTraceRoute) return;
    let active = true;
    void territoryApi.getWorkspaceLeads({
      productId: selectedProductId, view: "inbox", createdAfter: previousVisit, limit: 1,
    }).then((page) => {
      if (!active || visitHandled.current) return;
      visitHandled.current = true;
      if (!page.total) return;
      setSelectedProfileId("");
      setSelectedDiscoveryRunId("");
      setShowAllProducts(false);
      setLeadWorkflowView("inbox");
      setNewLeadsSince(previousVisit);
      setViewMode("results");
    }).catch(() => { if (active) visitHandled.current = true; });
    return () => { active = false; };
  }, [
    accountSettingsOpen, isTraceRoute, loading, previousVisit, selectedProductId, setSelectedDiscoveryRunId,
    setSelectedProfileId, territoryApi,
  ]);

  useEffect(() => {
    if (loading || products.length || accountSettingsOpen || localStorage.getItem(onboardingStorageKey) === "dismissed") return;
    setIsCreatingProduct(true);
  }, [loading, onboardingStorageKey, products.length, accountSettingsOpen]);

  useEffect(() => {
    if (!profileBatch || profileBatch.audience.id !== selectedProfileId) return;
    setViewMode("auto");
  }, [
    profileBatch?.audience_run_id,
    profileBatch?.outreach_campaign_id,
    profileBatch?.audience.id,
    selectedProfileId,
  ]);

  useEffect(() => {
    writeStoredValue(navigationStorageKey, viewMode === "overview" ? "audiences" : viewMode);
  }, [navigationStorageKey, viewMode]);

  useEffect(() => {
    writeStoredValue(workflowStorageKey, leadWorkflowView);
  }, [leadWorkflowView, workflowStorageKey]);

  useEffect(() => {
    writeStoredValue(accountStorageKey, accountSection);
  }, [accountSection, accountStorageKey]);

  useEffect(() => {
    writeStoredDimension("scoutlead:rail-width", railWidth);
  }, [railWidth]);

  const railStyle = {
    "--rail-width": `${railWidth}px`,
  } as CSSProperties;
  const productControl = activeProducts.length ? (
    <ProductSwitcher products={activeProducts}
      selectedId={leadProductId}
      allowAllProducts={canChooseAllProducts}
      countsByProduct={countsByProduct} onSelect={(productId) => {
        if (productId) changeActiveProduct(productId);
        else setShowAllProducts(true);
      }}
      onNewProduct={() => setIsCreatingProduct(true)} onManageProducts={() => openSettings("products")} />
  ) : null;
  const settingsBackControl = settingsNavigationOpen ? (
    <button className="mobile-icon-button settings-back-button" type="button"
      aria-label="Back to workspace" title="Back to workspace" onClick={backFromSettings}>
      <ArrowLeft size={17} aria-hidden="true" />
      <span className="settings-back-label">Back to workspace</span>
      <span className="settings-back-short-label" aria-hidden="true">Back</span>
    </button>
  ) : null;
  const headerAction = settingsNavigationOpen ? (
    accountSection === "products" ? (
      <button className="secondary settings-add-product" type="button" onClick={() => setIsCreatingProduct(true)}>
        <Plus size={15} aria-hidden="true" /> Add product
      </button>
    ) : null
  ) : productControl;

  return (
    <div className={mobileRailOpen ? "console rail-open" : "console"}>
      <header className="mobile-topbar">
        <button
          aria-label={mobileRailOpen ? "Close menu" : "Open menu"}
          aria-expanded={mobileRailOpen}
          className="mobile-icon-button"
          type="button"
          onClick={() => setMobileRailOpen((open) => !open)}
        >
          <Menu size={18} />
        </button>
        {settingsBackControl}
        {!settingsNavigationOpen ? (
          <div className="mobile-brand">
            <span className="brand-mark">S</span>
            <strong>ScoutLead</strong>
          </div>
        ) : null}
        {headerAction}
      </header>

      {mobileRailOpen ? (
        <button
          aria-label="Close menu"
          className="mobile-rail-backdrop"
          type="button"
          onClick={() => setMobileRailOpen(false)}
        />
      ) : null}

      <button
        aria-label={mobileRailOpen ? "Close menu" : "Open menu"}
        className="detail-rail-menu-button"
        type="button"
        onClick={() => setMobileRailOpen((open) => !open)}
      >
        <Menu size={18} />
      </button>

      <aside className="rail" style={railStyle}>
        <div className="brand">
          <span className="brand-mark">S</span>
          <div className="brand-copy">
            <strong>ScoutLead</strong>
            <span>Discovery Console</span>
          </div>
        </div>

        {settingsNavigationOpen ? (
          <AccountSettingsNavigation section={accountSection} onSelect={selectSettingsSection}
            onExport={() => { setMobileRailOpen(false); setExportDialogOpen(true); }} />
        ) : (
          <>
            <button className="rail-new-audience" type="button" onClick={() => startNewAudience()}>
              <Plus size={16} />
              <span>Find leads</span>
            </button>

            <nav className="lead-workflow-nav" aria-label="Lead workflow">
              <div className="lead-workflow-links">
                <button
                  className={activeScreen === "audiences" ? "active" : ""}
                  aria-label={savedSearchLabel ? `Overview, ${savedSearchLabel}` : "Overview"}
                  title={savedSearchLabel ? `Overview (${savedSearchLabel})` : "Overview"}
                  type="button"
                  onClick={openAudienceOverview}
                >
                  <ChartPie size={17} />
                  <span>Overview</span>
                  <em aria-hidden="true">{savedSearchCount ?? "–"}</em>
                </button>
                {leadWorkflowItems.map((item) => (
                  <button
                    className={activeScreen === "results" && !runPageId && leadWorkflowView === item.id ? "active" : ""}
                    key={item.id}
                    aria-label={item.count === undefined ? item.label : `${item.label}, ${item.count}`}
                    aria-current={activeScreen === "results" && !runPageId && leadWorkflowView === item.id ? "page" : undefined}
                    title={item.count === undefined ? item.label : `${item.label} (${item.count})`}
                    type="button"
                    onClick={() => openWorkflowView(item.id)}
                  >
                    {item.icon}
                    <span>{item.label}</span>
                    <em aria-hidden="true">{item.count ?? "–"}</em>
                  </button>
                ))}
              </div>
              <div className="lead-workspace-list">
                {sidebarFolders.length ? <>
                  <div className="lead-workspace-heading">
                    <span>Folders</span>
                    <SidebarPager label="folders" page={shownFolderPage} pages={folderPages} onPage={setFolderPage} />
                  </div>
                  {sidebarFolders.slice(shownFolderPage * SIDEBAR_PAGE_SIZE, (shownFolderPage + 1) * SIDEBAR_PAGE_SIZE).map((group) => {
                    const containsSelected = group.profiles.some((profile) => profile.id === selectedProfileId)
                      || group.runs.some((run) => run.id === runPageId);
                    const explicitlySet = expandedFolders[group.id];
                    const open = explicitlySet === undefined ? containsSelected : explicitlySet;
                    const folder = group.folder;
                    return <section className="audience-folder" key={group.id}>
                      <div className="audience-folder-row">
                        <button aria-expanded={open} className={open ? "audience-folder-main is-open" : "audience-folder-main"} type="button" title={group.name} onClick={() => setExpandedFolders((current) => ({ ...current, [group.id]: !open }))}>
                          {open ? <FolderOpen size={15} /> : <Folder size={15} />}<span>{group.name}</span><em>{group.profiles.length + group.runs.length}</em>
                        </button>
                        <div className="audience-folder-actions"><button aria-expanded={folderMenuId === folder.id} aria-label={`Actions for ${folder.name}`} type="button" onClick={() => { setAudienceMenuId(""); setRunMenuId(""); setFolderMenuId((current) => current === folder.id ? "" : folder.id); }}><MoreVertical size={15} /></button>{folderMenuId === folder.id ? <div className="audience-sidebar-menu"><button type="button" onClick={() => { setFolderMenuId(""); setEditFolder(folder); }}><Pencil size={13} />Rename</button><button className="is-danger" type="button" onClick={() => { setFolderMenuId(""); setDeleteFolder(folder); }}><Trash2 size={13} />Delete</button></div> : null}</div>
                      </div>
                      <div className={open ? "audience-folder-children is-open" : "audience-folder-children"}><div className="audience-folder-children-inner">
                        {group.runs.map((run) => {
                          const menuKey = `folder:${group.id}:${run.id}`;
                          return <SpecRunSidebarRow key={run.id} run={run} inFolder
                            selected={runPageId === run.id}
                            menuOpen={runMenuId === menuKey}
                            onMenuToggle={() => { setAudienceMenuId(""); setFolderMenuId(""); setRunMenuId((current) => current === menuKey ? "" : menuKey); }}
                            onOpen={() => openSpecRun(run.id)}
                            onRename={() => { setRunMenuId(""); setRenameRun(run); }}
                            onReuse={() => void reuseRunSettings(run)} />;
                        })}
                        {group.profiles.map((profile) => {
                          const menuKey = `folder:${group.id}:${profile.id}`;
                          return <AudienceSidebarRow key={profile.id} menuOpen={audienceMenuId === menuKey} profile={profile} selected={profile.id === selectedProfileId} switching={switchingProfileId === profile.id} onDelete={() => { setAudienceMenuId(""); setDeleteAudience(profile); }} onMenuToggle={() => { setFolderMenuId(""); setRunMenuId(""); setAudienceMenuId((current) => current === menuKey ? "" : menuKey); }} onMove={() => { setAudienceMenuId(""); setMoveAudience(profile); }} onOpen={() => openAudienceProfile(profile)} onRename={() => { setAudienceMenuId(""); setRenameAudience(profile); }} />;
                        })}
                        {!group.runs.length && !group.profiles.length ? <small className="audience-folder-empty">No saved searches</small> : null}
                      </div></div>
                    </section>;
                  })}
                </> : null}
                <div className="lead-workspace-heading">
                  <span>History</span>
                  <SidebarPager label="history" page={shownHistoryPage} pages={historyPages} onPage={setHistoryPage} />
                </div>
                {searchHistory.slice(shownHistoryPage * SIDEBAR_PAGE_SIZE, (shownHistoryPage + 1) * SIDEBAR_PAGE_SIZE).map((item) => {
                  const menuKey = `history:${item.key}`;
                  if (item.kind === "run") {
                    return <SpecRunSidebarRow key={item.key} run={item.run}
                      selected={runPageId === item.run.id}
                      menuOpen={runMenuId === menuKey}
                      onMenuToggle={() => { setAudienceMenuId(""); setFolderMenuId(""); setRunMenuId((current) => current === menuKey ? "" : menuKey); }}
                      onOpen={() => openSpecRun(item.run.id)}
                      onRename={() => { setRunMenuId(""); setRenameRun(item.run); }}
                      onReuse={() => void reuseRunSettings(item.run)} />;
                  }
                  if (item.kind === "profile") {
                    const profile = item.profile;
                    return <AudienceSidebarRow key={item.key} menuOpen={audienceMenuId === menuKey} profile={profile} selected={profile.id === selectedProfileId} switching={switchingProfileId === profile.id} onDelete={() => { setAudienceMenuId(""); setDeleteAudience(profile); }} onMenuToggle={() => { setFolderMenuId(""); setRunMenuId(""); setAudienceMenuId((current) => current === menuKey ? "" : menuKey); }} onMove={() => { setAudienceMenuId(""); setMoveAudience(profile); }} onOpen={() => openAudienceProfile(profile)} onRename={() => { setAudienceMenuId(""); setRenameAudience(profile); }} />;
                  }
                  const run = item.run;
                  return <div className="audience-list-row" key={item.key}>
                    <button className={activeScreen === "overview" && savedPromptRunId === run.id
                      ? "audience-list-main active" : "audience-list-main"} type="button" title={run.name ?? undefined}
                      onClick={() => startNewAudience("", run.id)}>
                      <Users className="lead-workspace-icon" size={15} />
                      <span className="audience-list-copy"><strong>{run.name || "Saved search"}</strong><small>Prompt search</small></span>
                    </button>
                  </div>;
                })}
                {!searchHistory.length ? <p className="lead-workspace-empty">Searches you run from Find leads appear here.</p> : null}
              </div>
            </nav>
          </>
        )}

        <AccountMenu imageUrl={accountImageUrl} name={accountName} email={accountEmail}
          onSettings={openSettings} onProfile={openProfile} onSignOut={onSignOut && !signingOut ? signOut : undefined} />
        <ResizeHandle
          ariaLabel="Resize navigation width"
          axis="x"
          className="rail-width-resizer"
          defaultValue={RAIL_WIDTH_DEFAULT}
          max={RAIL_WIDTH_MAX}
          min={RAIL_WIDTH_MIN}
          onChange={setRailWidth}
          value={railWidth}
        />
      </aside>

      <section
        className={settingsNavigationOpen ? "main main-settings-screen main-account-settings" : "main"}
      >
        {isGlobalResultsView ? (
          <header className="desktop-account-bar workflow-account-bar">
            <div className="workflow-toolbar-slot" ref={setWorkflowToolbarHost} />
            {productControl}
          </header>
        ) : activeScreen !== "results" ? (
          <header className={settingsNavigationOpen ? "desktop-account-bar settings-app-bar" : "desktop-account-bar"}>
            {settingsBackControl}
            {activeScreen === "overview" || activeScreen === "audiences" ? (
              activeScreen === "audiences" ? (
                <div className="desktop-overview-context">
                  <span>{allProductsSelected ? "Workspace performance" : "Product performance"}</span>
                  <strong>Overview</strong>
                </div>
              ) : (
                newAudienceFolderId || selectedProfileId ? <nav aria-label="Search context" className="results-breadcrumb desktop-audience-context">
                  <span>Saved searches</span>
                  <span aria-hidden="true">/</span>
                  <strong>New search</strong>
                </nav> : <p className="desktop-find-leads-context" title={selectedProductName ? `Find leads for ${selectedProductName}` : undefined}>
                  Find leads{selectedProductName ? ` for ${selectedProductName}` : ""}
                </p>
              )
            ) : null}
            {headerAction}
          </header>
        ) : null}
        {loading && !isGlobalResultsView ? (
          <div className="loading-overlay" aria-live="polite">
            <div className="loading-indicator">
              <span className="sl-spin" />
              Loading
            </div>
          </div>
        ) : null}
        <main className="content" ref={contentRef}>
          {isTraceRoute ? (
            <TraceDebugScreen onExit={returnToApp} />
          ) : accountSettingsOpen ? (
            <AccountSettingsScreen section={accountSection} />
          ) : !activeProducts.length && !isGlobalResultsView ? (
            <FirstRunWorkspace
              onOpenDemo={() => window.open("/#lead-proof", "_blank", "noopener,noreferrer")}
              onSetUp={() => setIsCreatingProduct(true)}
            />
          ) : (
            renderScreen(
              activeScreen,
              {
                listRequestId: leadListRequestId,
                leadProductId: leadProductId || undefined,
                newLeadsSince,
                onShowAllLeads: () => setNewLeadsSince(undefined),
                view: runPageId ? runView : leadWorkflowView,
                onViewChange: runPageId
                  ? (view) => setRunView(view === "dismissed" ? "dismissed" : "all")
                  : setLeadWorkflowView,
                runEmpty: runPageRun ? runEmptyCopy(runPageRun, runView) : undefined,
                accountControl: isGlobalResultsView ? undefined : productControl,
                toolbarHost: isGlobalResultsView ? workflowToolbarHost : undefined,
                runId: runPageId || undefined,
                runHeader: runPageId ? (runPageRun ? <SearchRunHeader run={runPageRun}
                  counts={workspaceLeadPageProductId === `run:${runPageId}` ? workspaceLeadPage?.counts : undefined}
                  onPoll={refreshDiscoveryRuns} onMatchedChange={bumpLeadList}
                  onStop={() => stopSpecRun(runPageRun)}
                  onEditAndRun={() => reuseRunSettings(runPageRun)}
                  onRename={() => setRenameRun(runPageRun)} />
                  : <p className="search-run-loading" role="status">Loading this search…</p>) : undefined,
              },
              {
                defaultFolderId: newAudienceFolderId,
                savedRunId: savedPromptRunId,
                savedChatId: savedSearchChatId,
                searchViewKey,
                overviewProductId: leadProductId || undefined,
                onOpenLeads: () => openWorkflowView("inbox"),
                onOpenRun: (runId, productId) => {
                  changeActiveProduct(productId);
                  openSpecRun(runId);
                },
                onRunStarted: openSpecRun,
                onOpenAudience: (audienceId, productId) => {
                  changeActiveProduct(productId);
                  setLeadWorkflowView("inbox");
                  void selectProfile(audienceId)
                    .then((selected) => { if (selected) setViewMode("auto"); })
                    .catch((cause) => showToast({
                      title: "Saved search could not be opened",
                      message: cause instanceof Error ? cause.message : String(cause),
                      tone: "red",
                    }));
                },
              },
            )
          )}
        </main>
      </section>

      {isCreatingProduct ? (
        <AddProductDialog
          onboarding={!products.length}
          products={products}
          onPreview={(link) => territoryApi.previewProductWebsite(link)}
          onClose={() => setIsCreatingProduct(false)}
          onSkip={() => {
            localStorage.setItem(onboardingStorageKey, "dismissed");
            setIsCreatingProduct(false);
          }}
          onCreate={async (input) => {
            const created = await createProduct(input);
            if (created) {
              localStorage.removeItem(onboardingStorageKey);
              setSelectedProductId(created.id);
              startNewAudience();
            }
            return created;
          }}
        />
      ) : null}
      {localProfileOpen ? (
        <Modal title="Profile" onClose={() => setLocalProfileOpen(false)}>
          <dl className="account-profile">
            {accountName ? <div><dt>Name</dt><dd>{accountName}</dd></div> : null}
            <div><dt>Sign-in email</dt><dd>{accountEmail || "Local session"}</dd></div>
          </dl>
        </Modal>
      ) : null}
      {exportDialogOpen ? (
        <ExportBusinessesDialog
          suggestedName={defaultExportFileName("ScoutLead workspace")}
          scope="Leads, Shortlisted, Contacted, and Dismissed"
          loadBusinesses={loadWorkspaceBusinessesForExport}
          onClose={() => setExportDialogOpen(false)}
        />
      ) : null}
      {renameRun ? (
        <RenameRunDialog
          run={renameRun}
          onClose={() => setRenameRun(null)}
          onRename={async (name) => {
            await territoryApi.updateDiscoveryRun(renameRun.id, { name });
            await refreshDiscoveryRuns();
            setRenameRun(null);
            showToast({ title: "Search renamed", tone: "green" });
          }}
        />
      ) : null}
      {renameAudience ? (
        <RenameAudienceDialog
          audience={renameAudience}
          onClose={() => setRenameAudience(null)}
          onRename={handleRenameAudience}
        />
      ) : null}
      {deleteAudience ? (
        <DeleteAudienceDialog
          audience={deleteAudience}
          onClose={() => setDeleteAudience(null)}
          onDelete={handleDeleteAudience}
        />
      ) : null}
      {editFolder ? (
        <FolderEditorDialog
          folder={editFolder === "new" ? null : editFolder}
          onClose={() => setEditFolder(null)}
          onSave={async (name) => {
            if (editFolder === "new") {
              const created = await createAudienceFolder(name);
              setExpandedFolders((current) => ({ ...current, [created.id]: true }));
            } else {
              await renameAudienceFolder(editFolder.id, name);
            }
            setEditFolder(null);
          }}
        />
      ) : null}
      {deleteFolder ? (
        <DeleteFolderDialog
          folder={deleteFolder}
          onClose={() => setDeleteFolder(null)}
          onDelete={async () => {
            await deleteAudienceFolder(deleteFolder.id);
            setDeleteFolder(null);
            showToast({ title: "Folder deleted", message: "Its saved searches are now unfiled.", tone: "green" });
          }}
        />
      ) : null}
      {moveAudience ? (
        <MoveAudienceDialog
          audience={moveAudience}
          folders={audienceFolders}
          onClose={() => setMoveAudience(null)}
          onMove={async (folderId) => {
            await updateProfile(moveAudience.id, { folder_id: folderId || null });
            setMoveAudience(null);
            showToast({ title: folderId ? "Search moved" : "Search removed from folder", tone: "green" });
          }}
        />
      ) : null}
    </div>
  );
}

function AudienceSidebarRow({
  menuOpen,
  onDelete,
  onMenuToggle,
  onMove,
  onOpen,
  onRename,
  profile,
  selected,
  switching,
}: {
  menuOpen: boolean;
  onDelete: () => void;
  onMenuToggle: () => void;
  onMove: () => void;
  onOpen: () => void;
  onRename: () => void;
  profile: Territory;
  selected: boolean;
  switching: boolean;
}) {
  const { menuButtonRef, menuRef, menuStyle } = useSidebarMenu(menuOpen, onMenuToggle);

  return <div className="audience-list-row">
    <button className={`audience-list-main ${selected ? "active" : ""}`} aria-label={profile.label} title={profile.label} type="button" onClick={onOpen}>
      {switching ? <LoaderCircle className="lead-workspace-icon sl-spin-icon" size={15} /> : <Users className="lead-workspace-icon" size={15} />}
      <span className="audience-list-copy"><strong>{profile.label}</strong><small>{profile.locations?.length ? (profile.locations.length === 1 ? profile.locations[0].label : `${profile.locations.length} cities`) : `${profile.place_label || profile.city} · ${profile.radius_km} km`}</small></span>
    </button>
    <div className="audience-row-actions">
      <button ref={menuButtonRef} aria-expanded={menuOpen} aria-label={`Actions for ${profile.label}`} type="button" onClick={onMenuToggle}><MoreVertical size={15} /></button>
      {menuOpen ? createPortal(
        <div ref={menuRef} className="audience-sidebar-menu" style={menuStyle}>
          <button aria-label={`Move ${profile.label}`} type="button" onClick={onMove}><Folder size={13} />Move</button>
          <button aria-label={`Rename ${profile.label}`} type="button" onClick={onRename}><Pencil size={13} />Rename</button>
          <button aria-label={`Delete ${profile.label}`} className="is-danger" type="button" onClick={onDelete}><Trash2 size={13} />Delete</button>
        </div>,
        document.body,
      ) : null}
    </div>
  </div>;
}

function useSidebarMenu(menuOpen: boolean, onMenuToggle: () => void) {
  const menuButtonRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [menuStyle, setMenuStyle] = useState<CSSProperties>({});

  useLayoutEffect(() => {
    if (!menuOpen) return undefined;
    const positionMenu = () => {
      const button = menuButtonRef.current;
      if (!button) return;
      const rect = button.getBoundingClientRect();
      const viewportGutter = 8;
      const menuGap = 4;
      const menuWidth = menuRef.current?.offsetWidth || 150;
      const menuHeight = menuRef.current?.offsetHeight || 110;
      const spaceBelow = window.innerHeight - rect.bottom - viewportGutter;
      const openAbove = spaceBelow < menuHeight + menuGap && rect.top > spaceBelow;
      const preferredTop = openAbove
        ? rect.top - menuHeight - menuGap
        : rect.bottom + menuGap;
      setMenuStyle({
        position: "fixed",
        top: Math.min(
          Math.max(viewportGutter, preferredTop),
          Math.max(viewportGutter, window.innerHeight - menuHeight - viewportGutter),
        ),
        left: Math.min(
          Math.max(viewportGutter, rect.right - menuWidth),
          Math.max(viewportGutter, window.innerWidth - menuWidth - viewportGutter),
        ),
        right: "auto",
      });
    };
    positionMenu();
    // A fixed-position portal does not scroll with the row it belongs to;
    // closing on scroll avoids the menu visually detaching from its button.
    const scrollParent = menuButtonRef.current?.closest(".lead-workspace-list");
    scrollParent?.addEventListener("scroll", onMenuToggle, { passive: true });
    window.addEventListener("resize", positionMenu);
    return () => {
      scrollParent?.removeEventListener("scroll", onMenuToggle);
      window.removeEventListener("resize", positionMenu);
    };
  }, [menuOpen, onMenuToggle]);
  return { menuButtonRef, menuRef, menuStyle };
}

const SIDEBAR_PAGE_SIZE = 6;

type SidebarFolder = {
  id: string;
  name: string;
  folder: AudienceFolder;
  profiles: Territory[];
  runs: DiscoveryRun[];
};

function SidebarPager({ label, page, pages, onPage }: {
  label: string;
  page: number;
  pages: number;
  onPage: (page: number) => void;
}) {
  if (pages <= 1) return null;
  return <div className="sidebar-pager">
    <button type="button" aria-label={`Previous ${label} page`} disabled={page === 0} onClick={() => onPage(page - 1)}>
      <ChevronLeft size={13} /></button>
    <span aria-live="polite">{page + 1}/{pages}</span>
    <button type="button" aria-label={`Next ${label} page`} disabled={page >= pages - 1} onClick={() => onPage(page + 1)}>
      <ChevronRight size={13} /></button>
  </div>;
}

function SpecRunSidebarRow({
  inFolder = false, menuOpen, onMenuToggle, onOpen, onRename, onReuse, run, selected,
}: {
  inFolder?: boolean;
  menuOpen: boolean;
  onMenuToggle: () => void;
  onOpen: () => void;
  onRename: () => void;
  onReuse: () => void;
  run: DiscoveryRun;
  selected: boolean;
}) {
  const { menuButtonRef, menuRef, menuStyle } = useSidebarMenu(menuOpen, onMenuToggle);
  const { matched, label, tone, state } = specRunState(run);
  const places = Array.isArray(run.source_inputs?.search_places)
    ? (run.source_inputs.search_places as string[]).map((place) => place.split(",")[0]) : [];
  const when = new Date(run.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const name = run.name || "Search";
  const where = places.slice(0, 2).join(", ") + (places.length > 2 ? ` +${places.length - 2}` : "");
  // Inside a folder the folder already names the audiences, so the row names where and when.
  const title = inFolder ? where || when : name;
  const detail = inFolder ? (where ? when : label) : [where, when].filter(Boolean).join(" · ");
  return <div className="audience-list-row spec-run-row">
    <button className={`audience-list-main ${selected ? "active" : ""}`} aria-label={`${name}, ${label}, ${matched} matched`}
      title={`${name}\n${label} · ${matched} matched`} type="button" onClick={onOpen}>
      {state === "running" ? <LoaderCircle className="lead-workspace-icon sl-spin-icon" size={15} />
        : <span className={`spec-run-dot is-${tone}`} aria-hidden="true" />}
      <span className="audience-list-copy"><strong>{title}</strong><small>{detail}</small></span>
      <em className="spec-run-count" aria-hidden="true">{matched}</em>
    </button>
    <div className="audience-row-actions">
      <button ref={menuButtonRef} aria-expanded={menuOpen} aria-label={`Actions for ${name}`} type="button" onClick={onMenuToggle}><MoreVertical size={15} /></button>
      {menuOpen ? createPortal(
        <div ref={menuRef} className="audience-sidebar-menu" style={menuStyle}>
          <button type="button" onClick={onReuse}><RotateCcw size={13} />Use these settings</button>
          <button type="button" onClick={onRename}><Pencil size={13} />Rename</button>
        </div>,
        document.body,
      ) : null}
    </div>
  </div>;
}

function RenameRunDialog({ run, onClose, onRename }: {
  run: DiscoveryRun;
  onClose: () => void;
  onRename: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(run.name ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const cleaned = name.trim();
  return <Modal title="Rename search" onClose={onClose}>
    <form className="audience-dialog-form" onSubmit={async (event) => {
      event.preventDefault();
      if (!cleaned || cleaned === run.name || saving) return;
      setSaving(true);
      setError("");
      try {
        await onRename(cleaned);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Couldn’t rename this search.");
      } finally {
        setSaving(false);
      }
    }}>
      <label className="field">
        <span>Search name</span>
        <input autoFocus maxLength={230} value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      {error ? <p role="alert" className="audience-row-error">{error}</p> : null}
      <div className="dialog-actions">
        <button className="secondary" type="button" onClick={onClose}>Cancel</button>
        <button className="runbtn" disabled={!cleaned || cleaned === run.name || saving} type="submit">
          {saving ? "Saving…" : "Rename"}</button>
      </div>
    </form>
  </Modal>;
}

function FirstRunWorkspace({
  onOpenDemo,
  onSetUp,
}: {
  onOpenDemo: () => void;
  onSetUp: () => void;
}) {
  return (
    <section className="first-run-workspace">
      <span className="first-run-kicker">Start with your offer</span>
      <h1>Define the businesses you can help.</h1>
      <p>
        Add your business details so ScoutLead can connect your services to observable business opportunities.
      </p>
      <div className="first-run-actions">
        <button className="runbtn" type="button" onClick={onSetUp}>
          Set up ScoutLead <ArrowRight size={15} />
        </button>
        <button className="secondary" type="button" onClick={onOpenDemo}>
          <PlayCircle size={15} /> View demo workflow
        </button>
      </div>
    </section>
  );
}

function ResizeHandle({
  ariaLabel,
  axis,
  className = "",
  defaultValue,
  direction = 1,
  max,
  min,
  onChange,
  value,
}: {
  ariaLabel: string;
  axis: "x" | "y";
  className?: string;
  defaultValue: number;
  direction?: 1 | -1;
  max: number | (() => number);
  min: number;
  onChange: (value: number) => void;
  value: number;
}) {
  const dragStart = useRef<{ coordinate: number; value: number } | null>(null);
  const resolvedMax = () => Math.max(min, typeof max === "function" ? max() : max);
  const updateValue = (nextValue: number) => {
    onChange(Math.round(Math.min(resolvedMax(), Math.max(min, nextValue))));
  };
  const coordinate = (event: ReactPointerEvent<HTMLDivElement>) =>
    axis === "x" ? event.clientX : event.clientY;

  const startDragging = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragStart.current = { coordinate: coordinate(event), value };
    document.body.classList.add("is-resizing-navigation");
  };

  const stopDragging = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    dragStart.current = null;
    document.body.classList.remove("is-resizing-navigation");
  };

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const decrementKey = axis === "x" ? "ArrowLeft" : "ArrowUp";
    const incrementKey = axis === "x" ? "ArrowRight" : "ArrowDown";
    if (![decrementKey, incrementKey, "Home"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") {
      updateValue(defaultValue);
      return;
    }
    const physicalDelta = event.key === incrementKey ? 1 : -1;
    updateValue(value + physicalDelta * direction * (event.shiftKey ? 24 : 8));
  };

  return (
    <div
      aria-label={ariaLabel}
      aria-orientation={axis === "x" ? "vertical" : "horizontal"}
      aria-valuemax={resolvedMax()}
      aria-valuemin={min}
      aria-valuenow={value}
      className={["navigation-resizer", axis === "x" ? "is-vertical" : "is-horizontal", className]
        .filter(Boolean)
        .join(" ")}
      role="separator"
      tabIndex={0}
      title={`${ariaLabel}. Double-click to reset.`}
      onDoubleClick={() => updateValue(defaultValue)}
      onKeyDown={handleKeyDown}
      onLostPointerCapture={() => {
        dragStart.current = null;
        document.body.classList.remove("is-resizing-navigation");
      }}
      onPointerDown={startDragging}
      onPointerMove={(event) => {
        if (!dragStart.current) return;
        const delta = (coordinate(event) - dragStart.current.coordinate) * direction;
        updateValue(dragStart.current.value + delta);
      }}
      onPointerUp={stopDragging}
    />
  );
}

function resolveActiveScreen(
  viewMode: AppViewMode,
  hasSelectedRun: boolean,
): Screen {
  if (viewMode !== "auto") return viewMode;
  return hasSelectedRun ? "results" : "audiences";
}

function FolderEditorDialog({
  folder,
  onClose,
  onSave,
}: {
  folder: AudienceFolder | null;
  onClose: () => void;
  onSave: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(folder?.name || "");
  const [saving, setSaving] = useState(false);
  const cleaned = name.trim();
  return <Modal title={folder ? "Rename folder" : "New folder"} onClose={onClose}>
    <form className="audience-dialog-form" onSubmit={async (event) => { event.preventDefault(); if (!cleaned || saving) return; setSaving(true); try { await onSave(cleaned); } finally { setSaving(false); } }}>
      <label><span>Folder name</span><input autoFocus maxLength={100} placeholder="For example, Roofers" value={name} onChange={(event) => setName(event.target.value)} /></label>
      <div className="dialog-actions audience-dialog-actions"><button className="secondary" type="button" onClick={onClose}>Cancel</button><button className="runbtn" disabled={!cleaned || saving} type="submit">{saving ? "Saving…" : folder ? "Save" : <><Plus size={14} />Create folder</>}</button></div>
    </form>
  </Modal>;
}

function DeleteFolderDialog({ folder, onClose, onDelete }: { folder: AudienceFolder; onClose: () => void; onDelete: () => Promise<void> }) {
  const [deleting, setDeleting] = useState(false);
  return <Modal title="Delete folder" onClose={onClose}>
    <div className="audience-delete-dialog"><p>Delete <strong>{folder.name}</strong>? Its saved searches will remain available outside folders.</p><div className="dialog-actions audience-dialog-actions"><button className="secondary" type="button" onClick={onClose}>Cancel</button><button className="danger" disabled={deleting} type="button" onClick={async () => { setDeleting(true); try { await onDelete(); } finally { setDeleting(false); } }}>{deleting ? "Deleting…" : "Delete folder"}</button></div></div>
  </Modal>;
}

function MoveAudienceDialog({ audience, folders, onClose, onMove }: { audience: Territory; folders: AudienceFolder[]; onClose: () => void; onMove: (folderId: string) => Promise<void> }) {
  const [folderId, setFolderId] = useState(audience.folder_id || "");
  const [saving, setSaving] = useState(false);
  return <Modal title="Move search" onClose={onClose}>
    <form className="audience-dialog-form" onSubmit={async (event) => { event.preventDefault(); setSaving(true); try { await onMove(folderId); } finally { setSaving(false); } }}>
      <p>Choose where <strong>{audience.label}</strong> appears in the sidebar.</p>
      <label><span>Folder</span><select value={folderId} onChange={(event) => setFolderId(event.target.value)}><option value="">No folder</option>{folders.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}</select></label>
      <div className="dialog-actions audience-dialog-actions"><button className="secondary" type="button" onClick={onClose}>Cancel</button><button className="runbtn" disabled={saving || folderId === (audience.folder_id || "")} type="submit">{saving ? "Moving…" : "Move"}</button></div>
    </form>
  </Modal>;
}

function RenameAudienceDialog({
  audience,
  onClose,
  onRename,
}: {
  audience: Territory;
  onClose: () => void;
  onRename: (audience: Territory, label: string) => Promise<void>;
}) {
  const [label, setLabel] = useState(audience.label);
  const [saving, setSaving] = useState(false);
  const cleanedLabel = label.trim();

  return (
    <Modal title="Rename search" onClose={onClose}>
      <form
        className="audience-dialog-form"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!cleanedLabel || cleanedLabel === audience.label || saving) return;
          setSaving(true);
          try {
            await onRename(audience, cleanedLabel);
          } finally {
            setSaving(false);
          }
        }}
      >
        <label className="field">
          <span>Search name</span>
          <input
            autoFocus
            maxLength={255}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
          />
        </label>
        <div className="dialog-actions">
          <button className="secondary" type="button" onClick={onClose}>Cancel</button>
          <button
            className="runbtn"
            disabled={!cleanedLabel || cleanedLabel === audience.label || saving}
            type="submit"
          >
            {saving ? "Saving..." : "Save name"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function DeleteAudienceDialog({
  audience,
  onClose,
  onDelete,
}: {
  audience: Territory;
  onClose: () => void;
  onDelete: (audience: Territory) => Promise<void>;
}) {
  const [deleting, setDeleting] = useState(false);
  return (
    <Modal title="Delete search" onClose={onClose}>
      <div className="audience-delete-dialog">
        <p>
          Remove <strong>{audience.label}</strong>? Existing lead history will be retained.
        </p>
        <div className="dialog-actions">
          <button className="secondary" type="button" onClick={onClose}>Cancel</button>
          <button
            className="danger"
            disabled={deleting}
            type="button"
            onClick={async () => {
              if (deleting) return;
              setDeleting(true);
              try {
                await onDelete(audience);
              } finally {
                setDeleting(false);
              }
            }}
          >
            <Trash2 size={14} />
            {deleting ? "Deleting..." : "Delete search"}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function AddProductDialog({
  onboarding = false,
  products,
  onClose,
  onCreate,
  onPreview,
  onSkip,
}: {
  onboarding?: boolean;
  products: Product[];
  onClose: () => void;
  onCreate: (input: { product_name: string; product_description?: string; source_url?: string }) => Promise<Product | null>;
  onPreview: (link: string) => Promise<{ product_name: string; product_description: string }>;
  onSkip?: () => void;
}) {
  const [productName, setProductName] = useState("");
  const [description, setDescription] = useState("");
  const [link, setLink] = useState("");
  const [enterDetails, setEnterDetails] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const name = productName.trim();
  const duplicate = products.some((product) => !product.archived_at &&
    product.product_name.trim().toLowerCase() === name.toLowerCase());
  const canCreate = Boolean(name) && !duplicate && !creating && !previewing;

  return (
    <Modal className="add-product-modal" title="Add product"
      onClose={() => { if (!creating && !previewing) (onboarding && onSkip ? onSkip : onClose)(); }}>
      <form className="add-product-form" onSubmit={async (event) => {
        event.preventDefault();
        if (!enterDetails && link.trim() && !previewing) {
          setPreviewing(true);
          setError("");
          try {
            const preview = await onPreview(link.trim());
            setProductName(preview.product_name);
            setDescription(preview.product_description);
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : "Couldn’t read the product website.");
          } finally {
            setEnterDetails(true);
            setPreviewing(false);
          }
          return;
        }
        if (!canCreate) return;
        setCreating(true);
        setError("");
        try {
          const created = await onCreate({
            product_name: name,
            product_description: description.trim() || undefined,
            source_url: link.trim() || undefined,
          });
          if (created) onClose();
          else setError("The product could not be created.");
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : "The product could not be created.");
        } finally {
          setCreating(false);
        }
      }}>
        <label className="field">
          <span>{enterDetails ? "Product link (optional)" : "Paste your product’s website"}</span>
          <input type="url" autoFocus={!enterDetails} placeholder="https://" maxLength={1000} value={link}
            disabled={previewing || creating} onChange={(event) => setLink(event.target.value)} />
        </label>
        {enterDetails ? <>
        <label className="field">
          <span>Product name</span>
          <input autoFocus required maxLength={255} value={productName}
            onChange={(event) => setProductName(event.target.value)} />
          {duplicate ? <em>This name is already in use.</em> : null}
        </label>
        <label className="field">
          <span>Description (optional)</span>
          <textarea rows={3} maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} />
        </label>
        </> : <button className="secondary" type="button" disabled={previewing} onClick={() => setEnterDetails(true)}>
          No website yet? Describe it
        </button>}
        {error ? <p className="form-error" role="alert">{error}</p> : null}
        <div className="dialog-actions">
          <button className="secondary" disabled={creating || previewing} type="button"
            onClick={onboarding && onSkip ? onSkip : onClose}>
            {onboarding ? "Skip for now" : "Cancel"}
          </button>
          <button className="runbtn" disabled={enterDetails ? !canCreate : !link.trim() || previewing} type="submit">
            {creating ? "Adding…" : previewing ? "Reading website…" : enterDetails ? "Add product" : "Continue"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function readStoredDimension(key: string, fallback: number, min: number, max: number) {
  try {
    const stored = Number.parseInt(localStorage.getItem(key) || "", 10);
    return Number.isFinite(stored) ? Math.min(max, Math.max(min, stored)) : fallback;
  } catch {
    return fallback;
  }
}

function readStoredAppView(key: string): AppViewMode {
  try {
    const value = localStorage.getItem(key);
    if (value === "product") return "account";
    return value === "auto"
      || value === "audiences"
      || value === "account"
      || value === "integrations"
      || value === "results"
      ? value
      : localStorage.getItem("selectedProfileId")
        ? "auto"
        : "audiences";
  } catch {
    return "audiences";
  }
}

function readStoredWorkflowView(key: string): LeadWorkflowView {
  try {
    const value = localStorage.getItem(key);
    return value === "inbox"
      || value === "this_week"
      || value === "shortlisted"
      || value === "contacted"
      || value === "dismissed"
      || value === "all"
      ? value
      : "inbox";
  } catch {
    return "inbox";
  }
}

function writeStoredValue(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Navigation remains usable when browser storage is disabled.
  }
}

function writeStoredDimension(key: string, value: number) {
  try {
    localStorage.setItem(key, String(Math.round(value)));
  } catch {
    // Resizing remains available when browser storage is disabled.
  }
}
