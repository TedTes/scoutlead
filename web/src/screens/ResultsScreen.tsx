import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  Check,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Globe,
  Instagram,
  Mail,
  MapPin,
  MessageCircle,
  Pause,
  Phone,
  Play,
  PlugZap,
  Plus,
  RotateCcw,
  RotateCw,
  Search,
  Send,
  Sparkles,
  Star,
  Trash2,
  Users,
  Workflow,
  X,
} from "lucide-react";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { createPortal } from "react-dom";
import type { ApiClient } from "../api/client";
import { AudienceProfileScreen } from "./AudienceProfileScreen";
import { LeadWebsiteEvaluation } from "../components/LeadWebsiteEvaluation";
import { LeadDemoPanel } from "../components/LeadDemoPanel";
import { OpportunityMeter, OpportunityPitch, shortLocation, summarizeOpportunity, type LeadOpportunitySummary } from "../components/LeadOpportunity";
import { AICostEstimate } from "../components/AICostEstimate";
import { ContactedOutreach, OutreachTouchForm, contactDate, followUpDue, outreachStages } from "../components/ContactedOutreach";
import { OutreachChannelBar, OutreachEmptyActions, OutreachHeaderMenu } from "../components/OutreachPanelControls";
import { searchIntentFromRun } from "../components/SearchIntentChips";
import { SmsSendControl, smsStatusLabels } from "../components/SmsSendControl";
import { BusinessSelectionList, ExportBusinessesDialog, Modal, useBusinessSelection, useToast } from "../shared-ui";
import { dedupeContacts, useAppData } from "../state/app-data";
import type {
  AgentFitStatus,
  CampaignMessageBatchResult,
  CampaignOutreachDraftInput,
  ContactPolicyStatus,
  ContactedFilters,
  PublicListSummary,
  ContactVerificationStatus,
  DiscoveryRun,
  DiscoveryResult,
  FollowUpDraftChannel,
  GeneratedOutreach,
  LeadContactPolicyInput,
  LeadDemo,
  LeadOutcomeChannel,
  LeadReviewStatus,
  LeadWebsiteSummary,
  LeadUpdateInput,
  LeadOutcomeValue,
  Message,
  OutreachPackage,
  OutreachPackageContent,
  OutreachGenerationInput,
  OutreachChannel,
  OutreachResponseClassification,
  OutreachTemplate,
  Product,
  SenderProfile,
  SearchIntent,
  Territory,
  TerritoryResolution,
} from "../types/domain";
import { defaultExportFileName } from "../utils/export-file";
import { formatDate, publicLink } from "../utils/format";
import { workflowViewLabel } from "../utils/status";
import { SavedSearchHeader } from "../components/SearchRunHeader";
import {
  getAddress,
  getContactName,
  getContactUrl,
  getGooglePlaceUrl,
  getPhone,
  getRating,
  getRawObjects,
  getRawValue,
  getReviewCount,
  isRecord,
  leadDisplayName,
  rawValueToString,
  usesGoogleListing,
} from "../utils/contact-fields";
import type { LeadWorkflowView } from "../types/navigation";

type DrawerTab = "overview" | "evaluation" | "evidence";
type ContactActivityTone = "done" | "pending" | "warning" | "blocked";
type ContactActivityItem = {
  label: string;
  detail: string;
  complete: boolean;
  tone: ContactActivityTone;
};
type PendingBusinessExport = {
  scope: string;
  suggestedName: string;
  loadBusinesses: () => Promise<DiscoveryResult[]>;
};
type BulkLeadAction = "shortlist" | "remove";
type BulkReview = {
  action: "drafts" | BulkLeadAction;
  allMatching: boolean;
  contacts: DiscoveryResult[] | null;
  error?: string;
  initialChannel?: OutreachDraftChannel;
};
type BatchDraftResult = { package: OutreachPackage; channel: OutreachDraftChannel };
const bulkOutreachDefaultSubject = "Quick question for {{business_name}}";
const bulkOutreachDefaultBody = `Hello {{recipient_name}},

I'm reaching out from {{product_name}}. We're building a tool for {{problem}}.

Would something like this be useful for {{business_name}}?

Best,
Tedros`;
const bulkOutreachTokens = [
  "{{business_name}}",
  "{{recipient_name}}",
  "{{geography}}",
  "{{fit_reason}}",
  "{{product_name}}",
  "{{problem}}",
];
const defaultPersonalizedStructure = `1. Brief greeting.
2. One specific positive detail, only when supported by verified evidence.
3. One verified opportunity framed as a potential gain, never criticism.
4. Include the supplied concept or proof link only when one exists.
5. End with one low-pressure question.`;
const leadOutcomeOptions: Array<{ value: LeadOutcomeValue; label: string }> = [
  { value: "contacted", label: "Contacted" },
  { value: "replied_positive", label: "Positive reply" },
  { value: "replied_negative", label: "Negative reply" },
  { value: "meeting_booked", label: "Meeting booked" },
  { value: "won", label: "Won" },
  { value: "no_response", label: "No response" },
  { value: "not_a_fit", label: "Not a fit" },
  { value: "wrong_contact", label: "Wrong contact" },
  { value: "bounced", label: "Bounced" },
  { value: "business_closed", label: "Business closed" },
  { value: "unsubscribed", label: "Unsubscribed" },
];
type BulkEmailOverride = {
  subject: string;
  body: string;
};

export function ResultsScreen({
  accountControl,
  leadProductId,
  newLeadsSince,
  listRequestId = 0,
  onShowAllLeads,
  onWorkflowViewChange,
  runEmpty,
  runHeader,
  runId,
  toolbarHost,
  workflowView,
}: {
  accountControl?: ReactNode;
  leadProductId?: string;
  newLeadsSince?: string;
  listRequestId?: number;
  onShowAllLeads?: () => void;
  onWorkflowViewChange: (view: LeadWorkflowView) => void;
  /** What to say when a Find leads run's list is empty (still searching, no matches…). */
  runEmpty?: { title: string; body: string };
  /** Shown above the list when it is scoped to one Find leads run. */
  runHeader?: ReactNode;
  /** Limits the list and its counts to the leads one Find leads run produced. */
  runId?: string;
  toolbarHost?: HTMLDivElement | null;
  workflowView: LeadWorkflowView;
}) {
  const {
    runSourceRequest,
    selectedDiscoveryRun,
    selectedDiscoveryRunId,
    selectedProduct,
    selectedProductId,
    selectedProfileId,
    selectProfile,
    switchingProfileId,
    profileBatch,
    productContacts,
    workspaceLeadPage,
    loadWorkspaceLeads: fetchWorkspaceLeadPage,
    productDiscoveryRuns,
    setSelectedDiscoveryRunId,
    deleteDiscoveryRuns,
    renameDiscoveryRun,
    qualifyLead,
    updateLead,
    updateLeadContactPolicy,
    draftShortlist,
    createOutreachDraft,
    updateMessage,
    approveMessage,
    sendMessage,
    gmailConnectionStatus,
    markMessageReplied,
    sendApprovedShortlistWebhook,
    snapshot,
    territories,
    territoryApi,
    refillProfile,
    refreshAll,
    refreshProfileBatch,
    refreshWorkspaceOverview,
  } = useAppData();
  const { showToast } = useToast();
  const [selectedContactId, setSelectedContactId] = useState("");
  const [detailPanelOpen, setDetailPanelOpen] = useState(false);
  const [outreachDraftDirty, setOutreachDraftDirty] = useState(false);
  const [leadSearch, setLeadSearch] = useState("");
  const loadWorkspaceLeads = useCallback((
    view: string, offset?: number, search?: string, filters?: ContactedFilters,
  ) => fetchWorkspaceLeadPage(
    view, offset, search, filters, leadProductId,
    view === "inbox" && !runId ? newLeadsSince : undefined, runId,
  ),
  [fetchWorkspaceLeadPage, leadProductId, newLeadsSince, runId]);
  const [contactedFilters, setContactedFilters] = useState<ContactedFilters>({});
  const [workspaceLeadsLoading, setWorkspaceLeadsLoading] = useState(true);
  const [workspaceLeadsError, setWorkspaceLeadsError] = useState("");
  const [loadedWorkspaceLeadRequest, setLoadedWorkspaceLeadRequest] = useState("");
  const [desktopSplitView, setDesktopSplitView] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(min-width: 1160px)").matches : false,
  );
  const [draftPrompt, setDraftPrompt] = useState("");
  const [editedSearchIntent, setEditedSearchIntent] = useState<SearchIntent | null>(null);
  const [running, setRunning] = useState(false);
  const [draftingShortlist, setDraftingShortlist] = useState(false);
  const [sendingWebhook, setSendingWebhook] = useState(false);
  const [refreshingBatch, setRefreshingBatch] = useState(false);
  const [bulkReview, setBulkReview] = useState<BulkReview | null>(null);
  const [generatingBulkDrafts, setGeneratingBulkDrafts] = useState(false);
  const [bulkSelectedContactIds, setBulkSelectedContactIds] = useState<string[]>([]);
  const [bulkLeadAction, setBulkLeadAction] = useState<BulkLeadAction | "">("");
  const [rerunPromptOpen, setRerunPromptOpen] = useState(false);
  const [scheduleDialogOpen, setScheduleDialogOpen] = useState(false);
  const [profileDetailsOpen, setProfileDetailsOpen] = useState(false);
  const [scheduleResolution, setScheduleResolution] = useState<TerritoryResolution | null>(null);
  const [scheduleBusy, setScheduleBusy] = useState(false);
  const [pendingExport, setPendingExport] = useState<PendingBusinessExport | null>(null);
  const [generatedPackages, setGeneratedPackages] = useState<Record<string, BatchDraftResult>>({});

  const selectedTerritory = selectedDiscoveryRun?.territory_id
    ? territories.find((territory) => territory.id === selectedDiscoveryRun.territory_id)
    : undefined;
  const activeProfile = territories.find((profile) => profile.id === selectedProfileId)
    || selectedTerritory;
  const selectedRunMatchesActiveProfile = Boolean(
    activeProfile && selectedDiscoveryRun?.territory_id === activeProfile.id,
  );
  const visibleProfileBatch =
    profileBatch?.audience.id === selectedProfileId
      ? profileBatch
      : null;
  const isProfileAggregate = Boolean(visibleProfileBatch);
  const isAudienceView = Boolean(
    activeProfile && (isProfileAggregate || (!selectedDiscoveryRun && selectedProfileId)),
  );
  const isGlobalView = !selectedProfileId && !selectedDiscoveryRunId;
  const workspaceLeadRequest = `${workflowView}\u0000${leadProductId ?? ""}\u0000${runId ?? ""}\u0000${runId ? "" : newLeadsSince ?? ""}\u0000${leadSearch}\u0000${listRequestId}\u0000${JSON.stringify(contactedFilters)}`;
  const workspaceLeadsPending = isGlobalView
    && (workspaceLeadsLoading || loadedWorkspaceLeadRequest !== workspaceLeadRequest);
  const profileLeadsPending = Boolean(switchingProfileId);
  const leadListPending = workspaceLeadsPending || profileLeadsPending;
  const sourceContacts = isGlobalView
    ? productContacts
    : visibleProfileBatch
    ? visibleProfileBatch.leads
    : workflowView !== "inbox" && selectedRunMatchesActiveProfile && selectedDiscoveryRunId
      ? snapshot.results
      : [];
  const contacts = useMemo(() => isGlobalView ? sourceContacts : dedupeContacts(sourceContacts), [isGlobalView, sourceContacts]);
  const thisWeekCutoffMs = Date.now() - 7 * 24 * 60 * 60 * 1000;
  const runPrompt = getRunPrompt(selectedDiscoveryRun);
  const query = runPrompt;
  const activeMessages = snapshot.messages.filter((message) => message.status !== "cancelled");
  const messageByLeadId = new Map(activeMessages.map((message) => [message.lead_id, message]));
  const approvedLeadIds = new Set(
    activeMessages
      .filter((message) => message.status === "approved" || message.status === "sent")
      .map((message) => message.lead_id),
  );
  const shortlistedContactRows = contacts.filter((contact) => contact.shortlisted_at && !contact.last_contacted_at);
  const draftedLeadIds = new Set(activeMessages.map((message) => message.lead_id));
  const approvedShortlistContacts = shortlistedContactRows.filter(
    (contact) => approvedLeadIds.has(contact.id),
  );
  const webhookReady = Boolean(
    selectedProduct?.webhook_enabled && selectedProduct.webhook_url && approvedShortlistContacts.length,
  );
  const emailSendingAvailable = Boolean(gmailConnectionStatus?.email_sending_available);
  const draftableShortlistContacts = shortlistedContactRows.filter(
    (contact) => isVerifiedContact(contact) && canShortlistContact(contact) && !draftedLeadIds.has(contact.id),
  );
  const workflowContext = {
    includeAllLeads: isProfileAggregate || isGlobalView,
    thisWeekCutoffMs,
  };
  const workflowContacts = contacts.filter((contact) =>
    matchesWorkflowView(contact, workflowView, workflowContext),
  );
  const visibleContacts = workflowContacts
    .filter((contact) => isGlobalView || matchesLeadText(contact, leadSearch))
    .sort((a, b) => {
      if (workflowView === "contacted") return 0;
      const matchDifference = verifiedMatchCount(b) - verifiedMatchCount(a);
      if (matchDifference) return matchDifference;
      const opportunityDifference = contactOpportunityReasons(b).length
        - contactOpportunityReasons(a).length;
      if (opportunityDifference) return opportunityDifference;
      return (a.company_name || "").localeCompare(b.company_name || "");
    });
  const displayedLeadTotal = isGlobalView
    ? workspaceLeadPage?.total ?? workflowContacts.length
    : workflowContacts.length;
  const exportableTotal = isGlobalView ? displayedLeadTotal : visibleContacts.length;
  const bulkSelecting = bulkSelectedContactIds.length > 0;
  const actionScopeCount = bulkSelecting ? bulkSelectedContactIds.length : exportableTotal;
  const canReviewBusinesses = Boolean(actionScopeCount && !leadListPending && !workspaceLeadsError && !bulkLeadAction);
  const canRemoveSelection = workflowView === "shortlisted" || workflowView === "inbox";
  const bulkReviewOpen = Boolean(bulkReview);
  const exportName = selectedDiscoveryRun?.name || selectedProduct?.product_name || "contacts";
  const selectedContact = detailPanelOpen
    ? contacts.find((contact) => contact.id === selectedContactId)
    : undefined;
  const detailContact = selectedContact;
  const detailAudienceResultId = detailContact
    ? detailContact.audience_result_id
      || (detailContact.id.startsWith("audience_result_") ? detailContact.id : null)
    : null;
  const selectedMessage = selectedContact
    ? messageByLeadId.get(selectedContact.outreach_lead_id || selectedContact.id)
    : undefined;
  const legacyProfileId = !selectedProfileId && selectedRunMatchesActiveProfile
    ? activeProfile?.id
    : undefined;
  useEffect(() => {
    if (workflowView === "inbox" && legacyProfileId) {
      void selectProfile(legacyProfileId).catch(() => undefined);
    }
  }, [legacyProfileId, selectProfile, workflowView]);

  useEffect(() => {
    const media = window.matchMedia("(min-width: 1160px)");
    const update = () => setDesktopSplitView(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    if (!desktopSplitView || !detailPanelOpen) return;
    if (!visibleContacts.length) {
      setSelectedContactId("");
      return;
    }
    if (!visibleContacts.some((contact) => contact.id === selectedContactId)) {
      setSelectedContactId(visibleContacts[0].id);
    }
  }, [desktopSplitView, detailPanelOpen, selectedContactId, visibleContacts.map((contact) => contact.id).join("|")]);

  useEffect(() => {
    document.body.classList.toggle("has-contact-detail", Boolean(detailContact));
    return () => document.body.classList.remove("has-contact-detail");
  }, [detailContact]);

  useEffect(() => {
    setDraftPrompt(runPrompt);
    const savedIntent = searchIntentFromRun(selectedDiscoveryRun);
    setEditedSearchIntent(savedIntent);
    setSelectedContactId("");
    setDetailPanelOpen(true);
    setLeadSearch("");
    if (!isGlobalView) onWorkflowViewChange("this_week");
    setRerunPromptOpen(false);
    setBulkReview(null);
  }, [isGlobalView, onWorkflowViewChange, selectedDiscoveryRunId, runPrompt]);

  const reloadLeads = (view: string, offset: number, contacted?: ContactedFilters) =>
    loadWorkspaceLeads(view, offset, leadSearch, contacted);

  useEffect(() => {
    if (!isGlobalView) return;
    let active = true;
    const timer = window.setTimeout(() => {
      setWorkspaceLeadsLoading(true);
      setWorkspaceLeadsError("");
      void reloadLeads(workflowView, 0, workflowView === "contacted" ? contactedFilters : undefined)
        .then(() => {
          if (active) setLoadedWorkspaceLeadRequest(workspaceLeadRequest);
        })
        .catch((cause) => {
          if (active) {
            setLoadedWorkspaceLeadRequest(workspaceLeadRequest);
            setWorkspaceLeadsError(cause instanceof Error ? cause.message : String(cause));
          }
        })
        .finally(() => {
          if (active) setWorkspaceLeadsLoading(false);
        });
    }, leadSearch ? 250 : 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [isGlobalView, leadSearch, listRequestId, loadWorkspaceLeads, workflowView, workspaceLeadRequest, contactedFilters]);

  const loadWorkspaceLeadPage = async (offset: number) => {
    setWorkspaceLeadsLoading(true);
    setWorkspaceLeadsError("");
    try {
      await reloadLeads(workflowView, offset, workflowView === "contacted" ? contactedFilters : undefined);
      setLoadedWorkspaceLeadRequest(workspaceLeadRequest);
    } catch (cause) {
      setWorkspaceLeadsError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setWorkspaceLeadsLoading(false);
    }
  };

  useEffect(() => {
    setSelectedContactId("");
    setDetailPanelOpen(false);
    setOutreachDraftDirty(false);
  }, [listRequestId]);

  useEffect(() => {
    setProfileDetailsOpen(false);
  }, [selectedDiscoveryRunId]);

  useEffect(() => {
    setBulkReview(null);
    setGeneratingBulkDrafts(false);
  }, [workflowView, listRequestId, selectedProfileId]);

  useEffect(() => {
    setBulkSelectedContactIds([]);
  }, [workflowView, listRequestId, selectedProfileId, selectedDiscoveryRunId, leadProductId, leadSearch]);

  const loadBusinessesInScope = async (selectedOnly: boolean) => {
    const selectedIds = new Set(bulkSelectedContactIds);
    if (selectedOnly) {
      const selectedOnPage = visibleContacts.filter((contact) => selectedIds.has(contact.id));
      if (!isGlobalView || selectedOnPage.length === selectedIds.size) return selectedOnPage;
    }
    const businesses = isGlobalView
      ? await territoryApi.getAllWorkspaceLeads({ view: workflowView, search: leadSearch, productId: leadProductId,
          contacted: workflowView === "contacted" ? contactedFilters : undefined })
      : visibleContacts;
    if (!selectedOnly) return businesses;
    return businesses.filter((contact) => selectedIds.has(contact.id));
  };

  const closeBulkReview = () => {
    if (!generatingBulkDrafts && !bulkLeadAction) setBulkReview(null);
  };

  const openBulkReview = async (action: BulkReview["action"]) => {
    if (!canReviewBusinesses) return;
    const pending: BulkReview = { action, allMatching: !bulkSelecting, contacts: null };
    setBulkReview(pending);
    try {
      const businesses = await loadBusinessesInScope(bulkSelecting);
      setBulkReview((current) => current === pending ? { ...pending, contacts: businesses } : current);
    } catch (cause) {
      const error = cause instanceof Error ? cause.message : "Please try again.";
      setBulkReview((current) => current === pending ? { ...pending, error } : current);
    }
  };

  const updateSelectedLeads = async (action: BulkLeadAction, selected: DiscoveryResult[]) => {
    if (!canRemoveSelection || bulkLeadAction || !selected.length) return;
    setBulkLeadAction(action);
    try {
      let cursor = 0;
      const results: PromiseSettledResult<DiscoveryResult>[] = [];
      const worker = async () => {
        while (cursor < selected.length) {
          const contact = selected[cursor];
          cursor += 1;
          try {
            const saved = await territoryApi.updateLead(contact.id, action === "shortlist"
              ? { shortlisted: true }
              : workflowView === "shortlisted"
                ? { shortlisted: false }
                : { review_status: "not_fit", shortlisted: false });
            results.push({ status: "fulfilled", value: saved });
          } catch (reason) {
            results.push({ status: "rejected", reason });
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(4, selected.length) }, () => worker()));
      const failed = results.filter((result) => result.status === "rejected").length;
      await refreshAll({ showLoading: false });
      if (isGlobalView) {
        const page = await reloadLeads(workflowView, workspaceLeadPage?.offset || 0);
        if (page.offset && !page.items.length) {
          await reloadLeads(workflowView, Math.max(0, Math.ceil(page.total / page.limit) - 1) * page.limit);
        }
      }
      setBulkReview(null);
      setBulkSelectedContactIds([]);
      showToast({
        title: action === "shortlist"
          ? "Leads shortlisted"
          : workflowView === "shortlisted" ? "Removed from Shortlisted" : "Leads dismissed",
        message: `${selected.length - failed} updated${failed ? ` · ${failed} failed` : ""}`,
        tone: failed ? "amber" : "green",
      });
    } catch (error) {
      showToast({
        title: "Bulk update failed",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setBulkLeadAction("");
    }
  };

  useEffect(() => {
    if (!bulkReviewOpen) return undefined;
    const contentEl = document.querySelector(".content");
    contentEl?.classList.add("scroll-locked");
    return () => contentEl?.classList.remove("scroll-locked");
  }, [bulkReviewOpen]);

  const updateSearch = async () => {
    const request = draftPrompt.trim() || runPrompt;
    if (running) return;
    if (!selectedProductId) {
      showToast({ title: "Select a product", message: "Create or choose a product before re-running discovery.", tone: "amber" });
      return;
    }
    if (request.length < 4) {
      showToast({ title: "Enter a search prompt", message: "Describe the businesses to find before re-running discovery.", tone: "amber" });
      return;
    }
    setRunning(true);
    showToast({
      title: "Search started",
      message: "Checking the current business index. Unmet demand will guide the next scheduled refresh.",
      tone: "blue",
    });
    try {
      const result = await runSourceRequest({
        product_id: selectedProductId,
        source: "auto",
        name: selectedDiscoveryRun?.name || undefined,
        prompt: request,
        max_results: requestedResultCount(selectedDiscoveryRun),
        run_immediately: true,
        intent_override: editedSearchIntent || undefined,
      });
      if (result) {
        setRerunPromptOpen(false);
        const foundCount = result.current_result_count;
        const criteriaMessage = result.unsupported_criteria.length
          ? `Not evaluated: ${result.unsupported_criteria.join(", ")}.`
          : result.unresolved_criteria.length
            ? `Current evidence is missing for: ${result.unresolved_criteria.join(", ")}.`
            : "";
        showToast({
          title: "Search ready",
          message: criteriaMessage || `${foundCount} indexed match${foundCount === 1 ? "" : "es"} ready.`,
          tone: criteriaMessage ? "amber" : foundCount ? "green" : "blue",
        });
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Search failed", message, tone: "red" });
    } finally {
      setRunning(false);
    }
  };

  const renameCurrentRun = async () => {
    if (!selectedDiscoveryRun) return;
    const nextName = window.prompt(
      "Rename search",
      selectedTerritory?.label || selectedDiscoveryRun.name || runTitle("", query),
    );
    if (!nextName?.trim()) return;
    if (selectedTerritory) {
      await territoryApi.updateTerritory(selectedTerritory.id, { label: nextName.trim() });
      await refreshAll({ showLoading: false });
    } else {
      await renameDiscoveryRun(selectedDiscoveryRun.id, nextName.trim());
    }
    setProfileDetailsOpen(false);
    showToast({ title: "Search renamed", tone: "green" });
  };

  const deleteCurrentRun = async () => {
    if (!selectedDiscoveryRun) return;
    const confirmed = window.confirm(`Delete ${runTitle(selectedDiscoveryRun.name || "", query)}? This removes the saved results for this run.`);
    if (!confirmed) return;
    await deleteDiscoveryRuns([selectedDiscoveryRun.id]);
    setSelectedDiscoveryRunId("");
    setProfileDetailsOpen(false);
    showToast({ title: "Run deleted", message: "The saved contact list was removed.", tone: "green" });
  };

  const openRerunPrompt = () => {
    if (!selectedDiscoveryRun || running) return;
    setProfileDetailsOpen(false);
    setDraftPrompt(runPrompt);
    setRerunPromptOpen(true);
  };

  const openScheduleDialog = async () => {
    if (!selectedDiscoveryRun || !selectedProductId || scheduleBusy) return;
    setProfileDetailsOpen(false);
    if (selectedTerritory) {
      setScheduleResolution(null);
      setScheduleDialogOpen(true);
      return;
    }
    if (!runPrompt.trim()) {
      showToast({ title: "Search query unavailable", message: "Re-run this search with a business type and location first.", tone: "amber" });
      return;
    }
    setScheduleBusy(true);
    try {
      const resolution = await territoryApi.resolveTerritory(selectedProductId, runPrompt);
      setScheduleResolution(resolution);
      setScheduleDialogOpen(true);
    } catch (err) {
      showToast({
        title: "Could not schedule search",
        message: err instanceof Error ? err.message : String(err),
        tone: "red",
      });
    } finally {
      setScheduleBusy(false);
    }
  };

  const saveSchedule = async (settings: {
    batch_size: number;
    min_fit: Territory["min_fit"];
    refill_policy: Territory["refill_policy"];
  }) => {
    if (!selectedDiscoveryRun || scheduleBusy) return;
    setScheduleBusy(true);
    try {
      if (selectedTerritory) {
        await territoryApi.updateTerritory(selectedTerritory.id, settings);
      } else if (scheduleResolution) {
        const contractHash = storedSearchContractHash(selectedDiscoveryRun);
        const existing = territories.find((territory) => (
          territory.product_id === selectedDiscoveryRun.product_id
          && territory.niche_id === scheduleResolution.niche_id
          && territory.market_key === scheduleResolution.market_key
          && territory.search_prompt === scheduleResolution.request
          && (!contractHash || territory.criteria_hash === contractHash)
        ));
        const scheduled = existing || await territoryApi.createTerritory(scheduleResolution, {
          batch_size: settings.batch_size,
          min_fit: settings.min_fit,
          refill_policy: settings.refill_policy,
          search_contract: storedSearchContract(selectedDiscoveryRun),
          evidence_max_age_days: storedEvidenceMaxAge(selectedDiscoveryRun),
        });
        if (existing) await territoryApi.updateTerritory(existing.id, settings);
        await territoryApi.updateDiscoveryRun(selectedDiscoveryRun.id, { territory_id: scheduled.id });
      } else {
        return;
      }
      await refreshAll({ showLoading: false });
      setScheduleDialogOpen(false);
      showToast({ title: selectedTerritory ? "Saved search updated" : "Saved search created", tone: "green" });
    } catch (err) {
      showToast({
        title: "Schedule update failed",
        message: err instanceof Error ? err.message : String(err),
        tone: "red",
      });
    } finally {
      setScheduleBusy(false);
    }
  };

  const toggleSchedule = async () => {
    if (!selectedTerritory || scheduleBusy) return;
    setScheduleBusy(true);
    try {
      const status = selectedTerritory.status === "active" ? "paused" : "active";
      await territoryApi.updateTerritory(selectedTerritory.id, { status });
      await refreshAll({ showLoading: false });
      setProfileDetailsOpen(false);
      showToast({ title: status === "active" ? "Saved search resumed" : "Saved search paused", tone: "green" });
    } catch (err) {
      showToast({ title: "Schedule update failed", message: err instanceof Error ? err.message : String(err), tone: "red" });
    } finally {
      setScheduleBusy(false);
    }
  };

  const runScheduledSearchNow = async () => {
    if (!selectedTerritory || selectedTerritory.status !== "active" || scheduleBusy) return;
    setScheduleBusy(true);
    try {
      await territoryApi.refreshTerritory(selectedTerritory.id);
      setProfileDetailsOpen(false);
      showToast({
        title: "Batch queued",
        message: "Scoring runs in the background. New leads will appear when the batch is ready.",
        tone: "blue",
      });
    } catch (err) {
      showToast({ title: "Batch request failed", message: err instanceof Error ? err.message : String(err), tone: "red" });
    } finally {
      setScheduleBusy(false);
    }
  };

  const recordContactOutcome = async (
    leadId: string,
    outcome: LeadOutcomeValue,
    channel: LeadOutcomeChannel = outcome === "contacted" ? "email" : "other",
    note?: string | null,
    followUpAt?: string | null,
  ) => {
    await territoryApi.recordLeadOutcome(leadId, outcome, channel, note, followUpAt);
    await refreshAll({ showLoading: false });
  };

  const generateContactApproach = async (leadId: string) => {
    await territoryApi.generateLeadApproach(leadId);
    await refreshAll({ showLoading: false });
  };

  const draftCurrentShortlist = async () => {
    if (!selectedDiscoveryRun || draftingShortlist) return;
    setDraftingShortlist(true);
    try {
      const created = await draftShortlist(selectedDiscoveryRun.id);
      setProfileDetailsOpen(false);
      showToast({
        title: created.length ? "Drafts created" : "No new drafts",
        message: created.length
          ? `${created.length} shortlisted contact${created.length === 1 ? "" : "s"} now have drafts.`
          : "No verified shortlisted contacts needed a new draft.",
        tone: created.length ? "green" : "amber",
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Drafting failed", message, tone: "red" });
    } finally {
      setDraftingShortlist(false);
    }
  };

  const sendCurrentApprovedShortlistWebhook = async () => {
    if (!selectedDiscoveryRun || sendingWebhook) return;
    setSendingWebhook(true);
    try {
      await sendApprovedShortlistWebhook(selectedDiscoveryRun.id);
      setProfileDetailsOpen(false);
      showToast({
        title: "Webhook sent",
        message: `${approvedShortlistContacts.length} approved contact${
          approvedShortlistContacts.length === 1 ? "" : "s"
        } delivered.`,
        tone: "green",
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Webhook failed", message, tone: "red" });
    } finally {
      setSendingWebhook(false);
    }
  };

  const runActiveAudienceAgain = async () => {
    if (!activeProfile || scheduleBusy) return;
    setScheduleBusy(true);
    try {
      await refillProfile(activeProfile.id);
      setProfileDetailsOpen(false);
      showToast({
        title: "Saved search queued",
        message: "ScoutLead is checking the published business index for the next batch.",
        tone: "blue",
      });
    } catch (err) {
      showToast({
        title: "Saved search could not run",
        message: err instanceof Error ? err.message : String(err),
        tone: "red",
      });
    } finally {
      setScheduleBusy(false);
    }
  };

  const openBusinessExport = () => {
    const viewLabel = workflowViewLabel(workflowView);
    setPendingExport({
      scope: bulkSelecting ? `Selected in ${viewLabel}` : `${viewLabel} · ${leadSearch.trim() ? "Search results" : "All pages"}`,
      suggestedName: defaultExportFileName(isGlobalView ? viewLabel : exportName),
      loadBusinesses: () => loadBusinessesInScope(bulkSelecting),
    });
  };

  if (!activeProfile && !isGlobalView) {
    return <AudienceProfileScreen />;
  }

  const showContactedFilters = workflowView === "contacted" && isGlobalView;
  const changeRunLeadStage = async (contact: DiscoveryResult, change: LeadUpdateInput, done: string) => {
    try {
      await updateLead(contact.id, change);
      // A saved search's leads update in place; a run's page is reloaded.
      if (runId) await reloadLeads(workflowView, workspaceLeadPage?.offset || 0);
      void refreshWorkspaceOverview().catch(() => {});
      showToast({ title: done, tone: "green" });
    } catch (error) {
      showToast({ title: "Couldn’t update this lead", message: error instanceof Error ? error.message : String(error), tone: "red" });
    }
  };

  // Leads with evidence first, then ones known only by business type and place. The "Type only" tag
  // is shown only when the list mixes both, where it tells them apart; on its own it's noise.
  const typeOnlyContacts = visibleContacts.filter((contact) => contact.evidence?.label === "category");
  const matchedContacts = visibleContacts.filter((contact) => contact.evidence?.label !== "category");
  const renderLeadCard = (contact: DiscoveryResult) => runId || isAudienceView ? (
    <RunLeadCard
      contact={contact}
      dismissedView={workflowView === "dismissed"}
      key={contact.id}
      selectionChecked={bulkSelectedContactIds.includes(contact.id)}
      selected={contact.id === detailContact?.id}
      onOpen={() => {
        if (
          outreachDraftDirty
          && contact.id !== detailContact?.id
          && !window.confirm("Discard unsaved outreach changes?")
        ) return;
        setOutreachDraftDirty(false);
        setSelectedContactId(contact.id);
        setDetailPanelOpen(true);
      }}
      onToggleSelection={() => setBulkSelectedContactIds((current) => current.includes(contact.id)
        ? current.filter((id) => id !== contact.id) : [...current, contact.id])}
      onToggleShortlist={() => void changeRunLeadStage(contact, { shortlisted: !contact.shortlisted_at },
        contact.shortlisted_at ? "Removed from Shortlisted" : "Added to Shortlisted")}
      onDismiss={(reason) => void changeRunLeadStage(contact, { review_status: "not_fit", shortlisted: false, review_note: reason },
        "Lead dismissed")}
      onRestore={() => void changeRunLeadStage(contact, { review_status: "unreviewed", review_note: null }, "Lead restored")}
    />
  ) : (

    <ContactCard
      audienceLabel={isGlobalView && workflowView !== "inbox"
        ? contactAudienceLabel(contact, territories, productDiscoveryRuns)
        : undefined}
      contact={contact}
      contactedView={workflowView === "contacted"}
      inboxView={workflowView === "inbox"}
      key={contact.id}
      selectionChecked={bulkSelectedContactIds.includes(contact.id)}
      selectionEnabled
      selected={contact.id === detailContact?.id}
      websiteSummary={workflowView === "inbox" && !contact.lead_match && !contact.buyer_match && contact.business_id
        ? workspaceLeadPage?.evaluations?.[contact.business_id]
        : undefined}
      onOpen={() => {
        if (
          outreachDraftDirty
          && contact.id !== detailContact?.id
          && !window.confirm("Discard unsaved outreach changes?")
        ) return;
        setOutreachDraftDirty(false);
        setSelectedContactId(contact.id);
        setDetailPanelOpen(true);
      }}
      onToggleSelection={() => {
        setBulkSelectedContactIds((current) => current.includes(contact.id)
          ? current.filter((id) => id !== contact.id)
          : [...current, contact.id]);
      }}
      onToggleShortlist={() => {
        const shortlisted = !contact.shortlisted_at;
        void updateLead(contact.id, { shortlisted })
          .then(() => showToast({
            title: shortlisted ? "Added to Shortlisted" : "Removed from Shortlisted",
            tone: "green",
          }))
          .catch((error) => showToast({
            title: "Shortlist update failed",
            message: error instanceof Error ? error.message : String(error),
            tone: "red",
          }));
      }}
    />
  );

  const toolbar = (
    <div className={showContactedFilters ? "results-control-actions has-contacted-filters" : "results-control-actions"}>
      <label className="sl-search results-search">
        <Search size={15} aria-hidden="true" />
        <input
          type="search"
          aria-label="Search leads"
          placeholder="Search leads"
          value={leadSearch}
          onChange={(event) => setLeadSearch(event.target.value)}
        />
      </label>
      {showContactedFilters ? (
        <div className="contacted-filters" role="group" aria-label="Contacted filters">
          <button type="button" className="secondary" aria-pressed={Boolean(contactedFilters.due)}
            onClick={() => setContactedFilters((current) => ({ ...current, due: !current.due }))}>
            Follow-ups due ({workspaceLeadPage?.follow_ups_due || 0})
          </button>
          <select aria-label="Outreach status filter" value={contactedFilters.stage || ""} onChange={(event) =>
            setContactedFilters((current) => ({ ...current, stage: event.target.value as ContactedFilters["stage"] }))}>
            <option value="">All statuses</option>
            {Object.entries(outreachStages).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <select aria-label="Contacted sort order" value={contactedFilters.sortDue ? "due" : "recent"}
            onChange={(event) => setContactedFilters((current) => ({ ...current, sortDue: event.target.value === "due" }))}>
            <option value="recent">Recent</option><option value="due">Follow-up date</option>
          </select>
        </div>
      ) : null}
      <div className="results-header-actions" role="group" aria-label="Lead actions">
        <button
          aria-label="Export"
          aria-haspopup="dialog"
          className="results-header-action"
          data-tooltip="Export businesses"
          disabled={leadListPending || Boolean(workspaceLeadsError) || !actionScopeCount}
          type="button"
          onClick={openBusinessExport}
        >
          <Download size={18} aria-hidden="true" />
        </button>
        {workflowView === "shortlisted" ? (
          <button
            aria-haspopup="dialog"
            aria-label="Drafts"
            className="results-header-action"
            data-tooltip="Generate drafts"
            disabled={!canReviewBusinesses || outreachDraftDirty}
            type="button"
            onClick={() => void openBulkReview("drafts")}
          >
            <MessageCircle size={18} aria-hidden="true" />
          </button>
        ) : null}
        {workflowView === "inbox" && bulkSelecting ? (
          <button className="results-header-action" aria-label="Shortlist" aria-haspopup="dialog" data-tooltip="Add to Shortlisted" disabled={!canReviewBusinesses} type="button" onClick={() => void openBulkReview("shortlist")}>
            {bulkLeadAction === "shortlist" ? <RotateCw className="spin" size={18} aria-hidden="true" /> : <Star size={18} aria-hidden="true" />}
          </button>
        ) : null}
        {canRemoveSelection ? (
          <button
            aria-haspopup="dialog"
            aria-label="Remove"
            className="results-header-action results-header-remove"
            data-tooltip={workflowView === "shortlisted" ? "Remove from Shortlisted" : "Move to Dismissed"}
            disabled={!canReviewBusinesses}
            type="button"
            onClick={() => void openBulkReview("remove")}
          >
            <Trash2 size={18} aria-hidden="true" />
          </button>
        ) : null}
      </div>
    </div>
  );

  return (
    <section className={detailContact ? "results-workspace has-detail" : "results-workspace"}>
      {toolbarHost ? createPortal(toolbar, toolbarHost) : (
        <div className="results-controlbar">
          {activeProfile && !isAudienceView ? (
            <nav aria-label="Saved search context" className="results-breadcrumb">
              <span>Saved searches</span>
              <span aria-hidden="true">/</span>
              <button type="button" onClick={() => setProfileDetailsOpen(true)}>
                {activeProfile.label}
              </button>
            </nav>
          ) : null}
          {accountControl}
          {toolbar}
        </div>
      )}

      {/* A search's title sits above both the lead list and the open lead. Saved audience searches
          get the same header. */}
      {runHeader ?? (isAudienceView && activeProfile
        ? <SavedSearchHeader profile={activeProfile} leads={visibleProfileBatch?.result_count ?? contacts.length} /> : null)}
      <div className={detailContact ? "results-body has-detail" : "results-body"}>
        <section className="lead-feed-pane" aria-label="Lead list">
          {runId ? <RunPublicLists runId={runId} api={territoryApi} /> : null}
          {isGlobalView && workflowView === "inbox" && newLeadsSince && !runId ? (
            <div className="new-leads-banner">
              <strong>New since your last visit</strong>
              <button type="button" className="secondary" onClick={onShowAllLeads}>Show all leads</button>
            </div>
          ) : null}
          {leadListPending ? (
            <section
              className="lead-list-loading"
              aria-busy="true"
              aria-label="Loading leads"
              aria-live="polite"
            >
              <div className="loading-indicator">
                <span className="sl-spin" aria-hidden="true" />
                Loading {isGlobalView ? workflowViewLabel(workflowView).toLowerCase() : "results"}…
              </div>
            </section>
          ) : visibleContacts.length ? (
            runId || isAudienceView ? <>
              <ul className="contact-card-list">{[...matchedContacts, ...typeOnlyContacts].map(renderLeadCard)}</ul>
            </> : <ul className="contact-card-list">
              {visibleContacts.map(renderLeadCard)}
            </ul>
          ) : (
            <section className="result-empty-card">
              {runId && runEmpty ? <>
                <strong>{runEmpty.title}</strong>
                <p>{runEmpty.body}</p>
              </> : <>
              <strong>{isGlobalView ? "No leads in this view." : emptyBatchCopy(
                contacts.length,
                visibleProfileBatch?.state,
                visibleProfileBatch?.failure_class,
              ).title}</strong>
              <p>{isGlobalView ? "Create a lead search or choose another workflow view." : emptyBatchCopy(
                contacts.length,
                visibleProfileBatch?.state,
                visibleProfileBatch?.failure_class,
              ).detail}</p>
              {!isGlobalView && visibleProfileBatch && ["scoring", "retrying"].includes(visibleProfileBatch.state) ? (
                <button
                  className="result-refresh-button"
                  disabled={refreshingBatch}
                  type="button"
                  onClick={async () => {
                    setRefreshingBatch(true);
                    try {
                      await refreshProfileBatch(visibleProfileBatch.audience.id);
                    } catch (err) {
                      showToast({
                        title: "Refresh failed",
                        message: err instanceof Error ? err.message : String(err),
                        tone: "red",
                      });
                    } finally {
                      setRefreshingBatch(false);
                    }
                  }}
                >
                  <RotateCw size={14} className={refreshingBatch ? "sl-spin-icon" : ""} />
                  {refreshingBatch ? "Refreshing…" : "Refresh results"}
                </button>
              ) : !isGlobalView && visibleProfileBatch && ["setup", "empty"].includes(visibleProfileBatch.state) ? (
                <button
                  className="result-refresh-button"
                  disabled={refreshingBatch}
                  type="button"
                  onClick={async () => {
                    setRefreshingBatch(true);
                    try {
                      await refillProfile(visibleProfileBatch.audience.id);
                    } catch (err) {
                      showToast({
                        title: "Search failed",
                        message: err instanceof Error ? err.message : String(err),
                        tone: "red",
                      });
                    } finally {
                      setRefreshingBatch(false);
                    }
                  }}
                >
                  <RotateCw size={14} className={refreshingBatch ? "sl-spin-icon" : ""} />
                  {refreshingBatch ? "Checking…" : "Check stored data again"}
                </button>
              ) : null}
              </>}
            </section>
          )}
          {runId && !leadListPending && workflowView === "all" && workspaceLeadPage?.counts.dismissed ? (
            <button type="button" className="run-dismissed-toggle" onClick={() => onWorkflowViewChange("dismissed")}>
              <span>{workspaceLeadPage.counts.dismissed} dismissed</span> Show
            </button>
          ) : runId && workflowView === "dismissed" ? (
            <button type="button" className="run-dismissed-toggle" onClick={() => onWorkflowViewChange("all")}>
              <span>Dismissed leads</span> Back to this search’s leads
            </button>
          ) : null}
          {isGlobalView && workspaceLeadsError ? <p className="workspace-lead-page-error">{workspaceLeadsError}</p> : null}
          {isGlobalView && workspaceLeadPage && workspaceLeadPage.total > workspaceLeadPage.limit ? (
            <nav className="workspace-lead-pagination" aria-label="Lead pages">
              <button
                disabled={workspaceLeadsLoading || workspaceLeadPage.offset === 0}
                type="button"
                onClick={() => void loadWorkspaceLeadPage(
                  Math.max(0, workspaceLeadPage.offset - workspaceLeadPage.limit),
                )}
              >Previous</button>
              <span>
                {workspaceLeadPage.offset + 1}–{Math.min(workspaceLeadPage.offset + workspaceLeadPage.items.length, workspaceLeadPage.total)} of {workspaceLeadPage.total}
              </span>
              <button
                disabled={workspaceLeadsLoading || workspaceLeadPage.offset + workspaceLeadPage.limit >= workspaceLeadPage.total}
                type="button"
                onClick={() => void loadWorkspaceLeadPage(
                  workspaceLeadPage.offset + workspaceLeadPage.limit,
                )}
              >Next</button>
            </nav>
          ) : null}
        </section>

        {detailContact
        && (workflowView === "shortlisted" || workflowView === "contacted")
        && (detailAudienceResultId || workflowView === "contacted") ? (
          <OutreachWorkspace
            key={`${workflowView}:${detailContact.id}`}
            contact={detailContact}
            bulkGeneratedPackage={detailAudienceResultId ? generatedPackages[detailAudienceResultId] : undefined}
            mode={workflowView === "contacted" ? "contacted" : "shortlisted"}
            persistent={desktopSplitView}
            onClose={() => setDetailPanelOpen(false)}
            onDirtyChange={setOutreachDraftDirty}
            onGetPackage={() => detailAudienceResultId ? territoryApi.getOutreachPackage(detailAudienceResultId) : Promise.resolve(null)}
            onGeneratePackage={(input) => territoryApi.generateOutreachPackage(detailAudienceResultId!, input)}
            onRequestDraft={(channel) => setBulkReview({
              action: "drafts", allMatching: false, contacts: [detailContact], initialChannel: channel,
            })}
            onMarkedContacted={async () => {
              setDetailPanelOpen(false);
              await refreshAll({ showLoading: false });
              if (isGlobalView) await reloadLeads("shortlisted", 0);
            }}
            onOutreachChanged={async () => {
              if (isGlobalView && workflowView === "contacted") {
                await reloadLeads(workflowView, workspaceLeadPage?.offset || 0, contactedFilters);
              }
            }}
            onMarkSent={async (packageId, channel) => {
              await territoryApi.markOutreachSent(packageId, channel);
              setDetailPanelOpen(false);
              await refreshAll({ showLoading: false });
              if (isGlobalView) {
                await reloadLeads("shortlisted", workspaceLeadPage?.offset || 0);
              }
            }}
            onDismiss={async () => {
              await updateLead(detailContact.id, {
                review_status: "not_fit",
                shortlisted: false,
              });
              if (isGlobalView) {
                await reloadLeads("shortlisted", workspaceLeadPage?.offset || 0);
              }
            }}
            onSavePackage={(packageId, content) => territoryApi.updateOutreachPackage(packageId, content)}
          />
        ) : detailContact ? (
          <ContactDrawer
            api={territoryApi}
            audiences={territories.filter((territory) => territory.product_id === detailContact.product_id)}
            contact={detailContact}
            showEvaluation={workflowView === "inbox"}
            websiteEvaluation={isGlobalView && detailContact.business_id
              ? workspaceLeadPage?.evaluations?.[detailContact.business_id]
              : undefined}
            dismissedView={workflowView === "dismissed"}
            persistent={desktopSplitView}
            message={selectedMessage}
            emailSendingAvailable={emailSendingAvailable}
            onClose={() => setDetailPanelOpen(false)}
            onApproveMessage={approveMessage}
            onCreateDraft={createOutreachDraft}
            onQualifyLead={workflowView === "inbox" ? undefined : qualifyLead}
            onMarkMessageReplied={markMessageReplied}
            onGenerateApproach={workflowView !== "inbox" && activeProfile ? generateContactApproach : undefined}
            onRecordOutcome={recordContactOutcome}
            onSendMessage={sendMessage}
            onUpdateContactPolicy={updateLeadContactPolicy}
            onUpdateLead={updateLead}
            onUpdateMessage={updateMessage}
          />
        ) : null}
      </div>

      {pendingExport ? (
        <ExportBusinessesDialog
          {...pendingExport}
          onClose={() => setPendingExport(null)}
        />
      ) : null}
      {bulkReview?.action === "drafts" && bulkReview.contacts?.length ? createPortal(
        <>
          <div className="bulk-outreach-backdrop" role="presentation" onMouseDown={closeBulkReview} />
          <div className="bulk-outreach-popover">
            <PersonalizedBulkOutreachPanel
              contacts={bulkReview.contacts}
              allMatching={bulkReview.allMatching}
              initialChannel={bulkReview.initialChannel}
              onGenerated={(resultId, draftResult) => setGeneratedPackages((current) => ({ ...current, [resultId]: draftResult }))}
              onCompleted={(contactIds) => {
                setBulkReview(null);
                const ready = visibleContacts.find((contact) => contactIds.has(contact.id));
                if (ready && (!detailContact || !contactIds.has(detailContact.id))) {
                  setSelectedContactId(ready.id);
                  setDetailPanelOpen(true);
                }
              }}
              onGeneratingChange={setGeneratingBulkDrafts}
              onClose={closeBulkReview}
            />
          </div>
        </>,
        document.body,
      ) : bulkReview ? createPortal(
        <BulkReviewDialog
          review={bulkReview}
          shortlisted={workflowView === "shortlisted"}
          busy={Boolean(bulkLeadAction)}
          onClose={closeBulkReview}
          onConfirm={(action, reviewedContacts) => void updateSelectedLeads(action, reviewedContacts)}
        />,
        document.body,
      ) : null}
      {rerunPromptOpen ? (
        <RerunSearchDialog
          prompt={draftPrompt}
          running={running}
          ready={Boolean(selectedProductId && draftPrompt.trim().length >= 4)}
          onChange={(value) => {
            setDraftPrompt(value);
            setEditedSearchIntent(null);
          }}
          onClose={() => setRerunPromptOpen(false)}
          onSubmit={updateSearch}
        />
      ) : null}
      {scheduleDialogOpen ? (
        <ScheduleSearchDialog
          busy={scheduleBusy}
          resolution={scheduleResolution}
          territory={selectedTerritory}
          onClose={() => setScheduleDialogOpen(false)}
          onSave={saveSchedule}
        />
      ) : null}
      {profileDetailsOpen && activeProfile ? (
        <AudienceDetailsDialog
          profile={activeProfile}
          onClose={() => setProfileDetailsOpen(false)}
          actions={
            <div className="saved-search-detail-actions">
              {isAudienceView ? <button className="secondary" type="button" disabled={scheduleBusy || activeProfile.status !== "active"} onClick={() => void runActiveAudienceAgain()}>
                <RotateCw size={14} /> {scheduleBusy ? "Checking…" : "Run again"}
              </button> : null}
              {selectedTerritory && !isAudienceView ? (
                <>
                  <button className="secondary" type="button" disabled={scheduleBusy || selectedTerritory.status !== "active"} onClick={() => void runScheduledSearchNow()}>
                    <Play size={14} /> Refill now
                  </button>
                  <button className="secondary" type="button" disabled={scheduleBusy} onClick={() => void toggleSchedule()}>
                    {selectedTerritory.status === "active" ? <Pause size={14} /> : <Play size={14} />}
                    {selectedTerritory.status === "active" ? "Pause search" : "Resume search"}
                  </button>
                  <button className="secondary" type="button" disabled={scheduleBusy} onClick={() => void openScheduleDialog()}>
                    <CalendarClock size={14} /> Search settings
                  </button>
                </>
              ) : null}
                {!isGlobalView ? <>
                  <button
                    type="button"
                    disabled={!approvedShortlistContacts.length}
                    onClick={() => {
                      setProfileDetailsOpen(false);
                      setPendingExport({
                        scope: "Approved shortlist",
                        suggestedName: defaultExportFileName(exportName, "approved-shortlist"),
                        loadBusinesses: async () => approvedShortlistContacts,
                      });
                    }}
                  >
                    <Download size={14} />
                    Export approved shortlist
                  </button>
                  <button
                    type="button"
                    disabled={!webhookReady || sendingWebhook}
                    onClick={() => void sendCurrentApprovedShortlistWebhook()}
                  >
                    <PlugZap size={14} />
                    {sendingWebhook ? "Sending webhook..." : "Send approved to webhook"}
                  </button>
                  <button
                    type="button"
                    disabled={!selectedDiscoveryRun || !draftableShortlistContacts.length || draftingShortlist}
                    onClick={() => void draftCurrentShortlist()}
                  >
                    <Mail size={14} />
                    Generate drafts for shortlist
                  </button>
                </> : null}
                {selectedDiscoveryRun ? (
                  <>
                    <button type="button" onClick={() => void renameCurrentRun()}>
                      Rename search
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setProfileDetailsOpen(false);
                        window.location.assign(`/trace?run=${encodeURIComponent(selectedDiscoveryRunId)}`);
                      }}
                    >
                      <Workflow size={14} />
                      Inspect run
                    </button>
                  </>
                ) : null}
                {!isGlobalView && !selectedTerritory && !isAudienceView ? (
                  <button type="button" disabled={running} onClick={openRerunPrompt}>
                    <RotateCw size={14} />
                    Re-run search
                  </button>
                ) : null}
                {!isGlobalView && !selectedTerritory && !isAudienceView ? (
                  <button className="danger-item" type="button" onClick={() => void deleteCurrentRun()}>
                    <Trash2 size={14} />
                    Delete this search
                  </button>
                ) : null}
            </div>
          }
        />
      ) : null}
    </section>
  );
}

function AutoGrowTextarea({
  ariaLabel,
  value,
  onChange,
  compact = false,
  readOnly = false,
}: {
  ariaLabel: string;
  value: string;
  onChange: (value: string) => void;
  compact?: boolean;
  readOnly?: boolean;
}) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useLayoutEffect(() => {
    const element = textareaRef.current;
    if (!element) return;
    element.style.height = "auto";
    const maxHeight = compact ? 180 : 420;
    element.style.height = `${Math.min(element.scrollHeight, maxHeight)}px`;
    element.style.overflowY = element.scrollHeight > maxHeight ? "auto" : "hidden";
  }, [compact, value]);

  return (
    <textarea
      aria-label={ariaLabel}
      ref={textareaRef}
      rows={1}
      readOnly={readOnly}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

function textMessageSegmentCount(value: string) {
  if (!value.length) return 0;
  return value.length <= 160 ? 1 : Math.ceil(value.length / 153);
}

function outreachEvidenceLabel(evidence: OutreachPackageContent["evidence"][number]) {
  if (evidence.signal_key === "website_status" && evidence.value === "not_listed") return "No website listed";
  const booleanLabels: Record<string, [string, string]> = {
    primary_cta_present: ["Primary CTA present", "Primary CTA missing"],
    click_to_call_present: ["Click to call present", "Click to call missing"],
    complete_contact_details: ["Contact details complete", "Contact details incomplete"],
  };
  if (typeof evidence.value === "boolean" && booleanLabels[evidence.signal_key]) {
    return booleanLabels[evidence.signal_key][evidence.value ? 0 : 1];
  }
  const labels: Record<string, string> = {
    website_unavailable: "Website unavailable",
    mobile_viewport_missing: "Mobile setup missing",
    reviews_under_15: "Low review count",
  };
  return labels[evidence.signal_key] || evidence.label;
}

function formatLegacyGeneratedMessage(outreachPackage: OutreachPackage) {
  const body = outreachPackage.content.message.body.trim();
  const evidence = outreachPackage.content.evidence[0];
  const isMissingWebsite = evidence?.signal_key === "website_status" && evidence.value === "not_listed";
  const isLegacyWebsiteCopy = /\son businesses in\s/i.test(body)
    || body.toLowerCase().includes("that help local service businesses generate more qualified inquiries and quote requests");
  if (
    outreachPackage.provider !== "template"
    || !isMissingWebsite
    || !isLegacyWebsiteCopy
  ) {
    return outreachPackage.content;
  }

  return {
    ...outreachPackage.content,
    message: {
      body: [
        `Hi ${outreachPackage.business_name},`,
        "I noticed your business listing doesn't include a website.",
        "I help local service businesses launch modern websites that generate more quote requests. Would you be open to seeing a quick example?",
      ].join("\n\n"),
    },
  };
}

const OUTREACH_DRAFT_CHANNELS = ["email", "sms", "instagram", "call"] as const;
type OutreachDraftChannel = (typeof OUTREACH_DRAFT_CHANNELS)[number];

function outreachDraftChannelLabel(channel: OutreachDraftChannel) {
  return channel === "instagram"
    ? "Instagram"
    : channel === "sms"
      ? "Text"
      : channel === "email"
        ? "Email"
        : "Call";
}

function outreachDraftChannelIcon(channel: OutreachDraftChannel) {
  return channel === "instagram"
    ? Instagram
    : channel === "sms"
      ? MessageCircle
      : channel === "email"
        ? Mail
        : Phone;
}

function contactInstagramHandle(contact: DiscoveryResult) {
  const keys = [
    "instagram",
    "instagram_url",
    "instagram_handle",
    "social.instagram",
    "socials.instagram",
    "raw_payload.instagram",
    "raw_payload.instagram_url",
  ];
  for (const raw of getRawObjects(contact)) {
    for (const key of keys) {
      const value = rawValueToString(getRawValue(raw, key));
      if (value) return value;
    }
  }
  return "";
}

function contactCanReceiveOutreach(contact: DiscoveryResult, channel: OutreachDraftChannel) {
  if (channel === "email") return Boolean(contact.contact_email || contact.research?.contact_email);
  if (channel === "instagram") return Boolean(contactInstagramHandle(contact));
  if (channel === "sms" || channel === "call") return Boolean(getPhone(contact));
  return false;
}

function outreachReachabilityLabel(channel: OutreachDraftChannel, count: number) {
  if (channel === "email") return `email${count === 1 ? "" : "s"}`;
  if (channel === "instagram") return `Instagram account${count === 1 ? "" : "s"}`;
  return `phone number${count === 1 ? "" : "s"}`;
}

function generatedChannelText(channels: GeneratedOutreach["channels"] | undefined, channel: OutreachDraftChannel) {
  if (!channels) return "";
  if (channel === "instagram") return channels.instagram?.initial || "";
  if (channel === "sms") return channels.sms?.initial || "";
  if (channel === "email") {
    const email = channels.email;
    return email ? [`Subject: ${email.subject}`, email.body].filter(Boolean).join("\n\n") : "";
  }
  const call = channels.call;
  return call
    ? [call.opener, ...(call.talking_points || []).map((point) => `• ${point}`), call.close].filter(Boolean).join("\n\n")
    : "";
}

function firstDraftChannel(outreachPackage: OutreachPackage | null): OutreachDraftChannel {
  if (outreachPackage?.provider === "template") return "email";
  return OUTREACH_DRAFT_CHANNELS.find(
    (channel) => Boolean(outreachPackage?.content.generated_outreach?.channels[channel]),
  ) || "email";
}

function OutreachWorkspace({
  contact,
  bulkGeneratedPackage,
  mode = "shortlisted",
  onClose,
  onGetPackage,
  onGeneratePackage,
  onRequestDraft,
  onMarkSent,
  onMarkedContacted,
  onOutreachChanged,
  onDismiss,
  onDirtyChange,
  onSavePackage,
  persistent = false,
}: {
  contact: DiscoveryResult;
  bulkGeneratedPackage?: BatchDraftResult;
  mode?: "shortlisted" | "contacted";
  onClose: () => void;
  onGetPackage: () => Promise<OutreachPackage | null>;
  onGeneratePackage: (input: OutreachGenerationInput) => Promise<OutreachPackage>;
  onRequestDraft: (channel?: OutreachDraftChannel) => void;
  onMarkSent: (packageId: string, channel: OutreachDraftChannel) => Promise<void>;
  onMarkedContacted: () => Promise<void>;
  onOutreachChanged: () => Promise<void>;
  onDismiss: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
  onSavePackage: (packageId: string, content: OutreachPackageContent) => Promise<OutreachPackage>;
  persistent?: boolean;
}) {
  const { showToast } = useToast();
  const { territoryApi, gmailConnectionStatus, products } = useAppData();
  const integrations = products.find((product) => product.id === contact.product_id)?.integration_preferences;
  const leadId = contact.outreach_lead_id || contact.id;
  const [demo, setDemo] = useState<LeadDemo | null>(null);
  const [demoOpen, setDemoOpen] = useState(false);
  const [generatingDemoDrafts, setGeneratingDemoDrafts] = useState(false);
  const [demoGenerationError, setDemoGenerationError] = useState("");
  const [generatingFollowUp, setGeneratingFollowUp] = useState<FollowUpDraftChannel | null>(null);
  const [followUpError, setFollowUpError] = useState<{ channel: FollowUpDraftChannel; message: string }>();
  const [markingSent, setMarkingSent] = useState(false);
  const [outreachPackage, setOutreachPackage] = useState<OutreachPackage | null>(null);
  const [draft, setDraft] = useState<OutreachPackageContent | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [dirty, setDirty] = useState(false);
  const draftEditVersion = useRef(0);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [contextCopied, setContextCopied] = useState(false);
  const [channelCopied, setChannelCopied] = useState(false);
  const [dismissing, setDismissing] = useState(false);
  const [markFormOpen, setMarkFormOpen] = useState(false);
  const [requestedChannel, setActiveGeneratedChannel] = useState<OutreachDraftChannel>("email");
  const [savingGmailDraft, setSavingGmailDraft] = useState(false);
  const [savedGmailDraft, setSavedGmailDraft] = useState<{ contentKey: string; url: string }>();
  const [gmailDraftError, setGmailDraftError] = useState("");
  const lastBulkGeneratedPackage = useRef(bulkGeneratedPackage);
  const [headerMenuHost, setHeaderMenuHost] = useState<HTMLDivElement | null>(null);
  const tabId = useId();
  const isContactedHistory = mode === "contacted";

  useEffect(() => {
    let current = true;
    void territoryApi.getLeadDemo(leadId)
      .then((state) => { if (current) setDemo(state); })
      .catch(() => undefined);
    return () => { current = false; };
  }, [territoryApi, leadId]);

  const mapsListing = usesGoogleListing(contact);
  const websiteUrl = publicLink(contact.website_url) || publicLink(contact.research?.website_url);
  const address = getAddress(contact) || contact.geography || contact.research?.geography;

  const loadPackage = async () => {
    setLoading(true);
    setLoadError("");
    try {
      const existing = await onGetPackage();
      setOutreachPackage(existing);
      setDraft(existing?.content || null);
      setActiveGeneratedChannel(bulkGeneratedPackage?.channel ?? firstDraftChannel(existing));
      setDirty(false);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadPackage();
    return () => onDirtyChange(false);
  // Package loaders are intentionally scoped to the selected business.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contact.id]);

  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);

  useEffect(() => {
    if (loading || dirty || !bulkGeneratedPackage || bulkGeneratedPackage === lastBulkGeneratedPackage.current) return;
    lastBulkGeneratedPackage.current = bulkGeneratedPackage;
    setOutreachPackage(bulkGeneratedPackage.package);
    setDraft(bulkGeneratedPackage.package.content);
    setActiveGeneratedChannel(bulkGeneratedPackage.channel);
    setLoadError("");
  }, [bulkGeneratedPackage, loading, dirty]);

  useEffect(() => {
    if (!dirty || !draft || !outreachPackage || saveState === "saving" || saveState === "error") return;
    const timer = window.setTimeout(async () => {
      const version = draftEditVersion.current;
      setSaveState("saving");
      try {
        const saved = await onSavePackage(outreachPackage.id, draft);
        if (version !== draftEditVersion.current) {
          setSaveState("idle");
          return;
        }
        setOutreachPackage(saved);
        setDraft(saved.content);
        setDirty(false);
        setSaveState("saved");
      } catch {
        setSaveState(version === draftEditVersion.current ? "error" : "idle");
      }
    }, 700);
    return () => window.clearTimeout(timer);
  // Keep autosaves scoped to the open package and current edits.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dirty, draft, outreachPackage?.id, saveState]);

  const copyBusinessContext = async () => {
    const businessContextJson = buildBusinessContext(contact, jsonEvidence);
    try {
      await navigator.clipboard.writeText(businessContextJson);
      setContextCopied(true);
      window.setTimeout(() => setContextCopied(false), 1600);
      showToast({ title: "Business context copied", tone: "green" });
    } catch {
      showToast({ title: "Copy failed", tone: "red" });
    }
  };

  const regenerateDemoDraft = async () => {
    setGeneratingDemoDrafts(true);
    setDemoGenerationError("");
    try {
      const savedInput = outreachPackage?.content.outreach_input;
      const generated = await onGeneratePackage({
        ...savedInput,
        channels: [activeGeneratedChannel],
        concept_features: savedInput?.concept_features || [],
        persuasion_style: savedInput?.persuasion_style || "friendly_adviser",
      });
      setOutreachPackage(generated);
      setDraft(generated.content);
    } catch (error) {
      setDemoGenerationError(error instanceof Error ? error.message : String(error));
    } finally {
      setGeneratingDemoDrafts(false);
    }
  };

  const generateFollowUp = async (channel: FollowUpDraftChannel) => {
    if (!outreachPackage) return;
    const updated = await territoryApi.generateOutreachFollowUp(outreachPackage.id, channel);
    setOutreachPackage(updated);
    setDraft(updated.content);
  };

  const requestFollowUp = async (channel: FollowUpDraftChannel) => {
    if (generatingFollowUp || generatingDemoDrafts || dirty || saveState === "saving") return;
    setGeneratingFollowUp(channel);
    setFollowUpError(undefined);
    try {
      await generateFollowUp(channel);
    } catch (error) {
      setFollowUpError({ channel, message: error instanceof Error ? error.message : "Could not generate the follow-up." });
    } finally {
      setGeneratingFollowUp(null);
    }
  };

  const markChannelSent = async () => {
    if (!outreachPackage || markingSent) return;
    setMarkingSent(true);
    try {
      await onMarkSent(outreachPackage.id, activeGeneratedChannel);
    } catch (error) {
      showToast({ title: "Could not record the sent message", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setMarkingSent(false);
    }
  };

  const generatedOutreach = outreachPackage?.provider === "template"
    ? undefined
    : draft?.generated_outreach;
  const savedDraftChannels = OUTREACH_DRAFT_CHANNELS.filter((channel) => Boolean(generatedOutreach?.channels[channel]));
  const activeGeneratedChannel = savedDraftChannels.includes(requestedChannel)
    ? requestedChannel : savedDraftChannels[0] ?? requestedChannel;
  const channelDraft = generatedOutreach?.channels[activeGeneratedChannel];
  const followUpChannel = activeGeneratedChannel === "call" ? null : activeGeneratedChannel;
  const hasFollowUp = followUpChannel === "email" ? generatedOutreach?.channels.email?.follow_up_body
    : followUpChannel ? generatedOutreach?.channels[followUpChannel]?.follow_up : null;
  const channelCopy = generatedChannelText(generatedOutreach?.channels, activeGeneratedChannel);
  const contactPhone = getPhone(contact) || undefined;
  const instagramHandle = contactInstagramHandle(contact);
  const touchContacts = {
    email: contact.verification_status === "invalid" ? null : contact.contact_email || contact.research?.contact_email,
    phone: contactPhone,
  };
  const availableDraftChannels: OutreachDraftChannel[] = [];
  if (touchContacts.email) availableDraftChannels.push("email");
  if (contactPhone) availableDraftChannels.push("call");
  if (instagramHandle) availableDraftChannels.push("instagram");
  const gmailDrafts = integrations?.gmail_drafts === false ? undefined : gmailConnectionStatus?.drafts;
  const emailDraft = generatedOutreach?.channels.email;
  const emailContentKey = JSON.stringify([
    outreachPackage?.id, gmailDrafts?.email_address, touchContacts.email, emailDraft?.subject, emailDraft?.body,
  ]);
  const gmailDraftLink = savedGmailDraft?.contentKey === emailContentKey ? savedGmailDraft.url : undefined;
  const gmailDraftConnected = gmailDrafts?.configured && gmailDrafts.connected && !gmailDrafts.error;
  const saveToGmail = async () => {
    if (!outreachPackage || dirty || savingGmailDraft || !gmailDraftConnected) return;
    setSavingGmailDraft(true);
    setGmailDraftError("");
    try {
      const saved = await territoryApi.saveGmailDraft(outreachPackage.id);
      setSavedGmailDraft({ contentKey: emailContentKey, url: saved.view_url });
    } catch (error) {
      setGmailDraftError(error instanceof Error ? error.message : "Could not save to Gmail Drafts.");
    } finally {
      setSavingGmailDraft(false);
    }
  };
  const markPrefill = {
    channel: activeGeneratedChannel === "call" ? "phone" as const
      : activeGeneratedChannel === "sms" ? "text" as const : activeGeneratedChannel,
    recipient: activeGeneratedChannel === "email" ? touchContacts.email || undefined
      : activeGeneratedChannel === "call" || activeGeneratedChannel === "sms" ? contactPhone : undefined,
    subject: activeGeneratedChannel === "email" ? generatedOutreach?.channels.email?.subject : undefined,
    body: (activeGeneratedChannel === "email" ? generatedOutreach?.channels.email?.body : channelCopy) || undefined,
    sender: gmailConnectionStatus?.connected ? gmailConnectionStatus.email_address || undefined : undefined,
    demo_url: demo?.tracking_available && demo.approved_at ? undefined : demo?.url || outreachPackage?.content.outreach_input?.concept_url || undefined,
  };
  const copyChannel = async () => {
    try {
      await navigator.clipboard.writeText(channelCopy);
      setChannelCopied(true);
      window.setTimeout(() => setChannelCopied(false), 1600);
      showToast({ title: "Channel draft copied", tone: "green" });
    } catch {
      showToast({ title: "Copy failed", tone: "red" });
    }
  };

  const updateGeneratedChannel = (
    channel: OutreachDraftChannel,
    field: string,
    value: string,
  ) => {
    if (!draft?.generated_outreach || generatingDemoDrafts || generatingFollowUp) return;
    const current = draft.generated_outreach;
    const channelValue = current.channels[channel];
    const nextChannel = field === "talking_points"
      ? { ...channelValue, talking_points: value.split("\n").map((item) => item.trim()).filter(Boolean) }
      : { ...channelValue, [field]: value };
    draftEditVersion.current += 1;
    setDraft({
      ...draft,
      generated_outreach: {
        ...current,
        channels: { ...current.channels, [channel]: nextChannel },
      },
    });
    setDirty(true);
    setSaveState((current) => current === "saving" ? current : "idle");
  };

  const closeWorkspace = () => {
    if (dirty && !window.confirm("Discard unsaved outreach changes?")) return;
    onClose();
  };

  const dismissBusiness = async () => {
    if (dismissing || dirty || saveState === "saving") return;
    if (!window.confirm(`Dismiss ${contact.company_name}? It will move to Dismissed.`)) return;
    setDismissing(true);
    setLoadError("");
    try {
      await onDismiss();
      showToast({ title: "Moved to Dismissed", tone: "green" });
      onClose();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setLoadError(message);
      showToast({ title: "Could not dismiss business", message, tone: "red" });
    } finally {
      setDismissing(false);
    }
  };

  const jsonEvidence = draft?.evidence?.length
    ? draft.evidence
    : visibleAudienceEvidence(contact).map((item) => ({
        signal_key: item.signalKey,
        label: item.signalKey.replace(/_/g, " "),
        statement: item.statement,
        value: item.value as string | number | boolean | null,
      }));
  const businessJsonPanel = isContactedHistory && !mapsListing ? (
    <section className="outreach-business-json">
      <header>
        <button type="button" onClick={() => void copyBusinessContext()}>
          {contextCopied ? <Check size={14} /> : <Copy size={14} />}
          {contextCopied ? "Copied" : "Copy JSON"}
        </button>
      </header>
      <div className="outreach-business-json-body">
        <pre>{buildBusinessContext(contact, jsonEvidence)}</pre>
      </div>
    </section>
  ) : undefined;

  return (
    <div className={persistent ? "contact-drawer-overlay outreach-overlay open is-persistent" : "contact-drawer-overlay outreach-overlay open"}>
      {persistent ? null : <button className="contact-drawer-backdrop" type="button" aria-label="Close outreach" onClick={closeWorkspace} />}
      <aside className="contact-drawer-panel outreach-workspace" aria-label={`Outreach for ${leadDisplayName(contact)}`}>
        <header className="outreach-workspace-header">
          <div className="outreach-header-content">
            <div className="outreach-header-identity">
              <strong><LeadName contact={contact} /></strong>
              {!mapsListing ? <small className="outreach-business-address">{[address, contactListCategoryLabel(contact)].filter(Boolean).join(" · ")}</small> : null}
              <div className="outreach-business-links">
                {!mapsListing && websiteUrl ? <a href={websiteUrl} target="_blank" rel="noreferrer"
                  title={websiteUrl}>{displayUrl(websiteUrl)}</a> : null}
              </div>
            </div>
          </div>
          <div className="outreach-header-actions">
            {isContactedHistory ? <div ref={setHeaderMenuHost} /> : demo?.enabled ? (
              <OutreachHeaderMenu>{(close) => (
                <button type="button" onClick={() => { close(); setDemoOpen(true); }}>Demo</button>
              )}</OutreachHeaderMenu>
            ) : null}
            <button aria-label="Close outreach" title="Close" type="button" onClick={closeWorkspace}><X size={17} /></button>
          </div>
        </header>

        {demoOpen && demo?.enabled ? createPortal(
          <Modal title="Demo" className="lead-demo-dialog" onClose={() => setDemoOpen(false)}>
            <LeadDemoPanel api={territoryApi} leadId={leadId} demo={demo} onChange={setDemo}
              generationAllowed={integrations?.anthropic_drafts !== false} />
          </Modal>,
          document.body,
        ) : null}

        {markFormOpen ? <OutreachTouchForm
          mode="mark"
          demoLink={demo?.tracking_available && demo.approved_at
            ? async (channel) => (await territoryApi.createDemoTrackingLink(leadId, channel)).url : undefined}
          prefill={markPrefill}
          contacts={touchContacts}
          onClose={() => setMarkFormOpen(false)}
          onSave={async (input) => {
            await territoryApi.recordOutreachTouch(leadId, input);
            showToast({ title: "Moved to Contacted", tone: "green" });
            await onMarkedContacted();
          }}
        /> : null}
        {isContactedHistory ? (
          <div className="outreach-tab-layout">
            <ContactedOutreach api={territoryApi}
              lead={{ ...contact, contact_phone: contactPhone }} onChanged={onOutreachChanged}
              instagramHandle={instagramHandle} contactFormUrl={getContactUrl(contact)}
              demo={demo} drafts={generatedOutreach?.channels}
              onGenerateFollowUp={outreachPackage && generatedOutreach ? generateFollowUp : undefined}
              businessJson={businessJsonPanel} headerMenuHost={headerMenuHost} smsEnabled={integrations?.sms !== false} />
          </div>
        ) : (
          <div className="outreach-tab-layout">
            <OutreachChannelBar channels={savedDraftChannels} label={outreachDraftChannelLabel}
              selected={activeGeneratedChannel} tabId={tabId} onSelect={(channel) => {
                setActiveGeneratedChannel(channel);
                setChannelCopied(false);
                setDemoGenerationError("");
              }} onAdd={() => onRequestDraft()}
              disabled={loading || dirty || saveState === "saving" || generatingDemoDrafts || Boolean(generatingFollowUp)} />
            <div className="generated-outreach-canvas"
              id={savedDraftChannels.length ? `${tabId}-messages` : undefined}
              role={savedDraftChannels.length ? "tabpanel" : undefined}
              aria-labelledby={savedDraftChannels.length ? `${tabId}-${activeGeneratedChannel}` : undefined}>
              {loading ? (
                <div className="outreach-template-status" role="status">
                  <RotateCw className="spin" size={18} /><strong>Loading outreach…</strong>
                </div>
              ) : !channelDraft && loadError ? (
                <section className="generated-channel-workspace generated-channel-empty">
                  <strong>Could not load outreach</strong>
                  <p role="alert">{loadError}</p>
                  <button type="button" className="secondary" onClick={() => void loadPackage()}>Retry</button>
                </section>
              ) : !channelDraft ? (
                <OutreachEmptyActions channels={availableDraftChannels} label={outreachDraftChannelLabel}
                  icon={outreachDraftChannelIcon} message="No drafts yet."
                  onSelect={onRequestDraft} onAdd={() => onRequestDraft()} />
              ) : generatedOutreach ? (
                <section className="generated-channel-workspace">
                  <div className="generated-channel-editor">
                    {activeGeneratedChannel === "instagram" && generatedOutreach.channels.instagram ? (
                      <>
                        <label><span>Initial message</span><AutoGrowTextarea ariaLabel="Instagram initial message" value={generatedOutreach.channels.instagram.initial} onChange={(value) => updateGeneratedChannel("instagram", "initial", value)} /></label>
                        {generatedOutreach.channels.instagram.follow_up != null ? (
                          <label><span>Follow-up</span><AutoGrowTextarea ariaLabel="Instagram follow-up" value={generatedOutreach.channels.instagram.follow_up} onChange={(value) => updateGeneratedChannel("instagram", "follow_up", value)} /></label>
                        ) : null}
                      </>
                    ) : null}
                    {activeGeneratedChannel === "sms" && generatedOutreach.channels.sms ? (
                      <>
                        <label><span>Initial text</span><AutoGrowTextarea ariaLabel="Text initial message" value={generatedOutreach.channels.sms.initial} onChange={(value) => updateGeneratedChannel("sms", "initial", value)} /></label>
                        {generatedOutreach.channels.sms.follow_up != null ? (
                          <label><span>Follow-up</span><AutoGrowTextarea ariaLabel="Text follow-up" value={generatedOutreach.channels.sms.follow_up} onChange={(value) => updateGeneratedChannel("sms", "follow_up", value)} /></label>
                        ) : null}
                      </>
                    ) : null}
                    {activeGeneratedChannel === "email" && generatedOutreach.channels.email ? (
                      <>
                        <p className="gmail-draft-recipient">To {touchContacts.email || "Email unavailable"}</p>
                        <label><span>Subject</span><input value={generatedOutreach.channels.email.subject} onChange={(event) => updateGeneratedChannel("email", "subject", event.target.value)} /></label>
                        <label><span>Email</span><AutoGrowTextarea ariaLabel="Email body" value={generatedOutreach.channels.email.body} onChange={(value) => updateGeneratedChannel("email", "body", value)} /></label>
                        {generatedOutreach.channels.email.follow_up_body != null ? (
                          <>
                            <label><span>Follow-up subject</span><input value={generatedOutreach.channels.email.follow_up_subject ?? ""} onChange={(event) => updateGeneratedChannel("email", "follow_up_subject", event.target.value)} /></label>
                            <label><span>Follow-up</span><AutoGrowTextarea ariaLabel="Email follow-up" value={generatedOutreach.channels.email.follow_up_body} onChange={(value) => updateGeneratedChannel("email", "follow_up_body", value)} /></label>
                          </>
                        ) : null}
                      </>
                    ) : null}
                    {activeGeneratedChannel === "call" && generatedOutreach.channels.call ? (
                      <>
                        <label><span>Opener</span><AutoGrowTextarea ariaLabel="Call opener" value={generatedOutreach.channels.call.opener} onChange={(value) => updateGeneratedChannel("call", "opener", value)} /></label>
                        <label><span>Talking points</span><AutoGrowTextarea ariaLabel="Call talking points" value={generatedOutreach.channels.call.talking_points.join("\n")} onChange={(value) => updateGeneratedChannel("call", "talking_points", value)} /></label>
                        <label><span>Close</span><AutoGrowTextarea ariaLabel="Call close" value={generatedOutreach.channels.call.close} onChange={(value) => updateGeneratedChannel("call", "close", value)} /></label>
                      </>
                    ) : null}
                    {loadError || demoGenerationError ? <p className="outreach-generation-error"><AlertTriangle size={14} />{loadError || demoGenerationError}</p> : null}
                    {followUpError?.channel === activeGeneratedChannel ? <p role="alert" className="outreach-generation-error">{followUpError.message}</p> : null}
                    {activeGeneratedChannel === "email" && gmailDraftError ? (
                      <p role="alert" className="outreach-generation-error">{gmailDraftError}</p>
                    ) : null}
                  </div>

                  <footer className="generated-channel-footer">
                    {saveState !== "idle" ? <em className={`is-${saveState}`}>{saveState === "saving" ? "Saving…" : saveState === "saved" ? "Saved" : "Save failed"}</em> : null}
                    {saveState === "error" ? <button className="secondary" type="button" onClick={() => setSaveState("idle")}>Retry save</button> : null}
                    {followUpChannel && !hasFollowUp ? (
                      <button className="secondary" type="button"
                        disabled={dirty || Boolean(generatingFollowUp) || generatingDemoDrafts || saveState === "saving"}
                        onClick={() => void requestFollowUp(followUpChannel)}>
                        <Sparkles size={14} />{generatingFollowUp === followUpChannel ? "Generating follow-up…" : "Generate follow-up"}
                      </button>
                    ) : null}
                    {channelCopy ? <button type="button" onClick={() => void copyChannel()}>{channelCopied ? <Check size={14} /> : <Copy size={14} />}{channelCopied ? "Copied" : "Copy"}</button> : null}
                    {activeGeneratedChannel === "email" && touchContacts.email && gmailDraftConnected ? (
                      gmailDraftLink ? (
                        <a href={gmailDraftLink} target="_blank" rel="noreferrer"><ExternalLink size={14} />Open in Gmail</a>
                      ) : (
                        <button type="button" className="secondary"
                          disabled={dirty || savingGmailDraft || generatingDemoDrafts || saveState === "saving"}
                          onClick={() => void saveToGmail()}>
                          <Mail size={14} />{savingGmailDraft ? "Saving to Gmail…" : savedGmailDraft ? "Save as new Gmail draft" : "Save to Gmail Drafts"}
                        </button>
                      )
                    ) : null}
                    {activeGeneratedChannel === "email" && touchContacts.email && !gmailDraftConnected && gmailDrafts?.configured ? (
                      <em>Connect Gmail drafts under Tools in Settings.</em>
                    ) : null}
                    {channelCopy && activeGeneratedChannel === "sms" && integrations?.sms !== false ? (
                      <SmsSendControl api={territoryApi} leadId={leadId} recipient={contactPhone} draft={channelCopy}
                        onSent={(status) => {
                          const confirmed = status === "sent" || status === "delivered";
                          showToast({ title: smsStatusLabels[status], tone: status === "failed" ? "red" : confirmed ? "green" : undefined });
                          if (confirmed) void onMarkedContacted();
                        }} />
                    ) : null}
                    {demo?.status === "approved" ? (
                      <button className="secondary" type="button" disabled={dirty || generatingDemoDrafts || Boolean(generatingFollowUp) || saveState === "saving"}
                        onClick={() => void regenerateDemoDraft()}>
                        {generatingDemoDrafts ? "Generating…" : channelCopy ? "Regenerate" : "Generate"}
                      </button>
                    ) : null}
                    {channelCopy && activeGeneratedChannel !== "call" ? (
                      <button className="secondary" type="button" disabled={dirty || markingSent || saveState === "saving"}
                        onClick={() => void markChannelSent()}>{markingSent ? "Saving…" : "Mark sent"}</button>
                    ) : null}
                  </footer>
                </section>
              ) : null}
            </div>
          </div>
        )}
        {!isContactedHistory ? (
          <footer className="drawer-footer drawer-action-footer">
            <div className="drawer-footer-secondary">
              <button
                disabled={dismissing || dirty || saveState === "saving"}
                type="button"
                onClick={() => void dismissBusiness()}
              >
                {dismissing ? "Dismissing…" : "Dismiss"}
              </button>
            </div>
            <button
              className="drawer-primary-action"
              disabled={dismissing || dirty || saveState === "saving"}
              type="button"
              onClick={() => setMarkFormOpen(true)}
            >
              Contacted
            </button>
          </footer>
        ) : null}
      </aside>
    </div>
  );
}

export function LegacyOutreachWorkspace({
  contact,
  onClose,
  onGeneratePackage,
  onGetPackage,
  onDirtyChange,
  onSavePackage,
  onClassifyResponse,
  onRecordEvent,
  onPrepareMessage,
  persistent = false,
}: {
  contact: DiscoveryResult;
  onClose: () => void;
  onGeneratePackage: () => Promise<OutreachPackage>;
  onGetPackage: () => Promise<OutreachPackage | null>;
  onDirtyChange: (dirty: boolean) => void;
  onSavePackage: (packageId: string, content: OutreachPackageContent) => Promise<OutreachPackage>;
  onClassifyResponse: (packageId: string, channel: OutreachChannel, responseText: string) => Promise<OutreachResponseClassification>;
  onRecordEvent: (packageId: string, event: { channel: OutreachChannel; event_type: string; variant_id?: string | null; metadata?: Record<string, unknown> }) => Promise<unknown>;
  onPrepareMessage: (packageId: string) => Promise<Message>;
  persistent?: boolean;
}) {
  const { showToast } = useToast();
  const [outreachPackage, setOutreachPackage] = useState<OutreachPackage | null>(null);
  const [draft, setDraft] = useState<OutreachPackageContent | null>(null);
  const [activeChannel, setActiveChannel] = useState<OutreachChannel>("message");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [autoSaveStatus, setAutoSaveStatus] = useState<"idle" | "saved" | "saving" | "error">("idle");
  const [copiedChannel, setCopiedChannel] = useState<OutreachChannel | null>(null);
  const [responseOpen, setResponseOpen] = useState(false);
  const [responseText, setResponseText] = useState("");
  const [responseResult, setResponseResult] = useState<OutreachResponseClassification | null>(null);
  const [responseBusy, setResponseBusy] = useState(false);
  const [messagePreparing, setMessagePreparing] = useState(false);
  const [channelIndicator, setChannelIndicator] = useState({ left: 0, width: 0 });
  const failedAutoSaveFingerprintRef = useRef("");
  const onSavePackageRef = useRef(onSavePackage);
  const copyFeedbackTimerRef = useRef<number | null>(null);
  const saveFeedbackTimerRef = useRef<number | null>(null);
  const channelSwitcherRef = useRef<HTMLElement | null>(null);
  const channelButtonRefs = useRef<Partial<Record<OutreachChannel, HTMLButtonElement | null>>>({});
  const displayedChannels = useMemo<OutreachChannel[]>(() => {
    if (!outreachPackage) return [];
    return outreachPackage.channels;
  }, [outreachPackage]);
  const hasUnsavedChanges = Boolean(
    outreachPackage
    && draft
    && JSON.stringify(draft) !== JSON.stringify(outreachPackage.content),
  );
  const draftFingerprint = draft ? JSON.stringify(draft) : "";

  useEffect(() => {
    onSavePackageRef.current = onSavePackage;
  }, [onSavePackage]);

  useEffect(() => () => {
    if (copyFeedbackTimerRef.current !== null) window.clearTimeout(copyFeedbackTimerRef.current);
    if (saveFeedbackTimerRef.current !== null) window.clearTimeout(saveFeedbackTimerRef.current);
  }, []);

  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeUnload);
    return () => window.removeEventListener("beforeunload", warnBeforeUnload);
  }, [hasUnsavedChanges]);

  useEffect(() => {
    onDirtyChange(hasUnsavedChanges);
    return () => onDirtyChange(false);
  }, [hasUnsavedChanges, onDirtyChange]);

  useEffect(() => {
    if (
      !outreachPackage
      || !draft
      || !hasUnsavedChanges
      || autoSaveStatus === "saving"
      || failedAutoSaveFingerprintRef.current === draftFingerprint
    ) return undefined;

    const packageId = outreachPackage.id;
    const content = draft;
    const fingerprint = draftFingerprint;
    const timeout = window.setTimeout(() => {
      setAutoSaveStatus("saving");
      void onSavePackageRef.current(packageId, content)
        .then((value) => {
          failedAutoSaveFingerprintRef.current = "";
          setOutreachPackage(value);
          setDraft((current) => (
            current && JSON.stringify(current) === fingerprint ? value.content : current
          ));
          setAutoSaveStatus("saved");
          if (saveFeedbackTimerRef.current !== null) window.clearTimeout(saveFeedbackTimerRef.current);
          saveFeedbackTimerRef.current = window.setTimeout(() => {
            setAutoSaveStatus("idle");
            saveFeedbackTimerRef.current = null;
          }, 1400);
        })
        .catch((error) => {
          failedAutoSaveFingerprintRef.current = fingerprint;
          setAutoSaveStatus("error");
          showToast({
            title: "Could not save draft",
            message: error instanceof Error ? error.message : String(error),
            tone: "red",
          });
        });
    }, 600);

    return () => window.clearTimeout(timeout);
  }, [autoSaveStatus, draft, draftFingerprint, hasUnsavedChanges, outreachPackage, showToast]);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setOutreachPackage(null);
    setDraft(null);
    setActiveChannel("message");
    setLoadError("");
    setAutoSaveStatus("idle");
    setResponseOpen(false);
    setResponseText("");
    setResponseResult(null);
    failedAutoSaveFingerprintRef.current = "";
    if (!contact.id.startsWith("audience_result_")) {
      setLoading(false);
      return () => { current = false; };
    }
    void (async () => {
      try {
        let value = await onGetPackage();
        if (!current) return;
        if (!value) value = await onGeneratePackage();
        if (!current) return;
        const initialContent = formatLegacyGeneratedMessage(value);
        setOutreachPackage(value);
        setDraft(initialContent);
        setActiveChannel(value.channels[0] || "message");
      } catch (error) {
        if (current) {
          setLoadError(error instanceof Error ? error.message : String(error));
        }
      } finally {
        if (current) setLoading(false);
      }
    })();
    return () => { current = false; };
  }, [contact.id]);

  useEffect(() => {
    if (displayedChannels.includes(activeChannel)) return;
    setActiveChannel(displayedChannels[0] || "message");
  }, [activeChannel, displayedChannels]);

  useLayoutEffect(() => {
    const switcher = channelSwitcherRef.current;
    const activeButton = channelButtonRefs.current[activeChannel];
    if (!switcher || !activeButton) return undefined;

    const updateIndicator = () => {
      setChannelIndicator({ left: activeButton.offsetLeft, width: activeButton.offsetWidth });
    };
    updateIndicator();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(updateIndicator);
    observer?.observe(switcher);
    window.addEventListener("resize", updateIndicator);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", updateIndicator);
    };
  }, [activeChannel, displayedChannels]);

  const generate = async () => {
    if (busy) return;
    setBusy(true);
    setLoadError("");
    try {
      const value = await onGeneratePackage();
      const initialContent = formatLegacyGeneratedMessage(value);
      setOutreachPackage(value);
      setDraft(initialContent);
      setActiveChannel(value.channels[0] || "message");
      showToast({ title: "Outreach ready", message: "Review and edit before using it.", tone: "green" });
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
      showToast({ title: "Could not prepare outreach", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setBusy(false);
    }
  };

  const copyText = async (value: string, label: string, eventType = "draft_copied") => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedChannel(activeChannel);
      if (copyFeedbackTimerRef.current !== null) window.clearTimeout(copyFeedbackTimerRef.current);
      copyFeedbackTimerRef.current = window.setTimeout(() => {
        setCopiedChannel(null);
        copyFeedbackTimerRef.current = null;
      }, 1400);
      showToast({
        title: `${label} copied`,
        message: hasUnsavedChanges ? "The copied text includes your unsaved edits." : undefined,
        tone: "green",
      });
      if (outreachPackage) {
        void onRecordEvent(outreachPackage.id, {
          channel: activeChannel,
          event_type: eventType,
          variant_id: outreachPackage.content.strategy?.selected_variant,
        }).catch(() => undefined);
      }
    } catch {
      showToast({ title: "Copy failed", tone: "red" });
    }
  };

  const prepareEmailMessage = async () => {
    if (!outreachPackage || !draft || messagePreparing) return;
    setMessagePreparing(true);
    try {
      const saved = await onSavePackage(outreachPackage.id, draft);
      setOutreachPackage(saved);
      const message = await onPrepareMessage(saved.id);
      showToast({
        title: "Email draft ready for approval",
        message: `Draft ${message.status.replace(/_/g, " ")}.`,
        tone: "green",
      });
    } catch (error) {
      showToast({
        title: "Could not prepare email",
        message: error instanceof Error ? error.message : String(error),
        tone: "red",
      });
    } finally {
      setMessagePreparing(false);
    }
  };

  const channelMeta: Record<OutreachChannel, { label: string; icon: ReactNode }> = {
    message: { label: "Text", icon: <MessageCircle size={16} /> },
    call: { label: "Call", icon: <Phone size={16} /> },
    form: { label: "Form", icon: <FileText size={16} /> },
    email: { label: "Email", icon: <Mail size={16} /> },
  };
  const editorTitle = activeChannel === "message"
    ? "Text message"
    : activeChannel === "call"
      ? "Call script"
      : activeChannel === "form"
        ? "Website form message"
        : "Email draft";
  const messageSegments = draft ? textMessageSegmentCount(draft.message.body) : 0;
  const editorSubtitle = activeChannel === "message"
    ? `${draft?.message.body.length || 0} characters · ${messageSegments} SMS ${messageSegments === 1 ? "segment" : "segments"}`
    : activeChannel === "call"
      ? draft?.call
        ? `${draft.call.branches?.length || 0} response paths`
        : "No phone number"
      : activeChannel === "form"
        ? "Message for the business contact form"
        : outreachPackage?.email || "No address found";
  const saveState = autoSaveStatus === "error" && failedAutoSaveFingerprintRef.current === draftFingerprint
    ? "error"
    : hasUnsavedChanges || autoSaveStatus === "saving"
      ? "saving"
      : autoSaveStatus === "saved"
        ? "saved"
        : "idle";
  const selectedCallBranch = draft?.call?.branches?.find(
    (branch) => branch.key === draft.call?.selected_branch,
  );
  const classifyResponse = async () => {
    if (!outreachPackage || !responseText.trim() || responseBusy) return;
    setResponseBusy(true);
    try {
      setResponseResult(await onClassifyResponse(outreachPackage.id, activeChannel, responseText.trim()));
    } catch (error) {
      showToast({ title: "Could not classify response", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setResponseBusy(false);
    }
  };
  const recordResponseOutcome = async (eventType: "positive_reply" | "negative_reply" | "meeting_booked") => {
    if (!outreachPackage) return;
    try {
      await onRecordEvent(outreachPackage.id, {
        channel: activeChannel,
        event_type: eventType,
        variant_id: outreachPackage.content.strategy?.selected_variant,
        metadata: responseResult ? { category: responseResult.category } : {},
      });
      showToast({ title: "Outcome recorded", tone: "green" });
    } catch (error) {
      showToast({ title: "Could not record outcome", message: error instanceof Error ? error.message : String(error), tone: "red" });
    }
  };
  const footerNote = activeChannel === "message"
    ? { label: outreachPackage?.phone ? "Send text to" : "Copy text to send", value: outreachPackage?.phone }
    : activeChannel === "call"
      ? { label: outreachPackage?.phone ? "Call" : "No phone number on file", value: outreachPackage?.phone }
      : activeChannel === "form"
        ? { label: outreachPackage?.contact_url ? "Open the website form and paste the copied message." : "No website form found", value: null }
        : { label: outreachPackage?.email ? "Send email to" : "No email address on file", value: outreachPackage?.email };
  const copyValue = !draft
    ? ""
    : activeChannel === "message"
      ? draft.message.body
      : activeChannel === "form"
        ? draft.form?.body || ""
      : activeChannel === "email"
          ? [`Subject: ${draft.email?.subject || ""}`, draft.email?.body || ""].join("\n\n")
          : [
              draft.call?.opener,
              draft.call?.permission,
              draft.call?.observation,
              draft.call?.discovery_question,
              selectedCallBranch?.acknowledgement,
              selectedCallBranch?.question,
              selectedCallBranch?.value_hypothesis,
              selectedCallBranch?.next_step,
              selectedCallBranch ? null : draft.call?.ask,
            ].filter(Boolean).join("\n\n");
  const closeWorkspace = () => {
    if (hasUnsavedChanges && !window.confirm("Discard unsaved outreach changes?")) return;
    onClose();
  };
  const copyBusinessContext = async () => {
    try {
      await navigator.clipboard.writeText(buildBusinessContext(contact, draft?.evidence || []));
      showToast({ title: "Business context copied", tone: "green" });
    } catch {
      showToast({ title: "Copy failed", tone: "red" });
    }
  };

  return (
    <div className={persistent ? "contact-drawer-overlay outreach-overlay open is-persistent" : "contact-drawer-overlay outreach-overlay open"}>
      {persistent ? null : <button className="contact-drawer-backdrop" type="button" aria-label="Close outreach" onClick={closeWorkspace} />}
      <aside className="contact-drawer-panel outreach-workspace" aria-label={`Outreach for ${contact.company_name}`}>
        <header className="outreach-workspace-header">
          <div className="outreach-header-content">
            <div className="outreach-header-identity">
              <strong><LeadName contact={contact} /></strong>
              {!usesGoogleListing(contact) ? <small>{[contact.geography, contactListCategoryLabel(contact)].filter(Boolean).join(" · ")}</small> : null}
            </div>
          </div>
          <div className="outreach-header-actions">
            <button className="outreach-copy-context" title="Copy business details" type="button" onClick={() => void copyBusinessContext()}><Copy size={14} /> Copy</button>
            <button aria-label="Close outreach" title="Close" type="button" onClick={closeWorkspace}><X size={17} /></button>
          </div>
        </header>

        {outreachPackage && draft ? (
          <>
            <div className="outreach-canvas">
              <section className="outreach-signals" aria-label="Verified opportunity">
                <span className="outreach-section-label">{draft.evidence.every((item) => item.signal_key === "shortlisted_interest") ? "Outreach approach" : "Verified opportunity"}</span>
                <div className="outreach-signal-list">
                  {draft.evidence.map((evidence) => (
                    <span className="outreach-signal-chip" key={`${evidence.signal_key}:${String(evidence.value)}`} title={evidence.statement}>
                      <Check size={13} />
                      {outreachEvidenceLabel(evidence)}
                    </span>
                  ))}
                </div>
                <div className="outreach-channel-availability" aria-label="Available contact channels">
                  <span>Available:</span>
                  {outreachPackage.phone ? <em><Phone size={12} /> Phone on file</em> : null}
                  {outreachPackage.contact_url ? <em><FileText size={12} /> Website form</em> : null}
                  {outreachPackage.email ? <em><Mail size={12} /> Email</em> : null}
                  {!outreachPackage.phone && !outreachPackage.contact_url && !outreachPackage.email
                    ? <em>No direct channel found</em>
                    : null}
                </div>
              </section>

              {draft.strategy ? (
                <details className="outreach-pitch-structure" open>
                  <summary>
                    <span><strong>Pitch structure</strong><small>One grounded pitch, adapted to each channel</small></span>
                    <em>5 parts</em>
                  </summary>
                  <ol>
                    <li>
                      <span>1</span>
                      <div><strong>Who you are</strong><p>{draft.strategy.seller_positioning}</p></div>
                    </li>
                    <li>
                      <span>2</span>
                      <div><strong>Specific detail</strong><p>{draft.strategy.observation}</p></div>
                    </li>
                    <li>
                      <span>3</span>
                      <div><strong>Opportunity</strong><p>{draft.strategy.value_hypothesis}</p></div>
                    </li>
                    <li className="is-optional">
                      <span>4</span>
                      <div><strong>Proof <em>optional</em></strong><p>Include a concept or short video only when one exists.</p></div>
                    </li>
                    <li>
                      <span>5</span>
                      <div><strong>Soft call to action</strong><p>{draft.strategy.next_step}</p></div>
                    </li>
                  </ol>
                </details>
              ) : null}

              <section className={`outreach-editor-card is-${activeChannel}`}>
                <header className="outreach-editor-header">
                  <div className="outreach-editor-identity">
                    <span className="outreach-editor-channel-icon">{channelMeta[activeChannel].icon}</span>
                    <strong>{editorTitle}</strong>
                  </div>
                  <div className="outreach-editor-tools">
                    <span className="outreach-editor-meta">{editorSubtitle}</span>
                    <button
                      aria-expanded={responseOpen}
                      className={responseOpen ? "outreach-response-toggle active" : "outreach-response-toggle"}
                      title="Handle a prospect response"
                      type="button"
                      onClick={() => setResponseOpen((current) => !current)}
                    ><MessageCircle size={14} /><span>Response</span></button>
                    {copyValue ? (
                      <>
                        {saveState !== "idle" ? (
                          <span className={`outreach-draft-state is-${saveState}`}>
                            {saveState === "error" ? <AlertTriangle size={12} /> : saveState === "saving" ? <RotateCw size={12} /> : <Check size={12} />}
                            {saveState === "error" ? "Save failed" : saveState === "saving" ? "Saving" : "Saved"}
                          </span>
                        ) : null}
                        <button
                          aria-label={`Copy ${channelMeta[activeChannel].label.toLowerCase()} draft`}
                          className="outreach-inline-copy"
                          title="Copy current draft"
                          type="button"
                          onClick={() => void copyText(copyValue, channelMeta[activeChannel].label)}
                        >
                          <span aria-live="polite" className={copiedChannel === activeChannel ? "outreach-copy-feedback show" : "outreach-copy-feedback"}>Copied</span>
                          <Copy size={15} />
                        </button>
                      </>
                    ) : null}
                    {activeChannel === "email" && draft.email ? (
                      <button
                        className="outreach-response-toggle"
                        disabled={messagePreparing}
                        type="button"
                        onClick={() => void prepareEmailMessage()}
                      >
                        <Send size={14} />
                        <span>{messagePreparing ? "Preparing..." : "Prepare to send"}</span>
                      </button>
                    ) : null}
                    {activeChannel === "form" && outreachPackage.contact_url ? (
                      <a
                        aria-label="Open contact form"
                        className="outreach-inline-copy"
                        href={outreachPackage.contact_url}
                        onClick={() => {
                          if (draft.form?.body) void copyText(draft.form.body, "Form message");
                        }}
                        rel="noreferrer"
                        target="_blank"
                        title="Copy message and open contact form"
                      >
                        <ExternalLink size={15} />
                      </a>
                    ) : null}
                  </div>
                </header>
                <div className="outreach-editor-body">
                {activeChannel === "message" ? (
                  <div className="outreach-editor-field outreach-message-editor">
                    <AutoGrowTextarea ariaLabel="Text message" value={draft.message.body} onChange={(body) => setDraft({ ...draft, message: { body } })} />
                  </div>
                ) : null}

                {activeChannel === "call" && draft.call ? (
                  <div className="outreach-call-playbook">
                    <div className="outreach-call-script">
                      {([
                        ["opener", "Open"],
                        ...(draft.call.permission ? [["permission", "Permission"]] : []),
                        ["observation", "Context"],
                        ...(draft.call.discovery_question ? [["discovery_question", "Discover"]] : []),
                      ] as Array<["opener" | "permission" | "observation" | "discovery_question", string]>).map(([part, label]) => (
                        <label key={part}>
                          <span>{label}</span>
                          <AutoGrowTextarea ariaLabel={`Call ${label.toLowerCase()}`} compact value={draft.call?.[part] || ""} onChange={(value) => setDraft({ ...draft, call: { ...draft.call!, [part]: value } })} />
                        </label>
                      ))}
                    </div>

                    {draft.call.branches?.length ? (
                      <section className="outreach-call-branches">
                        <header>
                          <strong>Prospect responds</strong>
                          <span>Choose the closest response</span>
                        </header>
                        <div className="outreach-call-branch-options">
                          {draft.call.branches.map((branch) => (
                            <button
                              className={selectedCallBranch?.key === branch.key ? "active" : ""}
                              key={branch.key}
                              type="button"
                              onClick={() => setDraft({
                                ...draft,
                                call: { ...draft.call!, selected_branch: branch.key },
                              })}
                            >
                              {branch.label}
                            </button>
                          ))}
                        </div>
                        {selectedCallBranch ? (
                          <div className="outreach-call-branch-path" key={selectedCallBranch.key}>
                            {([
                              ["Reflect", selectedCallBranch.acknowledgement],
                              ["Clarify", selectedCallBranch.question],
                              ["Value", selectedCallBranch.value_hypothesis],
                              ["Next step", selectedCallBranch.next_step],
                            ] as Array<[string, string | null | undefined]>).filter(([, value]) => value).map(([label, value]) => (
                              <div key={label}>
                                <span>{label}</span>
                                <p>{value}</p>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p className="outreach-call-branch-hint">Listen first, then choose the response that best matches what they said.</p>
                        )}
                      </section>
                    ) : (
                      <div className="outreach-call-script">
                        <label>
                          <span>Ask</span>
                          <AutoGrowTextarea ariaLabel="Call ask" compact value={draft.call.ask} onChange={(ask) => setDraft({ ...draft, call: { ...draft.call!, ask } })} />
                        </label>
                      </div>
                    )}
                  </div>
                ) : null}

                {activeChannel === "call" && !draft.call ? (
                  <div className="outreach-channel-empty">
                    <Phone size={30} />
                    <strong>No phone number on file</strong>
                    <span>Reach {contact.company_name} by email or website form.</span>
                  </div>
                ) : null}

                {activeChannel === "form" && draft.form ? (
                  <label className="outreach-editor-field">
                    <span>Website form message</span>
                    <AutoGrowTextarea ariaLabel="Website form message" value={draft.form.body} onChange={(body) => setDraft({ ...draft, form: { body } })} />
                    <small>The message is copied before the contact page opens.</small>
                  </label>
                ) : null}

                {activeChannel === "form" && !draft.form ? (
                  <div className="outreach-channel-empty">
                    <FileText size={30} />
                    <strong>No website form found</strong>
                    <span>Use another available contact channel for {contact.company_name}.</span>
                  </div>
                ) : null}

                {activeChannel === "email" && draft.email ? (
                  <div className="outreach-email-editor">
                    <label><span>Subject</span><input value={draft.email.subject} onChange={(event) => setDraft({ ...draft, email: { ...draft.email!, subject: event.target.value } })} /></label>
                    <label className="outreach-editor-field"><span>Email draft</span><AutoGrowTextarea ariaLabel="Email draft" value={draft.email.body} onChange={(body) => setDraft({ ...draft, email: { ...draft.email!, body } })} /></label>
                  </div>
                ) : null}

                {activeChannel === "email" && !draft.email ? (
                  <div className="outreach-channel-empty">
                    <Mail size={30} />
                    <strong>No email on file</strong>
                    <span>Reach {contact.company_name} by text or call.</span>
                  </div>
                ) : null}
                </div>
                {responseOpen ? (
                  <section className="outreach-response-panel">
                    <div className="outreach-response-input">
                      <label htmlFor="outreach-response">Prospect response</label>
                      <textarea id="outreach-response" placeholder="Paste or summarize what they said" value={responseText} onChange={(event) => { setResponseText(event.target.value); setResponseResult(null); }} />
                      <button disabled={responseBusy || !responseText.trim()} type="button" onClick={() => void classifyResponse()}>{responseBusy ? "Reviewing..." : "Suggest next step"}</button>
                    </div>
                    {responseResult ? (
                      <div className="outreach-response-result">
                        <header><strong>{responseResult.label}</strong><span>{Math.round(responseResult.confidence * 100)}% · {responseResult.source}</span></header>
                        {responseResult.path?.question ? <p><span>Clarify</span>{responseResult.path.question}</p> : null}
                        {responseResult.suggested_reply ? <div><span>Suggested reply</span><p>{responseResult.suggested_reply}</p><button title="Copy suggested reply" type="button" onClick={() => void copyText(responseResult.suggested_reply || "", "Follow-up", "follow_up_copied")}><Copy size={14} /></button></div> : null}
                        <nav className="outreach-outcome-actions" aria-label="Record response outcome">
                          <button type="button" onClick={() => void recordResponseOutcome("positive_reply")}>Positive</button>
                          <button type="button" onClick={() => void recordResponseOutcome("negative_reply")}>Negative</button>
                          <button type="button" onClick={() => void recordResponseOutcome("meeting_booked")}>Meeting booked</button>
                        </nav>
                      </div>
                    ) : null}
                  </section>
                ) : null}
              </section>
            </div>

            <footer className="outreach-action-footer">
              <span className="outreach-footer-note">
                {footerNote.label}{footerNote.value ? <> <strong>{footerNote.value}</strong></> : null}
              </span>
              <nav className="outreach-channel-switcher" aria-label="Outreach channels" ref={channelSwitcherRef}>
                <span
                  aria-hidden="true"
                  className="outreach-channel-indicator"
                  style={{
                    left: channelIndicator.left,
                    opacity: channelIndicator.width ? 1 : 0,
                    width: channelIndicator.width,
                  } as CSSProperties}
                />
                {displayedChannels.map((channel) => (
                  <button
                    aria-pressed={activeChannel === channel}
                    className={activeChannel === channel ? "active" : ""}
                    key={channel}
                    ref={(element) => { channelButtonRefs.current[channel] = element; }}
                    type="button"
                    onClick={() => {
                      setActiveChannel(channel);
                      setResponseOpen(false);
                      setResponseText("");
                      setResponseResult(null);
                      if (outreachPackage) {
                        void onRecordEvent(outreachPackage.id, {
                          channel,
                          event_type: "channel_viewed",
                          variant_id: outreachPackage.content.strategy?.selected_variant,
                        }).catch(() => undefined);
                      }
                    }}
                  >
                    <span className="outreach-channel-icon">{channelMeta[channel].icon}</span>
                    <span>{channelMeta[channel].label}</span>
                  </button>
                ))}
              </nav>
            </footer>
          </>
        ) : (
          <div className="outreach-canvas">
            <section className="outreach-unavailable-inline">
              {loading ? (
                <><RotateCw size={15} /><div><strong>Preparing standard outreach</strong><p>Checking the saved evidence for available channels.</p></div></>
              ) : loadError ? (
                <>
                  <AlertTriangle size={15} />
                  <div><strong>Standard outreach draft unavailable</strong><p>{loadError}</p></div>
                  <button disabled={busy} type="button" onClick={() => void generate()}><RotateCw size={13} /> {busy ? "Retrying..." : "Retry"}</button>
                </>
              ) : (
                <><AlertTriangle size={15} /><div><strong>Standard outreach draft unavailable</strong><p>You can still copy the business context and attach a completed concept.</p></div></>
              )}
            </section>
          </div>
        )}
      </aside>
    </div>
  );
}

function buildBusinessContext(
  contact: DiscoveryResult,
  evidence: OutreachPackageContent["evidence"],
): string {
  const savedSearchSignals = audienceMatchedSignals(contact);
  return JSON.stringify({
    business: {
      id: contact.business_id || contact.id,
      name: contact.company_name,
      trade: contactListCategoryLabel(contact) || null,
      location: contact.geography || null,
      description: contact.description || null,
      website_url: contact.website_url || null,
      phone: contact.contact_phone || null,
      email: contact.contact_email || null,
      google_rating: contact.google_rating ?? null,
      google_review_count: contact.google_review_count ?? null,
      source: contact.source || null,
    },
    lead_evidence: evidence.map((item) => ({
      signal_key: item.signal_key,
      label: item.label,
      statement: item.statement,
      value: item.value,
    })),
    saved_search_signals: savedSearchSignals.map((item) => ({
      signal_key: item.signalKey,
      fact_key: item.factKey,
      value: item.value,
      confidence: item.confidence,
      pitch_eligible: item.pitchEligible,
      pitch_reason: item.pitchReason,
      statement: item.statement,
    })),
    research: contact.research || null,
    qualification: contact.qualification || null,
  }, null, 2);
}

type AudienceMatchedSignal = {
  confidence: "confirmed" | "possible";
  factKey: string | null;
  signalKey: string;
  statement: string;
  value: unknown;
  pitchEligible: boolean | null;
  pitchReason: string | null;
};

function audienceMatchedSignals(contact: DiscoveryResult): AudienceMatchedSignal[] {
  const raw = contact.raw_sources?.find((item) => item && typeof item === "object");
  const profileMatch = raw?.profile_match;
  if (!profileMatch || typeof profileMatch !== "object") return [];
  const profileMatchRecord = profileMatch as Record<string, unknown>;
  const signals = profileMatchRecord.matched_signals;
  const signalDetails = profileMatchRecord.signals;
  if (!Array.isArray(signals)) return [];
  return signals.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const signal = item as Record<string, unknown>;
    const signalKey = String(signal.signal_key || "opportunity");
    const detail = signalDetails && typeof signalDetails === "object"
      ? (signalDetails as Record<string, unknown>)[signalKey]
      : null;
    const detailConfidence = detail && typeof detail === "object"
      ? (detail as Record<string, unknown>).confidence
      : null;
    const confidence = signal.confidence || detailConfidence;
    if (confidence !== "confirmed" && confidence !== "possible") return [];
    const value = signal.value;
    const statement = audienceSignalStatement(signalKey, value);
    if (!statement) return [];
    return [{
      confidence,
      factKey: typeof signal.fact_key === "string" ? signal.fact_key : null,
      signalKey,
      statement,
      value,
      pitchEligible: typeof signal.pitch_eligible === "boolean" ? signal.pitch_eligible : null,
      pitchReason: typeof signal.pitch_reason === "string" ? signal.pitch_reason : null,
    } as AudienceMatchedSignal];
  });
}

function isOutreachEligibleEvidence(evidence: AudienceMatchedSignal): boolean {
  if (evidence.pitchEligible === false) return false;
  if (
    ["primary_cta_present", "click_to_call_present"].includes(evidence.signalKey)
    && evidence.value !== false
  ) return false;
  return evidence.confidence === "confirmed" || (
    evidence.confidence === "possible"
    && evidence.signalKey === "website_status"
    && evidence.value === "not_listed"
  );
}

function visibleAudienceEvidence(contact: DiscoveryResult): AudienceMatchedSignal[] {
  const retiredWebsitePageSignals = new Set([
    "no_quote_flow",
    "quote_or_booking_form_present",
    "no_contact_form",
    "contact_form_present",
    "primary_cta_present",
    "click_to_call_present",
  ]);
  const eligible = audienceMatchedSignals(contact)
    .filter(isOutreachEligibleEvidence)
    .filter((item) => !retiredWebsitePageSignals.has(item.signalKey));
  const websiteMissing = eligible.filter((item) => (
    item.signalKey === "website_status"
    && (item.value === "missing" || item.value === "not_listed")
  ));
  if (websiteMissing.length) return websiteMissing;
  if (!contact.website_url) {
    const pageSignalKeys = new Set([
      "no_quote_flow",
      "quote_or_booking_form_present",
      "no_contact_form",
      "contact_form_present",
      "primary_cta_present",
      "click_to_call_present",
      "mobile_viewport_missing",
      "website_unavailable",
    ]);
    return eligible.filter((item) => !pageSignalKeys.has(item.signalKey));
  }
  return eligible;
}

function audienceSignalStatement(
  signalKey: string,
  value: unknown,
): string | null {
  if (signalKey === "reviews_under_15" || signalKey === "google_review_count") {
    return `${Number(value || 0)} public reviews in the latest business record.`;
  }
  if (signalKey === "primary_cta_present" && value === false) {
    return "No primary call to action was found in the latest website check.";
  }
  if (signalKey === "click_to_call_present" && value === false) {
    return "No click-to-call action was found in the latest mobile website check.";
  }
  if (signalKey === "website_unavailable") {
    return "The website was unavailable during the latest check.";
  }
  if (signalKey === "website_status" && value === "not_listed") {
    return "No website is listed in the latest source profile.";
  }
  if (signalKey === "website_status" && typeof value === "string") {
    if (value === "missing") return "No website was found after verification.";
    if (value === "unavailable") return "The known website was unreachable during the latest check.";
    if (value === "unknown") return "Website presence has not been verified.";
    return `Verified website status: ${value.replace(/_/g, " ")}.`;
  }
  return null;
}

function AudienceDetailsDialog({ profile, actions, onClose }: { profile: Territory; actions: ReactNode; onClose: () => void }) {
  const opportunityLabels = profile.service_keys.length
    ? profile.service_keys.map((key) => profileServiceLabel(key))
    : profile.signal_keys.map((key) => profileSignalLabel(key));
  const exclusionLabels = profile.exclusion_keys.map((key) => profileExclusionLabel(key));
  return (
    <Modal title="Saved search details" onClose={onClose}>
      <div className="audience-profile-details">
        <header>
          <strong>{profile.label}</strong>
          <span className={`audience-profile-status is-${profile.status}`}>{profile.status}</span>
        </header>
        <dl>
          <div><dt>Business type</dt><dd>{profile.niche_label || "Supported business type"}</dd></div>
          <div><dt>Market</dt><dd>{profile.locations?.length ? (profile.locations.length === 1 ? profile.locations[0].label : `${profile.locations.length} cities`) : `${profile.place_label || profile.city} · ${profile.radius_km} km`}</dd></div>
          <div><dt>Batch size</dt><dd>{profile.batch_size} leads</dd></div>
          <div><dt>Refill</dt><dd>{refillPolicyLabel(profile.refill_policy)}</dd></div>
        </dl>
        <section>
          <span>Website opportunity</span>
          <p>{opportunityLabels.join(", ") || "No website opportunity selected"}</p>
        </section>
        <section>
          <span>Excluded businesses</span>
          <p>{exclusionLabels.join(", ") || "None"}</p>
        </section>
      </div>
      {actions}
    </Modal>
  );
}

function RerunSearchDialog({
  onChange,
  onClose,
  onSubmit,
  prompt,
  ready,
  running,
}: {
  onChange: (value: string) => void;
  onClose: () => void;
  onSubmit: () => void;
  prompt: string;
  ready: boolean;
  running: boolean;
}) {
  return (
    <Modal title="Re-run search" onClose={onClose}>
      <form
        className="rerun-search-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <label className="field rerun-search-field">
          <span>Prompt</span>
          <textarea
            autoFocus
            aria-label="Search prompt"
            placeholder="Describe the businesses to find"
            value={prompt}
            onChange={(event) => onChange(event.target.value)}
          />
        </label>
        {running ? (
          <p className="rerun-search-status" role="status">
            Finding and scoring contacts. Keep this dialog open while the run finishes.
          </p>
        ) : null}
        <div className="dialog-actions">
          <button className="secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="runbtn" disabled={!ready || running} type="submit">
            {running ? "Running..." : "Run again"}
            <ArrowRight size={13} />
          </button>
        </div>
      </form>
    </Modal>
  );
}

function ScheduleSearchDialog({
  busy,
  onClose,
  onSave,
  resolution,
  territory,
}: {
  busy: boolean;
  onClose: () => void;
  onSave: (settings: {
    batch_size: number;
    min_fit: Territory["min_fit"];
    refill_policy: Territory["refill_policy"];
  }) => Promise<void>;
  resolution: TerritoryResolution | null;
  territory?: Territory;
}) {
  const [batchSize, setBatchSize] = useState(territory?.batch_size || 25);
  const [minFit, setMinFit] = useState<Territory["min_fit"]>(territory?.min_fit || "maybe");
  const [refillPolicy, setRefillPolicy] = useState<Territory["refill_policy"]>(territory?.refill_policy || "weekly");
  const label = territory?.label || (
    resolution ? `${resolution.niche_label} · ${resolution.market_label}` : "Saved search"
  );

  return (
    <Modal title={territory ? "Search settings" : "Save this search"} onClose={onClose}>
      <form
        className="schedule-search-form"
        onSubmit={(event) => {
          event.preventDefault();
          void onSave({ batch_size: batchSize, min_fit: minFit, refill_policy: refillPolicy });
        }}
      >
        <div className="schedule-search-summary">
          <CalendarClock size={17} />
          <span>
            <strong>{label}</strong>
            <small>Each batch excludes businesses already delivered to this saved search.</small>
          </span>
        </div>
        <div className="schedule-search-fields">
          <label className="field">
            <span>Contacts per delivery</span>
            <input
              max={100}
              min={1}
              type="number"
              value={batchSize}
              onChange={(event) => setBatchSize(Math.max(1, Math.min(100, Number(event.target.value) || 1)))}
            />
          </label>
          <label className="field">
            <span>Refill</span>
            <select value={refillPolicy} onChange={(event) => setRefillPolicy(event.target.value as Territory["refill_policy"])}>
              <option value="when_depleted">When depleted</option>
              <option value="weekly">Weekly</option>
              <option value="biweekly">Every two weeks</option>
              <option value="monthly">Monthly</option>
              <option value="manual">Manual</option>
            </select>
          </label>
          <label className="field">
            <span>Minimum fit</span>
            <select value={minFit} onChange={(event) => setMinFit(event.target.value as Territory["min_fit"])}>
              <option value="maybe">Good and possible fit</option>
              <option value="good_fit">Good fit only</option>
            </select>
          </label>
        </div>
        <div className="dialog-actions">
          <button className="secondary" disabled={busy} type="button" onClick={onClose}>Cancel</button>
          <button className="runbtn" disabled={busy} type="submit">
            {busy ? "Saving..." : territory ? "Save settings" : "Create schedule"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function BulkReviewDialog({ review, shortlisted, busy, onClose, onConfirm }: {
  review: BulkReview;
  shortlisted: boolean;
  busy: boolean;
  onClose: () => void;
  onConfirm: (action: BulkLeadAction, contacts: DiscoveryResult[]) => void;
}) {
  const { contacts, error, action, allMatching } = review;
  const selection = useBusinessSelection(contacts);
  const scope = allMatching ? "All matching businesses" : "Selected businesses";
  const title = action === "drafts" ? "Generate drafts"
    : action === "shortlist" ? "Add to Shortlisted"
    : shortlisted ? "Remove from Shortlisted" : "Remove leads";
  const actionLabel = action === "shortlist" ? "Shortlist" : "Remove";
  const destination = action === "shortlist" ? "Shortlisted" : shortlisted ? "Leads" : "Dismissed";
  return (
    <Modal title={title} className="bulk-review-modal" onClose={onClose}>
      {error ? <p role="alert">{error}</p> : !contacts ? (
        <div className="loading-indicator" aria-live="polite"><span className="sl-spin" aria-hidden="true" /> Loading selection…</div>
      ) : contacts.length === 0 ? <p>No selected businesses are available in this view.</p> : (
        <>
          <p>Checked businesses will move to {destination}.</p>
          <BusinessSelectionList contacts={contacts} label={scope} selection={selection} disabled={busy} />
        </>
      )}
      <div className="dialog-actions">
        <button className="secondary" type="button" disabled={busy} onClick={onClose}>Cancel</button>
        {action !== "drafts" && contacts?.length ? (
          <button className="runbtn" type="button" disabled={busy || !selection.selected.length} onClick={() => onConfirm(action, selection.selected)}>
            {busy ? "Updating…" : `${actionLabel} ${selection.selected.length}`}
          </button>
        ) : null}
      </div>
    </Modal>
  );
}

function canGenerateDraft(contact: DiscoveryResult) {
  return Boolean(contact.audience_result_id || contact.id.startsWith("audience_result_"));
}

function PersonalizedBulkOutreachPanel({
  contacts,
  allMatching,
  initialChannel,
  onGenerated,
  onCompleted,
  onGeneratingChange,
  onClose,
}: {
  contacts: DiscoveryResult[];
  allMatching: boolean;
  initialChannel?: OutreachDraftChannel;
  onGenerated: (resultId: string, draftResult: BatchDraftResult) => void;
  onCompleted: (contactIds: Set<string>) => void;
  onGeneratingChange: (generating: boolean) => void;
  onClose: () => void;
}) {
  const { showToast } = useToast();
  const { territoryApi } = useAppData();
  const scope = allMatching ? "All matching businesses" : "Selected businesses";
  const [templates, setTemplates] = useState<OutreachTemplate[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("builtin");
  const [templateName, setTemplateName] = useState("");
  const [messageStructure, setMessageStructure] = useState(defaultPersonalizedStructure);
  const [selectedChannels, setSelectedChannels] = useState<OutreachDraftChannel[]>(initialChannel ? [initialChannel] : []);
  const [activePreviewChannel, setActivePreviewChannel] = useState<OutreachDraftChannel>(initialChannel || "sms");
  const [generatedPackages, setGeneratedPackages] = useState<Record<string, OutreachPackage>>({});
  const [channelMenuOpen, setChannelMenuOpen] = useState(false);
  const channelMenuRef = useRef<HTMLDivElement>(null);
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [generationState, setGenerationState] = useState<Record<string, "pending" | "working" | "generated" | "failed">>({});
  const [generationErrors, setGenerationErrors] = useState<Record<string, string>>({});
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    let active = true;
    void territoryApi.listOutreachTemplates()
      .then((rows) => {
        if (active) setTemplates(rows);
      })
      .catch((error) => {
        if (active) showToast({ title: "Could not load templates", message: error instanceof Error ? error.message : String(error), tone: "red" });
      });
    return () => { active = false; };
  }, [territoryApi, showToast]);

  const selection = useBusinessSelection(contacts, canGenerateDraft);
  const targetContacts = selection.selected;

  const selectedTemplate = templates.find((template) => template.id === selectedTemplateId);
  const generatedCount = Object.values(generationState).filter((state) => state === "generated").length;
  const failedCount = Object.values(generationState).filter((state) => state === "failed").length;
  const completedCount = generatedCount + failedCount;
  const generateLabel = generating ? `${completedCount} of ${targetContacts.length}` : failedCount ? "Retry selected" : "Generate drafts";
  const previewContact = targetContacts[0];
  const previewPackage = previewContact ? generatedPackages[previewContact.id] : undefined;
  const previewBody = selectedChannels.includes(activePreviewChannel)
    ? generatedChannelText(previewPackage?.content.generated_outreach?.channels, activePreviewChannel)
    : "";
  const footerChannelOrder: OutreachDraftChannel[] = ["sms", "email", "instagram", "call"];
  const selectedFooterChannels = footerChannelOrder.filter((channel) => selectedChannels.includes(channel));
  const visibleFooterChannels = [
    ...selectedFooterChannels,
    ...footerChannelOrder.filter((channel) => !selectedChannels.includes(channel)),
  ].slice(0, Math.max(2, selectedFooterChannels.length));
  const hiddenFooterChannels = footerChannelOrder.filter(
    (channel) => !visibleFooterChannels.includes(channel),
  );
  const channelReachability = useMemo(
    () => Object.fromEntries(
      OUTREACH_DRAFT_CHANNELS.map((channel) => [
        channel,
        targetContacts.filter((contact) => contactCanReceiveOutreach(contact, channel)).length,
      ]),
    ) as Record<OutreachDraftChannel, number>,
    [targetContacts],
  );

  useEffect(() => {
    if (!selectedChannels.includes(activePreviewChannel)) {
      setActivePreviewChannel(selectedChannels[0] || "sms");
    }
  }, [activePreviewChannel, selectedChannels]);

  useEffect(() => {
    if (!channelMenuOpen) return undefined;
    const closeChannelMenu = (event: MouseEvent) => {
      if (!channelMenuRef.current?.contains(event.target as Node)) setChannelMenuOpen(false);
    };
    document.addEventListener("mousedown", closeChannelMenu);
    return () => document.removeEventListener("mousedown", closeChannelMenu);
  }, [channelMenuOpen]);

  useEffect(() => {
    if (!previewContact || generatedPackages[previewContact.id]) return;
    const resultId = previewContact.audience_result_id
      || (previewContact.id.startsWith("audience_result_") ? previewContact.id : "");
    if (!resultId) return;
    let active = true;
    void territoryApi.getOutreachPackage(resultId)
      .then((outreachPackage) => {
        if (active && outreachPackage) {
          setGeneratedPackages((current) => ({ ...current, [previewContact.id]: outreachPackage }));
        }
      })
      .catch(() => undefined);
    return () => { active = false; };
  }, [generatedPackages, previewContact, territoryApi]);

  const chooseTemplate = (id: string) => {
    setSelectedTemplateId(id);
    if (id === "builtin") {
      setTemplateName("");
      setMessageStructure(defaultPersonalizedStructure);
      return;
    }
    const selected = templates.find((template) => template.id === id);
    if (!selected) return;
    setTemplateName(selected.name);
    setMessageStructure(
      selected.example
        ? `${selected.structure}\n\nExample:\n${selected.example}`
        : selected.structure,
    );
  };

  const startNewTemplate = () => {
    setSelectedTemplateId("new");
    setTemplateName("");
    setMessageStructure(defaultPersonalizedStructure);
  };

  const saveTemplate = async () => {
    const name = templateName.trim();
    const normalizedStructure = messageStructure.trim() || defaultPersonalizedStructure;
    if (!name) {
      showToast({ title: "Name the template", tone: "amber" });
      return;
    }
    setSavingTemplate(true);
    try {
      const saved = selectedTemplate
        ? await territoryApi.updateOutreachTemplate(selectedTemplate.id, {
            name,
            structure: normalizedStructure,
            example: null,
          })
        : await territoryApi.createOutreachTemplate({
            name,
            structure: normalizedStructure,
            example: null,
          });
      setTemplates((current) => [saved, ...current.filter((item) => item.id !== saved.id)]);
      setSelectedTemplateId(saved.id);
      setTemplateName(saved.name);
      setMessageStructure(saved.structure);
      showToast({ title: "Template saved", tone: "green" });
    } catch (error) {
      showToast({ title: "Could not save template", message: error instanceof Error ? error.message : String(error), tone: "red" });
    } finally {
      setSavingTemplate(false);
    }
  };

  const deleteTemplate = async () => {
    if (!selectedTemplate || !window.confirm(`Delete “${selectedTemplate.name}”?`)) return;
    try {
      await territoryApi.deleteOutreachTemplate(selectedTemplate.id);
      setTemplates((current) => current.filter((item) => item.id !== selectedTemplate.id));
      chooseTemplate("builtin");
      showToast({ title: "Template deleted", tone: "green" });
    } catch (error) {
      showToast({ title: "Could not delete template", message: error instanceof Error ? error.message : String(error), tone: "red" });
    }
  };

  const toggleChannel = (channel: OutreachDraftChannel) => {
    setSelectedChannels((current) => {
      const next = current.includes(channel)
        ? current.filter((item) => item !== channel)
        : [...current, channel];
      if (!current.includes(channel)) setActivePreviewChannel(channel);
      return next;
    });
  };

  const generateSelected = async () => {
    const selected = targetContacts;
    if (!selected.length || !selectedChannels.length || generating) return;
    const previewChannel = selectedChannels.includes(activePreviewChannel) ? activePreviewChannel : selectedChannels[0];
    setGenerating(true);
    onGeneratingChange(true);
    setGenerationErrors({});
    setGenerationState(Object.fromEntries(selected.map((contact) => [contact.id, "pending"])));

    const readyIds = new Set<string>();
    let cursor = 0;
    const worker = async () => {
      while (cursor < selected.length) {
        const contact = selected[cursor];
        cursor += 1;
        const resultId = contact.audience_result_id || (contact.id.startsWith("audience_result_") ? contact.id : "");
        setGenerationState((current) => ({ ...current, [contact.id]: "working" }));
        try {
          if (!resultId) throw new Error("Drafts unavailable for this business.");
          const existing = await territoryApi.getOutreachPackage(resultId);
          const previous = existing?.content.outreach_input;
          const generated = await territoryApi.generateOutreachPackage(resultId, {
            channels: selectedChannels,
            review_notes: previous?.review_notes || previous?.personal_detail || null,
            personal_detail: previous?.personal_detail || null,
            concept_url: previous?.concept_url || null,
            concept_features: previous?.concept_features || [],
            persuasion_style: previous?.persuasion_style || "friendly_adviser",
            structure_template_id: selectedTemplate?.id || null,
            message_structure: messageStructure.trim() || defaultPersonalizedStructure,
            example_message: null,
          });
          setGeneratedPackages((current) => ({ ...current, [contact.id]: generated }));
          onGenerated(resultId, { package: generated, channel: previewChannel });
          readyIds.add(contact.id);
          setGenerationState((current) => ({ ...current, [contact.id]: "generated" }));
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error);
          setGenerationState((current) => ({ ...current, [contact.id]: "failed" }));
          setGenerationErrors((current) => ({ ...current, [contact.id]: message }));
        }
      }
    };

    try {
      await Promise.all(Array.from({ length: Math.min(2, selected.length) }, () => worker()));
    } finally {
      setGenerating(false);
      onGeneratingChange(false);
    }
    if (!mounted.current) return;
    const failures = selected.length - readyIds.size;
    showToast({
      title: readyIds.size ? "Outreach generated" : "Generation failed",
      message: `${readyIds.size} prepared${failures ? ` · ${failures} failed` : ""}`,
      tone: failures ? readyIds.size ? "amber" : "red" : "green",
    });
    if (!failures) {
      onCompleted(readyIds);
      return;
    }
    readyIds.forEach((id) => selection.toggle(id));
  };

  return (
    <section className="bulk-outreach-panel personalized-bulk-panel" role="dialog" aria-modal="true" aria-label="Generate drafts">
      <header className="bulk-outreach-header">
        <div>
          <strong>Generate drafts</strong>
          <p>One structure, personalized per business from its verified evidence.</p>
          <AICostEstimate api={territoryApi} workflow="outreach" count={targetContacts.length} />
        </div>
        <div className="personalized-outreach-header-actions">
          <button className="link-button" type="button" aria-label="Close bulk outreach" disabled={generating} onClick={onClose}><X size={17} /></button>
        </div>
      </header>

      <div className="personalized-outreach-body">
        <section className="personalized-outreach-section">
          <div className="personalized-section-heading"><span>{scope}</span></div>
          <BusinessSelectionList contacts={contacts} label={scope} selection={selection} disabled={generating} status={(contact) => {
            if (!selection.selectableIds.has(contact.id)) return "Drafts unavailable for this business";
            if (generationErrors[contact.id]) return generationErrors[contact.id];
            if (generationState[contact.id] === "working") return "Generating…";
            if (generationState[contact.id] === "generated") return "Drafts ready";
            return undefined;
          }} />
        </section>
        <section className="personalized-outreach-section">
          <div className="personalized-section-heading">
            <span>Template</span>
          </div>
          <div className="outreach-template-picker personalized-template-picker">
            <select value={selectedTemplateId} onChange={(event) => chooseTemplate(event.target.value)}>
              <option value="builtin">Concise personalized pitch</option>
              {templates.map((template) => <option key={template.id} value={template.id}>{template.name}</option>)}
              {selectedTemplateId === "new" ? <option value="new">New template</option> : null}
            </select>
            <button className="secondary" type="button" onClick={startNewTemplate}><Plus size={14} /> New</button>
            {selectedTemplate ? (
              <button className="secondary icon-only danger-item" type="button" aria-label="Delete template" onClick={() => void deleteTemplate()}>
                <Trash2 size={14} />
              </button>
            ) : null}
          </div>
          {selectedTemplateId === "new" ? (
            <label className="bulk-field personalized-template-name">
              <span>Template name</span>
              <input value={templateName} onChange={(event) => setTemplateName(event.target.value)} placeholder="Concise concept outreach" />
            </label>
          ) : null}
        </section>

        <section className="personalized-outreach-section">
          <div className="personalized-section-heading">
            <span>Message structure</span>
            <small>shared across channels</small>
          </div>
          <div className="outreach-structure-shell">
            <textarea
              value={messageStructure}
              onChange={(event) => setMessageStructure(event.target.value)}
              placeholder="Describe the message structure or paste an example. Verified business facts replace business-specific details."
            />
            <div className="outreach-structure-note">
              <span><Workflow size={14} /> Each channel adapts length and format automatically — SMS trims to one text, email adds a subject, calls become a talk-track.</span>
              {selectedTemplateId === "new" ? (
                <button
                  className="secondary outreach-structure-save"
                  disabled={savingTemplate || !templateName.trim()}
                  type="button"
                  onClick={() => void saveTemplate()}
                >
                  <FileText size={13} /> {savingTemplate ? "Saving…" : "Save template"}
                </button>
              ) : <strong>One structure, channel-aware</strong>}
            </div>
          </div>
        </section>

        {previewBody && previewContact ? (
          <section className="personalized-outreach-section outreach-preview-section">
            <div className="personalized-section-heading">
              <span>Generated draft</span>
              <small>first selected business</small>
            </div>
            <div className="outreach-preview-tabs" role="tablist" aria-label="Generated draft channel">
              {selectedChannels.map((channel) => {
                const Icon = outreachDraftChannelIcon(channel);
                return (
                  <button
                    className={activePreviewChannel === channel ? "is-active" : ""}
                    key={channel}
                    type="button"
                    role="tab"
                    aria-selected={activePreviewChannel === channel}
                    onClick={() => setActivePreviewChannel(channel)}
                  >
                    <Icon size={13} /> {outreachDraftChannelLabel(channel)}
                  </button>
                );
              })}
            </div>
            <div className="outreach-preview-card">
              <header>
                <span><strong>{previewContact.company_name}</strong> · {contactListCategoryLabel(previewContact)} · {previewContact.geography || previewContact.research?.geography || "Location unavailable"}</span>
                {activePreviewChannel === "sms" ? <small>SMS · {previewBody.length} chars · {Math.max(1, Math.ceil(previewBody.length / 160))} segment{previewBody.length > 160 ? "s" : ""}</small> : null}
              </header>
              <div>{previewBody}</div>
            </div>
            <p className="outreach-preview-help">This is the actual generated draft for the first selected business.</p>
          </section>
        ) : null}
      </div>

      <footer className="bulk-outreach-footer personalized-outreach-footer">
        <div className={`outreach-channel-chip-row${selectedChannels.length > 2 ? " is-crowded" : ""}`} aria-label="Message formats to generate">
          {visibleFooterChannels.map((channel) => {
            const selected = selectedChannels.includes(channel);
            const reachable = channelReachability[channel];
            const Icon = outreachDraftChannelIcon(channel);
            return (
              <button
                className={`outreach-channel-chip${selected ? " is-selected" : ""}`}
                key={channel}
                type="button"
                aria-pressed={selected}
                aria-label={`${outreachDraftChannelLabel(channel)}: ${reachable} of ${targetContacts.length} ${outreachReachabilityLabel(channel, reachable)}`}
                onClick={() => toggleChannel(channel)}
              >
                <Icon size={13} />
                <strong>{outreachDraftChannelLabel(channel)}</strong>
                <small className={reachable < targetContacts.length ? "is-limited" : ""}>
                  <b>{reachable}/{targetContacts.length}</b> <span>{outreachReachabilityLabel(channel, reachable)}</span>
                </small>
              </button>
            );
          })}
          {hiddenFooterChannels.length ? <div className="outreach-channel-menu" ref={channelMenuRef}>
            <button
              className="outreach-channel-more"
              type="button"
              aria-expanded={channelMenuOpen}
              aria-haspopup="menu"
              aria-label="Choose outreach channels"
              onClick={() => setChannelMenuOpen((open) => !open)}
            >
              +{hiddenFooterChannels.length}
            </button>
            {channelMenuOpen ? (
              <div className="outreach-channel-menu-popover" role="menu">
                {hiddenFooterChannels.map((channel) => {
                  const Icon = outreachDraftChannelIcon(channel);
                  const reachable = channelReachability[channel];
                  return (
                    <label key={channel}>
                      <input
                        type="checkbox"
                        checked={selectedChannels.includes(channel)}
                        onChange={() => toggleChannel(channel)}
                      />
                      <Icon size={14} />
                      <span>
                        <strong>{outreachDraftChannelLabel(channel)}</strong>
                        <small>{reachable}/{targetContacts.length} {outreachReachabilityLabel(channel, reachable)}</small>
                      </span>
                    </label>
                  );
                })}
              </div>
            ) : null}
          </div> : null}
        </div>
        {failedCount ? <span className="bulk-warning">{failedCount} failed</span> : null}
        <button className="runbtn bulk-send-selected" type="button" aria-label={generateLabel} disabled={generating || !targetContacts.length || !selectedChannels.length} onClick={() => void generateSelected()}>
          {generating ? <RotateCw className="spin" size={14} aria-hidden="true" /> : <Sparkles size={14} aria-hidden="true" />}
          <span>{generateLabel}</span>
        </button>
      </footer>
    </section>
  );
}

function BulkOutreachPanel({
  gmailConnected,
  product,
  readyContacts,
  skippedContacts,
  onApproveDrafts,
  onClose,
  onCreateDrafts,
  onSendDrafts,
  onUpdateMessage,
}: {
  gmailConnected: boolean;
  product: Product | undefined;
  readyContacts: DiscoveryResult[];
  skippedContacts: DiscoveryResult[];
  onApproveDrafts: (input?: { message_ids?: string[]; notes?: string | null }) => Promise<CampaignMessageBatchResult | null>;
  onClose: () => void;
  onCreateDrafts: (input: CampaignOutreachDraftInput) => Promise<CampaignMessageBatchResult | null>;
  onSendDrafts: (input?: { message_ids?: string[] }) => Promise<CampaignMessageBatchResult | null>;
  onUpdateMessage: (messageId: string, update: Partial<Message>) => Promise<void>;
}) {
  const { showToast } = useToast();
  const { territoryApi } = useAppData();
  const [selectedLeadIds, setSelectedLeadIds] = useState<string[]>([]);
  const [previewLeadId, setPreviewLeadId] = useState("");
  const [subject, setSubject] = useState(bulkOutreachDefaultSubject);
  const [body, setBody] = useState(bulkOutreachDefaultBody);
  const [emailOverrides, setEmailOverrides] = useState<Record<string, BulkEmailOverride>>({});
  const [preparedResult, setPreparedResult] = useState<CampaignMessageBatchResult | null>(null);
  const [approvalResult, setApprovalResult] = useState<CampaignMessageBatchResult | null>(null);
  const [sendResult, setSendResult] = useState<CampaignMessageBatchResult | null>(null);
  const [sending, setSending] = useState(false);
  const [senderProfile, setSenderProfile] = useState<SenderProfile | null>(null);
  const selectAllRef = useRef<HTMLInputElement | null>(null);
  const selectableContacts = useMemo(() => [...readyContacts, ...skippedContacts], [readyContacts, skippedContacts]);
  const selectableContactIds = useMemo(() => selectableContacts.map((contact) => contact.id), [selectableContacts]);
  const selectableContactKey = selectableContactIds.join("|");
  const readyContactIds = useMemo(() => readyContacts.map((contact) => contact.id), [readyContacts]);
  const readyContactKey = readyContactIds.join("|");
  // Ready contacts are checked by default; not-ready contacts stay visible
  // and selectable so the API can either prepare them or return exact skip
  // reasons after the user intentionally includes them.
  const recipientContacts = selectableContacts.filter((contact) => selectedLeadIds.includes(contact.id));
  const allSelected = selectableContacts.length > 0 && selectedLeadIds.length === selectableContacts.length;
  const someSelected = selectedLeadIds.length > 0 && !allSelected;
  // Preview can show any ready contact regardless of whether it's checked -
  // it's just "what would this look like", independent of who's included.
  // An empty previewLeadId keeps the right side on the editable template.
  const previewContact = previewLeadId ? selectableContacts.find((contact) => contact.id === previewLeadId) : undefined;
  const showingTemplate = !previewContact;
  const renderedSubject = renderBulkTemplatePreview(subject, previewContact, product);
  const renderedBody = renderBulkTemplatePreview(body, previewContact, product);
  const previewOverride = previewContact ? emailOverrides[previewContact.id] : undefined;
  const previewSubject = previewOverride?.subject ?? renderedSubject;
  const previewBody = previewOverride?.body ?? renderedBody;
  const selectedOverridesValid = selectedLeadIds.every((leadId) => {
    const override = emailOverrides[leadId];
    return !override || Boolean(override.subject.trim() && override.body.trim());
  });
  const canSendSelected = Boolean(subject.trim() && body.trim() && recipientContacts.length && selectedOverridesValid && !sending);

  useEffect(() => {
    setSelectedLeadIds((current) => {
      const validCurrent = current.filter((leadId) => selectableContactIds.includes(leadId));
      return validCurrent.length ? validCurrent : readyContactIds;
    });
  }, [readyContactKey, selectableContactKey]);

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someSelected;
    }
  }, [someSelected]);

  useEffect(() => {
    void territoryApi.getSenderProfile().then(setSenderProfile).catch(() => setSenderProfile(null));
  }, [territoryApi]);

  const toggleSelectedLead = (leadId: string) => {
    setPreparedResult(null);
    setApprovalResult(null);
    setSendResult(null);
    setSelectedLeadIds((current) =>
      current.includes(leadId) ? current.filter((id) => id !== leadId) : [...current, leadId],
    );
  };

  const toggleSelectAll = () => {
    setPreparedResult(null);
    setApprovalResult(null);
    setSendResult(null);
    setSelectedLeadIds(allSelected ? [] : selectableContactIds);
  };

  const resetBatchState = () => {
    setPreparedResult(null);
    setApprovalResult(null);
    setSendResult(null);
  };

  const updatePreviewEmail = (field: keyof BulkEmailOverride, value: string) => {
    if (!previewContact) return;
    resetBatchState();
    setEmailOverrides((current) => {
      const currentOverride = current[previewContact.id] || {
        subject: previewSubject,
        body: previewBody,
      };
      return {
        ...current,
        [previewContact.id]: {
          ...currentOverride,
          [field]: value,
        },
      };
    });
  };

  const sendSelectedEmails = async () => {
    if (!canSendSelected) return;
    if (!gmailConnected) {
      showToast({
        title: "Connect Gmail first",
        message: "Selected outreach sends from the connected Gmail account.",
        tone: "amber",
      });
      return;
    }
    setSending(true);
    setPreparedResult(null);
    setApprovalResult(null);
    setSendResult(null);
    try {
      const preparedAggregate = emptyCampaignMessageBatchResult();
      const approvalAggregate = emptyCampaignMessageBatchResult();
      const sendAggregate = emptyCampaignMessageBatchResult();
      const editedIds = selectedLeadIds.filter((leadId) => Boolean(emailOverrides[leadId]));
      const defaultTemplateIds = selectedLeadIds.filter((leadId) => !emailOverrides[leadId]);

      if (defaultTemplateIds.length) {
        await prepareApproveAndSend({
          leadIds: defaultTemplateIds,
          subject: subject.trim(),
          body: body.trim(),
          onCreateDrafts,
          onApproveDrafts,
          onSendDrafts,
          onUpdateMessage,
          preparedAggregate,
          approvalAggregate,
          sendAggregate,
        });
      }

      for (const leadId of editedIds) {
        const override = emailOverrides[leadId];
        if (!override) continue;
        await prepareApproveAndSend({
          leadIds: [leadId],
          subject: override.subject.trim(),
          body: override.body.trim(),
          onCreateDrafts,
          onApproveDrafts,
          onSendDrafts,
          onUpdateMessage,
          preparedAggregate,
          approvalAggregate,
          sendAggregate,
        });
      }

      setPreparedResult(preparedAggregate);
      setApprovalResult(approvalAggregate);
      setSendResult(sendAggregate);

      const skippedCount = preparedAggregate.skipped.length + approvalAggregate.skipped.length + sendAggregate.skipped.length;
      const failedCount = sendAggregate.failed_count;
      const sentCount = sendAggregate.sent_count;
      showToast({
        title: sentCount ? "Emails sent" : "No emails sent",
        message: `${sentCount} sent · ${skippedCount} skipped${failedCount ? ` · ${failedCount} failed` : ""}`,
        tone: sentCount ? "green" : "amber",
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Sending failed", message, tone: "red" });
    } finally {
      setSending(false);
    }
  };

  return (
    <section className="bulk-outreach-panel">
      <header className="bulk-outreach-header">
        <div>
          <strong>Send outreach</strong>
          <p>
            Select contacts, review the email, then send from your connected Gmail.
          </p>
        </div>
        <button className="link-button" type="button" aria-label="Close outreach batch" onClick={onClose}>
          <X size={17} />
        </button>
      </header>

      <div className="bulk-outreach-workspace">
        <section className="bulk-outreach-section bulk-recipients-section" aria-label="Recipients">
          <div className="bulk-section-heading">
            <span>Batch</span>
            <strong>{selectedLeadIds.length} selected</strong>
          </div>
          <div className="bulk-draft-category">
            <button
              className={`bulk-draft-row${showingTemplate ? " is-active" : ""}`}
              type="button"
              onClick={() => setPreviewLeadId("")}
            >
              <Mail size={13} />
              <span>
                <strong>Draft template</strong>
                <em>Subject and body</em>
              </span>
            </button>
          </div>
          <div className="bulk-recipient-list">
            {selectableContacts.length ? (
              <>
                <div className="bulk-recipient-list-head">
                  <label>
                    <input
                      ref={selectAllRef}
                      type="checkbox"
                      checked={allSelected}
                      aria-label="Select all contacts"
                      onChange={toggleSelectAll}
                    />
                    <strong>All contacts</strong>
                  </label>
                  <span>{selectedLeadIds.length} of {selectableContacts.length}</span>
                </div>
                {readyContacts.map((contact) => (
                  <div
                    className={`bulk-recipient-row${contact.id === previewContact?.id ? " is-active" : ""}`}
                    key={contact.id}
                  >
                    <input
                      aria-label={`Include ${contact.company_name}`}
                      type="checkbox"
                      checked={selectedLeadIds.includes(contact.id)}
                      onChange={() => toggleSelectedLead(contact.id)}
                    />
                    <button
                      className="bulk-recipient-select"
                      type="button"
                      onClick={() => setPreviewLeadId(contact.id)}
                    >
                      <strong>{contact.company_name}</strong>
                      <em>{bulkOutreachEmail(contact)}</em>
                    </button>
                  </div>
                ))}
              </>
            ) : (
              <p className="bulk-empty-note">No contacts in this run yet.</p>
            )}
            {skippedContacts.length ? (
              <>
                <div className="bulk-recipient-list-divider">
                  <span>{skippedContacts.length} need review</span>
                </div>
                {skippedContacts.map((contact) => (
                  <div
                    className={`bulk-recipient-row is-warning${contact.id === previewContact?.id ? " is-active" : ""}`}
                    key={contact.id}
                  >
                    <input
                      aria-label={`Include ${contact.company_name}`}
                      type="checkbox"
                      checked={selectedLeadIds.includes(contact.id)}
                      onChange={() => toggleSelectedLead(contact.id)}
                    />
                    <button
                      className="bulk-recipient-select"
                      type="button"
                      onClick={() => setPreviewLeadId(contact.id)}
                    >
                      <strong>{contact.company_name}</strong>
                      <em>{bulkOutreachEmail(contact) || bulkOutreachSkipReason(contact)}</em>
                    </button>
                  </div>
                ))}
              </>
            ) : null}
          </div>
        </section>

        <section className="bulk-outreach-section bulk-message-section">
          <div className="bulk-message-heading">
            <div>
              <span>{showingTemplate ? "Template" : "Preview"}</span>
              <strong>{showingTemplate ? "Draft content" : "Selected email"}</strong>
            </div>
          </div>
          {showingTemplate ? (
            <div className="bulk-compose-fields">
              <label className="bulk-field">
                <span>Subject</span>
                <input
                  value={subject}
                  onChange={(event) => {
                    resetBatchState();
                    setSubject(event.target.value);
                  }}
                />
              </label>
              <label className="bulk-field">
                <span>Body</span>
                <textarea
                  value={body}
                  onChange={(event) => {
                    resetBatchState();
                    setBody(event.target.value);
                  }}
                />
              </label>
              <ComplianceFooterPreview profile={senderProfile} />
              <div className="bulk-token-row" aria-label="Supported template tokens">
                {bulkOutreachTokens.map((token) => (
                  <code key={token}>{token}</code>
                ))}
              </div>
            </div>
          ) : (
            <div className="bulk-message-preview">
              <label className="bulk-field">
                <span>Subject</span>
                <input
                  value={previewSubject}
                  onChange={(event) => updatePreviewEmail("subject", event.target.value)}
                />
              </label>
              <label className="bulk-field">
                <span>Body</span>
                <textarea
                  value={previewBody}
                  onChange={(event) => updatePreviewEmail("body", event.target.value)}
                />
              </label>
              <ComplianceFooterPreview profile={senderProfile} />
            </div>
          )}
        </section>
      </div>

      <footer className="bulk-outreach-footer">
        <div className="bulk-send-summary">
          <strong>{recipientContacts.length} selected</strong>
          <span>
            {gmailConnected
              ? "Unavailable contacts will be skipped."
              : "Connect Gmail before sending. Unavailable contacts will be skipped."}
          </span>
        </div>
        <button
          className="runbtn bulk-send-selected"
          type="button"
          disabled={!canSendSelected}
          onClick={() => void sendSelectedEmails()}
        >
          <Send size={14} />
          {sending ? "Sending..." : "Send"}
        </button>
        {!gmailConnected ? (
          <p className="bulk-warning">Connect Gmail before sending selected emails.</p>
        ) : null}
        {preparedResult?.skipped.length || approvalResult?.skipped.length || sendResult?.skipped.length ? (
          <details className="bulk-skipped-list">
            <summary>Batch notes</summary>
            <ul>
              {[...(preparedResult?.skipped || []), ...(approvalResult?.skipped || []), ...(sendResult?.skipped || [])]
                .slice(0, 8)
                .map((skip, index) => (
                  <li key={`${skip.lead_id || skip.message_id || index}`}>
                    <strong>{skip.company_name || "Message"}</strong>
                    <span>{skip.reason}</span>
                  </li>
                ))}
            </ul>
          </details>
        ) : null}
      </footer>
    </section>
  );
}

// Kept callable while older saved-search outreach batches are migrated to the
// personalized generator; it is no longer rendered by the current UI.
void BulkOutreachPanel;

function ComplianceFooterPreview({ profile }: { profile: SenderProfile | null }) {
  if (!profile?.complete) return null;
  return (
    <div className="bulk-compliance-preview">
      <span>{profile.sender_legal_name}</span>
      <span>{profile.sender_mailing_address}</span>
      <span>{profile.sender_contact}</span>
      <span>Unsubscribe</span>
    </div>
  );
}

function emptyCampaignMessageBatchResult(): CampaignMessageBatchResult {
  return {
    messages: [],
    skipped: [],
    created_count: 0,
    reused_count: 0,
    approved_count: 0,
    sent_count: 0,
    failed_count: 0,
  };
}

function appendCampaignMessageBatchResult(
  target: CampaignMessageBatchResult,
  source: CampaignMessageBatchResult,
) {
  target.messages = mergeBatchMessages(target.messages, source.messages);
  target.skipped.push(...source.skipped);
  target.created_count += source.created_count;
  target.reused_count += source.reused_count;
  target.approved_count += source.approved_count;
  target.sent_count += source.sent_count;
  target.failed_count += source.failed_count;
}

async function prepareApproveAndSend({
  approvalAggregate,
  body,
  leadIds,
  onApproveDrafts,
  onCreateDrafts,
  onSendDrafts,
  onUpdateMessage,
  preparedAggregate,
  sendAggregate,
  subject,
}: {
  approvalAggregate: CampaignMessageBatchResult;
  body: string;
  leadIds: string[];
  onApproveDrafts: (input?: { message_ids?: string[]; notes?: string | null }) => Promise<CampaignMessageBatchResult | null>;
  onCreateDrafts: (input: CampaignOutreachDraftInput) => Promise<CampaignMessageBatchResult | null>;
  onSendDrafts: (input?: { message_ids?: string[] }) => Promise<CampaignMessageBatchResult | null>;
  onUpdateMessage: (messageId: string, update: Partial<Message>) => Promise<void>;
  preparedAggregate: CampaignMessageBatchResult;
  sendAggregate: CampaignMessageBatchResult;
  subject: string;
}) {
  const prepared = await onCreateDrafts({
    audience: "selected",
    lead_ids: leadIds,
    subject,
    body,
    approach_tag: "bulk_outreach",
  });
  if (!prepared) return;
  appendCampaignMessageBatchResult(preparedAggregate, prepared);

  let currentMessages = prepared.messages;
  const editableMessages = currentMessages.filter((message) => (
    message.status === "pending_approval" || message.status === "draft"
  ));
  if (leadIds.length === 1 && editableMessages.length) {
    await Promise.all(
      editableMessages.map((message) => onUpdateMessage(message.id, { subject, body })),
    );
  }

  const draftIds = editableMessages.map((message) => message.id);
  if (draftIds.length) {
    const approved = await onApproveDrafts({ message_ids: draftIds });
    if (approved) {
      appendCampaignMessageBatchResult(approvalAggregate, approved);
      currentMessages = mergeBatchMessages(currentMessages, approved.messages);
    }
  }

  const approvedIds = currentMessages
    .filter((message) => message.status === "approved")
    .map((message) => message.id);
  if (approvedIds.length) {
    const sent = await onSendDrafts({ message_ids: approvedIds });
    if (sent) {
      appendCampaignMessageBatchResult(sendAggregate, sent);
    }
  }
}

/** Why a lead was dismissed, in one tap. The reasons tell later searches what to skip. */
const EVIDENCE_LABELS: Record<NonNullable<DiscoveryResult["evidence"]>["label"], string> = {
  need: "Need", trigger: "Recent event", fit_fact: "Fit", category: "Type only",
};
const EVIDENCE_HINTS: Record<NonNullable<DiscoveryResult["evidence"]>["label"], string> = {
  need: "A problem you can see on their website or listing",
  trigger: "A recent, dated event",
  fit_fact: "Something specific about the business beyond its type",
  category: "Business type and place only",
};

const DISMISS_REASONS = [
  "Wrong kind of business",
  "Too big or a chain",
  "Outside my area",
  "Already a customer or contact",
  "Closed or unreachable",
  "Other reason",
];

function LeadName({ contact }: { contact: DiscoveryResult }) {
  const name = leadDisplayName(contact);
  const url = getGooglePlaceUrl(contact);
  if (!url) return <>{name}</>;

  return (
    <a
      className="lead-name-link"
      href={url}
      target="_blank"
      rel="noreferrer noopener"
      aria-label={`${name} on Google Maps`}
      onClick={(event) => event.stopPropagation()}
    >
      {name}
    </a>
  );
}

/** A lead on a Find leads run's page: what it is, why it matched, its stage, and quick triage. */
function RunLeadCard({
  contact, dismissedView, onDismiss, onOpen, onRestore, onToggleSelection, onToggleShortlist, selected, selectionChecked,
}: {
  contact: DiscoveryResult;
  dismissedView: boolean;
  onDismiss: (reason: string) => void;
  onOpen: () => void;
  onRestore: () => void;
  onToggleSelection: () => void;
  onToggleShortlist: () => void;
  selected: boolean;
  selectionChecked: boolean;
}) {
  // The menu floats over the page (fixed), so the run page's panel can't cut it off;
  // it opens upward when there isn't room below the button.
  const [reasonsAt, setReasonsAt] = useState<CSSProperties | null>(null);
  const reasonsOpen = reasonsAt !== null;
  const reasonsMenu = useRef<HTMLDivElement>(null);
  const reasonsButton = useRef<HTMLButtonElement>(null);
  const openReasons = (button: HTMLElement) => {
    const box = button.getBoundingClientRect();
    const right = window.innerWidth - box.right;
    setReasonsAt(window.innerHeight - box.bottom < 280
      ? { bottom: window.innerHeight - box.top + 4, right }
      : { top: box.bottom + 4, right });
  };
  useEffect(() => {
    if (!reasonsOpen) return;
    const close = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!reasonsMenu.current?.contains(target) && !reasonsButton.current?.contains(target)) setReasonsAt(null);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setReasonsAt(null); };
    const dismissMenu = () => setReasonsAt(null);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    window.addEventListener("scroll", dismissMenu, true);
    window.addEventListener("resize", dismissMenu);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
      window.removeEventListener("scroll", dismissMenu, true);
      window.removeEventListener("resize", dismissMenu);
    };
  }, [reasonsOpen]);
  const category = contactListCategoryLabel(contact);
  // Generic labels say nothing about the business, so leave them out.
  const type = /^(?:local (?:service provider|business)|service contractor|business)$/i.test(category) ? "" : category;
  const place = shortLocation(contact.geography || contact.research?.geography || "");
  const website = (contact.website_url || contact.research?.website_url || "")
    .replace(/^https?:\/\//i, "").replace(/^www\./i, "").replace(/\/.*$/, "");
  const email = Boolean(bulkOutreachEmail(contact));
  const phone = Boolean(getPhone(contact));
  const found = (contact.buyer_match ?? []).filter(({ status }) => status === "verified").map(({ label }) => label);
  const evidence = contact.evidence ?? null;
  const unconfirmed = (contact.buyer_match ?? []).filter(({ status }) => status === "unknown").map(({ label }) => label);
  const facts = found.length || unconfirmed.length ? found.slice(0, 2)
    : evidence?.label === "category" ? [] : [contactListPrimarySignal(contact)];
  const stage = dismissedView ? "Dismissed" : contact.last_contacted_at ? "Contacted" : contact.shortlisted_at ? "Shortlisted" : "";
  const needsVerification = searchMatchStatus(contact) === "unknown";
  const mapsListing = usesGoogleListing(contact);
  return (
    <li>
      <article
        className={["contact-card run-lead-card", selected ? "is-selected" : "", selectionChecked ? "is-bulk-selected" : ""]
          .filter(Boolean).join(" ")}
        role="button"
        tabIndex={0}
        onClick={onOpen}
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget) return;
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onOpen(); }
        }}
      >
        <label className="contact-select-control" onClick={(event) => event.stopPropagation()}>
          <input aria-label={`Select ${leadDisplayName(contact)}`} type="checkbox" checked={selectionChecked} onChange={onToggleSelection} />
        </label>
        <div className="run-lead-main">
          <span className="run-lead-title">
            <strong><LeadName contact={contact} /></strong>
            {stage ? <em className={`run-lead-stage is-${stage.toLowerCase()}`}>{stage}</em> : null}
          </span>
          {!mapsListing ? <span className="run-lead-meta">
            {type ? <span>{type}</span> : null}
            {place ? <span>{place}</span> : null}
            {website ? <span>{website}</span> : null}
            {email || phone ? <span className="run-lead-reach" aria-label={[email ? "Email" : "", phone ? "Phone" : ""].filter(Boolean).join(" and ")}>
              {email ? <Mail size={12} aria-hidden="true" /> : null}{phone ? <Phone size={12} aria-hidden="true" /> : null}
            </span> : <span className="run-lead-noreach">No contact found</span>}
          </span> : null}
          <span className="run-lead-facts">
            {dismissedView && contact.review_note
              ? <span className="run-lead-dismiss-note" title={contact.review_note}>{contact.review_note}</span>
              : mapsListing ? null : <>
                {evidence?.why && !found.includes(evidence.why) ? <span title={evidence.why}>
                  <Check size={11} aria-hidden="true" />{evidence.why}
                </span> : null}
                {facts.map((fact) => <span key={fact} title={fact}>{found.length ? <Check size={11} aria-hidden="true" /> : null}{fact}</span>)}
                {!found.length && unconfirmed.length ? <span className="run-lead-unconfirmed"
                  title="The website didn't show whether this holds. Check before reaching out.">
                  Not confirmed: {unconfirmed.slice(0, 2).join(", ")}
                </span> : null}
                {evidence?.source_url ? <a className="run-lead-source" href={evidence.source_url} target="_blank"
                  rel="noreferrer noopener" title="Open the source" onClick={(event) => event.stopPropagation()}>
                  Source <ExternalLink size={10} aria-hidden="true" />
                </a> : null}
              </>}
          </span>
        </div>
        <div className="run-lead-actions">
          {dismissedView ? (
            <button type="button" className="run-lead-action" title="Restore to this search’s leads"
              onClick={(event) => { event.stopPropagation(); onRestore(); }}><RotateCcw size={14} /></button>
          ) : <>
            <button type="button" aria-label={contact.shortlisted_at ? "Remove from shortlist" : "Add to shortlist"}
              className={contact.shortlisted_at ? "run-lead-action is-starred" : "run-lead-action"}
              disabled={needsVerification}
              title={needsVerification ? "Resolve search criteria before shortlisting" : contact.shortlisted_at ? "Remove from shortlist" : "Shortlist"}
              onClick={(event) => { event.stopPropagation(); onToggleShortlist(); }}>
              <Star size={14} fill={contact.shortlisted_at ? "currentColor" : "none"} />
            </button>
            {contact.last_contacted_at ? null : (
              <div className="run-lead-dismiss" onClick={(event) => event.stopPropagation()}>
                <button ref={reasonsButton} type="button" aria-label="Dismiss" aria-expanded={reasonsOpen} aria-haspopup="menu" title="Dismiss"
                  className={reasonsOpen ? "run-lead-action is-dismiss is-open" : "run-lead-action is-dismiss"}
                  onClick={(event) => (reasonsOpen ? setReasonsAt(null) : openReasons(event.currentTarget))}>
                  <X size={14} />
                </button>
                {reasonsOpen ? createPortal(
                  // Rendered on <body>: the run page's panels clip and transform their content.
                  <div className="run-lead-reasons" ref={reasonsMenu} role="menu" aria-label="Why dismiss this lead?"
                    style={reasonsAt ?? undefined} onClick={(event) => event.stopPropagation()}>
                    <span className="run-lead-reasons-title">Why dismiss it?</span>
                    {DISMISS_REASONS.map((reason) => (
                      <button key={reason} type="button" role="menuitem"
                        onClick={() => { setReasonsAt(null); onDismiss(reason); }}>{reason}</button>
                    ))}
                  </div>,
                  document.body,
                ) : null}
              </div>
            )}
          </>}
        </div>
      </article>
    </li>
  );
}

const PUBLIC_LIST_STATUS: Record<string, string> = {
  read: "Read", reused: "Read earlier this week", dead: "Couldn't open", empty: "No rows found", failed: "Read failed",
};

/** What each public list switched on for this run gave: rows read, firm matches, and name-only matches to check. */
function RunPublicLists({ runId, api }: { runId: string; api: ApiClient }) {
  const [lists, setLists] = useState<PublicListSummary[]>([]);
  useEffect(() => {
    let active = true;
    setLists([]);
    api.getDiscoveryRunPublicLists(runId).then((value) => { if (active) setLists(value); }).catch(() => {});
    return () => { active = false; };
  }, [api, runId]);
  if (!lists.length) return null;
  return (
    <section className="run-public-lists" aria-label="Public lists">
      <strong>Public lists</strong>
      <ul>
        {lists.map((list) => (
          <li key={list.url || list.name}>
            <span className="run-public-list-name">
              {list.url ? <a href={list.url} target="_blank" rel="noreferrer noopener">{list.name}</a> : list.name}
            </span>
            <span className={`run-public-list-status is-${list.status}`}>{PUBLIC_LIST_STATUS[list.status] || list.status}</span>
            {list.rows ? <span>{list.rows} rows · {list.matched} matched</span> : null}
            {list.to_check.length ? (
              <details>
                <summary>{list.to_check.length} to check</summary>
                <p>Same name as a business we found, but no website, phone or address to confirm it. Not counted as evidence.</p>
                <ul>
                  {list.to_check.map((check) => (
                    <li key={check.business_id}>
                      {check.business_name || "Business"}{check.listed_name && check.listed_name !== check.business_name
                        ? <> — listed as “{check.listed_name}”</> : null}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

function ContactCard({
  audienceLabel,
  contact,
  contactedView,
  inboxView,
  onOpen,
  onToggleSelection,
  onToggleShortlist,
  selectionChecked = false,
  selectionEnabled = false,
  selected = false,
  websiteSummary,
}: {
  audienceLabel?: string;
  contact: DiscoveryResult;
  contactedView?: boolean;
  inboxView: boolean;
  onOpen: () => void;
  onToggleSelection: () => void;
  onToggleShortlist: () => void;
  selectionChecked?: boolean;
  selectionEnabled?: boolean;
  selected?: boolean;
  websiteSummary?: LeadWebsiteSummary;
}) {
  const opportunity = inboxView ? summarizeOpportunity(websiteSummary) : null;
  const category = contactListCategoryLabel(contact);
  const displayCategory = /^(?:local service provider|service contractor)$/i.test(category)
    ? ""
    : category;
  const geography = contact.geography || contact.research?.geography || "";
  const needsVerification = searchMatchStatus(contact) === "unknown";
  const evidenceLine = !inboxView
    ? needsVerification ? "Not yet verified against the saved-search criteria" : contactListPrimarySignal(contact)
    : null;
  const mapsListing = usesGoogleListing(contact);
  const cardClass = [
    "contact-card",
    inboxView ? "is-compact is-inbox-row" : "",
    isReachableContact(contact) ? "" : "no-contact",
    selectionEnabled && selectionChecked ? "is-bulk-selected" : "",
    selected ? "is-selected" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <li>
      <article
        className={cardClass}
        role="button"
        tabIndex={0}
        onClick={onOpen}
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onOpen();
          }
        }}
      >
        {selectionEnabled ? (
          <label className="contact-select-control" onClick={(event) => event.stopPropagation()}>
            <input
              aria-label={`Select ${leadDisplayName(contact)}`}
              type="checkbox"
              checked={selectionChecked}
              onChange={onToggleSelection}
            />
          </label>
        ) : null}
        <div className="contact-main">
          <span className="contact-identity">
            <span className="contact-title-line">
              <strong><LeadName contact={contact} /></strong>
            </span>
            {contactedView ? <ContactedRowStatus contact={contact} /> : null}
            {!mapsListing && evidenceLine ? (
              <span className={needsVerification ? "contact-evidence-line is-unverified" : "contact-evidence-line"}>
                {evidenceLine}
              </span>
            ) : null}
            {!mapsListing && !inboxView && (displayCategory || geography) ? (
              <small className="contact-meta-line">
                {displayCategory ? <span>{displayCategory}</span> : null}
                {geography ? (
                  <>
                    <MapPin size={12} />
                    <span>{geography}</span>
                  </>
                ) : null}
              </small>
            ) : null}
            {audienceLabel ? (
              <span className={audienceLabel === "Unassigned" ? "contact-audience-line is-unassigned" : "contact-audience-line"}>
                <Users size={11} />
                <span>{audienceLabel}</span>
              </span>
            ) : null}
            {inboxView && !mapsListing ? <LeadRowMeta contact={contact} opportunity={opportunity} /> : null}
          </span>
        </div>
        <div className="contact-actions" aria-label="Contact availability">
          {contactedView && (contact.last_touch_at || contact.last_contacted_at) ? (
            <time dateTime={contact.last_touch_at || contact.last_contacted_at || undefined}
              title={`Last touch ${contactDate((contact.last_touch_at || contact.last_contacted_at)!)}`}>
              {formatLeadAge((contact.last_touch_at || contact.last_contacted_at)!)}
            </time>
          ) : inboxView && !mapsListing ? (
            opportunity ? <OpportunityMeter opportunity={opportunity} /> : null
          ) : <time dateTime={contact.updated_at || contact.created_at}>{formatLeadAge(contact.updated_at || contact.created_at)}</time>}
          {contactedView ? null : <button
            aria-label={contact.shortlisted_at ? "Remove from shortlist" : "Add to shortlist"}
            className={contact.shortlisted_at ? "lead-star active" : "lead-star"}
            disabled={needsVerification}
            title={needsVerification ? "Resolve search criteria before shortlisting" : undefined}
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              onToggleShortlist();
            }}
          >
            <Star size={14} fill={contact.shortlisted_at ? "currentColor" : "none"} />
          </button>}
        </div>
      </article>
    </li>
  );
}

// Findings from the AI website check carry a quote from the page; stored facts carry a plain value.
const WEBSITE_CHECK_SOURCE = "website";

/** What the website check found for each filter of the search, in the lead's overview. */
function BuyerMatchSignals({ contact }: { contact: DiscoveryResult }) {
  const findings = contact.buyer_match ?? [];
  const groups = [
    { status: "verified", title: "Confirmed", items: findings.filter(({ status }) => status === "verified") },
    { status: "contradicted", title: "Contradicted", items: findings.filter(({ status }) => status === "contradicted") },
    { status: "unknown", title: "Not confirmed yet", items: findings.filter(({ status }) => status === "unknown") },
  ].filter(({ items }) => items.length);
  return (
    <div className="drawer-buyer-signals">
      {groups.map((group) => (
        <div key={group.status} className={`drawer-buyer-group is-${group.status}`}>
          <h4>{group.title}</h4>
          <ul>
            {group.items.map((finding, index) => (
              <li key={`${finding.label}-${index}`}>
                <span>
                  {finding.label}
                  {finding.source_label && group.status !== "unknown"
                    ? <small className="drawer-buyer-source">{finding.source_label}</small> : null}
                </span>
                {finding.source === WEBSITE_CHECK_SOURCE && typeof finding.value === "string" && finding.value
                  ? <q title="Quoted from the website">{finding.value}</q> : null}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

// The server names the discovering source from its registry; without one, the search matched a business
// already in ScoutLead's index. The stored source code names the last check run, so it is never shown.
function leadSourceLabel(contact: DiscoveryResult) {
  return contact.found_in || "ScoutLead business index";
}

function formatPhone(phone: string) {
  const digits = phone.replace(/\D/g, "");
  const local = digits.length === 11 && digits.startsWith("1") ? digits.slice(1) : digits;
  return local.length === 10 ? `(${local.slice(0, 3)}) ${local.slice(3, 6)}-${local.slice(6)}` : phone;
}

function BuyerMatch({ contact }: { contact: DiscoveryResult }) {
  const findings = contact.buyer_match ?? [];
  if (!findings.length) return <p>Found by the selected discovery source.</p>;
  return (
    <dl className="drawer-source-data drawer-business-attributes" aria-label="Buyer match evidence">
      {findings.map((finding, index) => {
        const value = typeof finding.value === "boolean" ? (finding.value ? "Yes" : "No") : finding.value;
        const source = finding.source?.replace(/_/g, " ");
        const link = finding.source_url && /^https?:\/\//i.test(finding.source_url) ? finding.source_url : null;
        const status = { verified: "Supported", contradicted: "Contradicted", unknown: "Unverified" }[finding.status];
        return <div key={`${finding.label}-${index}`}>
          <dt>{finding.label}</dt>
          <dd>{status}{value === null ? null : ` · ${value}`}
            {finding.status === "unknown" ? <small className="offer-match-source">{finding.evidence_needed}</small> : null}
            {link ? <a className="offer-match-source" href={link} target="_blank" rel="noreferrer">{source || "Source"}</a>
              : source ? <small className="offer-match-source">{source}</small> : null}
          </dd>
        </div>;
      })}
    </dl>
  );
}

function ContactDrawer({
  api,
  audiences,
  contact,
  dismissedView = false,
  showEvaluation = false,
  websiteEvaluation,
  emailSendingAvailable,
  message,
  onClose,
  persistent = false,
  onApproveMessage,
  onCreateDraft,
  onQualifyLead,
  onMarkMessageReplied,
  onGenerateApproach,
  onRecordOutcome,
  onSendMessage,
  onUpdateContactPolicy,
  onUpdateLead,
  onUpdateMessage,
}: {
  api: ApiClient;
  audiences: Territory[];
  contact: DiscoveryResult;
  dismissedView?: boolean;
  showEvaluation?: boolean;
  websiteEvaluation?: LeadWebsiteSummary;
  emailSendingAvailable: boolean;
  message: Message | undefined;
  onClose: () => void;
  persistent?: boolean;
  onApproveMessage: (messageId: string) => Promise<void>;
  onCreateDraft: (leadId: string) => Promise<Message | null>;
  onQualifyLead?: (leadId: string) => Promise<void>;
  onMarkMessageReplied: (messageId: string, body?: string) => Promise<void>;
  onGenerateApproach?: (leadId: string) => Promise<void>;
  onRecordOutcome?: (leadId: string, outcome: LeadOutcomeValue) => Promise<void>;
  onSendMessage: (messageId: string) => Promise<void>;
  onUpdateContactPolicy: (leadId: string, update: LeadContactPolicyInput) => Promise<void>;
  onUpdateLead: (leadId: string, update: LeadUpdateInput) => Promise<void>;
  onUpdateMessage: (messageId: string, update: Partial<Message>) => Promise<void>;
}) {
  const { showToast } = useToast();
  const currentReviewStatus = reviewStatus(contact);
  const agentAssessment = getAgentAssessment(contact);
  const policyStatus = contactPolicyStatus(contact);
  const blocked = isContactBlocked(contact);
  const canShortlist = canShortlistContact(contact) && !blocked;
  const shortlisted = Boolean(contact.shortlisted_at);
  const [reviewNote, setReviewNote] = useState("");
  const [qualifying, setQualifying] = useState(false);
  const [savingReview, setSavingReview] = useState(false);
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [savingDraft, setSavingDraft] = useState(false);
  const mapsListing = usesGoogleListing(contact);
  const showEvaluationTab = showEvaluation && !mapsListing;
  const defaultTab = showEvaluationTab ? "evaluation" : "overview";
  const [selectedTab, setActiveTab] = useState<DrawerTab | null>(null);
  const activeTab = selectedTab === (showEvaluationTab ? "evidence" : "evaluation")
    ? defaultTab
    : selectedTab ?? defaultTab;
  const [outreachOpen, setOutreachOpen] = useState(false);
  const [selectedOutcome, setSelectedOutcome] = useState<LeadOutcomeValue | "">("");
  const [savingOutcome, setSavingOutcome] = useState(false);
  const [generatingApproach, setGeneratingApproach] = useState(false);
  const signals = contactSignals(contact);
  const website = contact.website_url || contact.research?.website_url || "";
  const contactUrl = getContactUrl(contact);
  const email = contact.contact_email || contact.research?.contact_email || "";
  const verified = isVerifiedContact(contact);
  const canDraft = Boolean(!blocked && shortlisted && canShortlist && verified && email);
  const sendBlockReason =
    blocked
      ? "This contact is blocked from outreach."
      : !email
        ? "Add or find an email before sending."
        : !canDraft
          ? "Keep this contact shortlisted before sending."
          : !emailSendingAvailable
            ? "Copy this draft to send it from your inbox."
            : "";
  const canSend = Boolean(message && message.status === "approved" && !sendBlockReason);
  const approvedBy =
    message?.approval && typeof message.approval === "object" && "approved_by" in message.approval
      ? String((message.approval as Record<string, unknown>).approved_by)
      : undefined;
  const phone = getPhone(contact);
  const contactName = getContactName(contact);
  const address = getAddress(contact);
  const evidenceNotes = [
    ...(contact.research?.pain_indicators || []),
    ...(contact.research?.disqualifiers || []),
    ...(contact.qualification?.criteria || []).flatMap((criterion) => criterion.evidence || []),
  ].filter(Boolean);
  const drawerCategory = contactListCategoryLabel(contact);
  const drawerGeography = contact.geography || contact.research?.geography || "";
  const drawerSummary = contactDrawerSummary(contact);
  const verification = verificationStatus(contact);
  const verificationDetails = verificationDetailChips(contact.verification_details);
  const activityItems = contactActivityItems(contact, message);
  const opportunity = contactOpportunityAssessment(contact);
  const opportunityReasons = opportunity.signals;
  const contacted = Boolean(contact.last_contacted_at);
  const evidenceCount = new Set([
    ...signals,
    ...evidenceNotes,
    ...verificationDetails,
    contact.verification_reason || "",
    agentAssessment?.rationale || "",
  ].filter(Boolean)).size;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    setReviewNote(contact.review_note || "");
  }, [contact.id, contact.review_note]);

  useEffect(() => {
    setDraftSubject(message?.subject || "");
    setDraftBody(message?.body || "");
  }, [message?.id, message?.subject, message?.body]);

  useEffect(() => {
    setActiveTab(null);
    setOutreachOpen(false);
    setSelectedOutcome("");
  }, [contact.id]);

  const recordOutcome = async () => {
    if (!onRecordOutcome || !selectedOutcome || savingOutcome) return;
    setSavingOutcome(true);
    try {
      await onRecordOutcome(contact.id, selectedOutcome);
      showToast({ title: "Outcome recorded", tone: "green" });
      setSelectedOutcome("");
    } catch (err) {
      showToast({ title: "Outcome update failed", message: err instanceof Error ? err.message : String(err), tone: "red" });
    } finally {
      setSavingOutcome(false);
    }
  };

  const markContacted = async () => {
    if (!onRecordOutcome || savingOutcome) return;
    setSavingOutcome(true);
    try {
      await onRecordOutcome(contact.id, "contacted");
      showToast({ title: "Marked contacted", tone: "green" });
    } catch (err) {
      showToast({ title: "Outcome update failed", message: err instanceof Error ? err.message : String(err), tone: "red" });
    } finally {
      setSavingOutcome(false);
    }
  };

  const generateApproach = async () => {
    if (!onGenerateApproach || generatingApproach) return;
    setGeneratingApproach(true);
    try {
      await onGenerateApproach(contact.id);
      showToast({ title: "Approach generated", tone: "green" });
    } catch (err) {
      showToast({ title: "Approach generation failed", message: err instanceof Error ? err.message : String(err), tone: "red" });
    } finally {
      setGeneratingApproach(false);
    }
  };

  const saveLeadUpdate = async (update: LeadUpdateInput, successTitle: string) => {
    if (savingReview) return;
    setSavingReview(true);
    try {
      await onUpdateLead(contact.id, update);
      showToast({ title: successTitle, tone: "green" });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Update failed", message, tone: "red" });
    } finally {
      setSavingReview(false);
    }
  };

  const runAgentCheck = async () => {
    if (qualifying || !onQualifyLead) return;
    setQualifying(true);
    try {
      await onQualifyLead(contact.id);
      showToast({ title: "Agent assessment updated", tone: "green" });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Agent check failed", message, tone: "red" });
    } finally {
      setQualifying(false);
    }
  };

  const chooseReviewStatus = (nextStatus: LeadReviewStatus) => {
    if (blocked) {
      showToast({ title: "Contact blocked", message: contactPolicyDescription(contact), tone: "amber" });
      return;
    }
    void saveLeadUpdate(
      {
        review_status: nextStatus,
        shortlisted: nextStatus === "not_fit" ? false : undefined,
      },
      "Review saved",
    );
  };

  const restoreLead = async () => {
    if (savingReview) return;
    setSavingReview(true);
    try {
      if (blocked) {
        await onUpdateContactPolicy(contact.id, {
          status: "allowed",
          reason: "Restored by user",
        });
      }
      if (currentReviewStatus === "not_fit") {
        await onUpdateLead(contact.id, {
          review_status: "unreviewed",
          shortlisted: false,
        });
      }
      showToast({ title: "Restored to Leads", tone: "green" });
    } catch (err) {
      showToast({
        title: "Restore failed",
        message: err instanceof Error ? err.message : String(err),
        tone: "red",
      });
    } finally {
      setSavingReview(false);
    }
  };

  const toggleShortlist = () => {
    if (!canShortlist) return;
    void saveLeadUpdate(
      { shortlisted: !shortlisted },
      shortlisted ? "Removed from shortlist" : "Shortlisted",
    );
  };

  const updateContactPolicy = async (update: LeadContactPolicyInput, successTitle: string) => {
    if (savingReview) return;
    const isBlocking = update.status !== "allowed";
    if (isBlocking) {
      const confirmed = window.confirm(`${successTitle}? This contact will be removed from shortlist and blocked from outreach.`);
      if (!confirmed) return;
    }
    setSavingReview(true);
    try {
      await onUpdateContactPolicy(contact.id, update);
      showToast({ title: successTitle, tone: "green" });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showToast({ title: "Contact policy failed", message, tone: "red" });
    } finally {
      setSavingReview(false);
    }
  };

  const saveReviewNote = () => {
    void saveLeadUpdate({ review_note: reviewNote }, "Review note saved");
  };

  const generateDraft = async () => {
    if (savingDraft) return;
    setSavingDraft(true);
    try {
      const created = await onCreateDraft(contact.id);
      if (created) {
        setDraftSubject(created.subject || "");
        setDraftBody(created.body || "");
      }
      showToast({ title: "Draft ready", tone: "green" });
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : String(err);
      showToast({ title: "Draft failed", message: errorMessage, tone: "red" });
    } finally {
      setSavingDraft(false);
    }
  };

  const saveDraft = async () => {
    if (!message || savingDraft || !draftBody.trim()) return;
    setSavingDraft(true);
    try {
      await onUpdateMessage(message.id, {
        subject: draftSubject.trim() || undefined,
        body: draftBody.trim(),
      });
      showToast({ title: "Draft saved", tone: "green" });
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : String(err);
      showToast({ title: "Draft save failed", message: errorMessage, tone: "red" });
    } finally {
      setSavingDraft(false);
    }
  };

  const approveDraft = async () => {
    if (!message || savingDraft) return;
    setSavingDraft(true);
    try {
      await onApproveMessage(message.id);
      showToast({ title: "Draft approved", tone: "green" });
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : String(err);
      showToast({ title: "Approval failed", message: errorMessage, tone: "red" });
    } finally {
      setSavingDraft(false);
    }
  };

  const sendDraft = async () => {
    if (!message || savingDraft) return;
    const confirmed = window.confirm("Send this approved email now?");
    if (!confirmed) return;
    setSavingDraft(true);
    try {
      await onSendMessage(message.id);
      showToast({ title: "Email sent", tone: "green" });
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : String(err);
      showToast({ title: "Send failed", message: errorMessage, tone: "red" });
    } finally {
      setSavingDraft(false);
    }
  };

  const markReplied = async () => {
    if (!message || savingDraft) return;
    const body = window.prompt("Optional reply note", "Marked as replied manually.");
    if (body === null) return;
    setSavingDraft(true);
    try {
      await onMarkMessageReplied(message.id, body.trim() || undefined);
      showToast({ title: "Marked replied", tone: "green" });
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : String(err);
      showToast({ title: "Reply update failed", message: errorMessage, tone: "red" });
    } finally {
      setSavingDraft(false);
    }
  };

  const copyDraft = () => {
    const text = [draftSubject ? `Subject: ${draftSubject}` : "", draftBody].filter(Boolean).join("\n\n");
    void copy(text, "Draft");
  };

  const copy = async (value: string, label: string) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      showToast({ title: `${label} copied`, tone: "green" });
    } catch {
      showToast({ title: "Copy failed", message: `Could not copy ${label.toLowerCase()}.`, tone: "red" });
    }
  };

  return (
    <div className={persistent ? "contact-drawer-overlay open is-persistent" : "contact-drawer-overlay open"}>
      {persistent ? null : (
        <button className="contact-drawer-backdrop" type="button" aria-label="Close details" onClick={onClose} />
      )}
      <aside className="contact-drawer-panel" aria-label="Contact details">
        <header className="contact-drawer-header">
          <div className="drawer-title-row">
            <div className="drawer-title-copy">
              <h2><LeadName contact={contact} /></h2>
              {shortlisted ? (
                <span className="drawer-ready-status">
                  <span />
                  Shortlisted
                </span>
              ) : null}
              {mapsListing ? null : showEvaluation ? (
                <LeadIdentityDetails contact={contact} />
              ) : (
                <p className="drawer-subtitle">
                  <span>{drawerCategory}</span>
                  {drawerGeography ? (
                    <>
                      <MapPin size={12} />
                      <span>{drawerGeography}</span>
                    </>
                  ) : null}
                </p>
              )}
            </div>
          </div>
          <div className="drawer-header-actions">
            {!mapsListing && website ? (
              <a aria-label="Open website" href={website} target="_blank" rel="noreferrer" title="Open website">
                <ExternalLink size={17} />
              </a>
            ) : null}
            <button
              aria-label="Close details"
              className="drawer-close"
              title="Close details"
              type="button"
              onClick={onClose}
            >
              <X size={18} />
            </button>
          </div>
        </header>

            <nav className={`drawer-tabs${showEvaluation ? " lead-detail-tabs" : ""}`} aria-label="Contact detail sections">
              {showEvaluationTab ? (
                <button
                  aria-pressed={activeTab === "evaluation"}
                  className={activeTab === "evaluation" ? "active" : ""}
                  type="button"
                  onClick={() => setActiveTab("evaluation")}
                >
                  {contact.buyer_match || contact.lead_match ? "Match" : "Evaluation"}
                </button>
              ) : null}
              <button
                aria-pressed={activeTab === "overview"}
                className={activeTab === "overview" ? "active" : ""}
                type="button"
                onClick={() => setActiveTab("overview")}
              >
                {showEvaluation ? "Details" : "Overview"}
              </button>
              {!showEvaluationTab ? (
                <button
                  aria-pressed={activeTab === "evidence"}
                  className={activeTab === "evidence" ? "active" : ""}
                  type="button"
                  onClick={() => setActiveTab("evidence")}
                >
                  {mapsListing ? "Review" : <>Evidence <span>{evidenceCount}</span></>}
                </button>
              ) : null}
            </nav>

            {activeTab === "overview" || activeTab === "evidence" ? (
              <>
                {!mapsListing ? <section className="drawer-location-banner">
                  <MapPin size={20} />
                  <div>
                    <strong>{contact.company_name}</strong>
                    <span>{address || drawerGeography || "Location unavailable"}</span>
                  </div>
                  {address ? (
                    <a
                      aria-label="Open location"
                      href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(address)}`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ExternalLink size={15} />
                    </a>
                  ) : null}
                </section> : null}

                {!contact.territory_id && !contact.id.startsWith("audience_result_") ? (
                  <label className="drawer-audience-assignment">
                    <span>Saved search</span>
                    <select
                      aria-label="Assign lead to a saved search"
                      defaultValue=""
                      disabled={savingReview}
                      onChange={(event) => {
                        if (!event.target.value) return;
                        void saveLeadUpdate(
                          { territory_id: event.target.value },
                          "Lead assigned to saved search",
                        );
                      }}
                    >
                      <option value="">Unassigned — choose a saved search</option>
                      {audiences.map((audience) => <option key={audience.id} value={audience.id}>{audience.label}</option>)}
                    </select>
                  </label>
                ) : null}
              </>
            ) : null}

            <div className="drawer-body">
              {activeTab === "evaluation" ? contact.buyer_match ? (
                <BuyerMatch contact={contact} />
              ) : contact.lead_match ? (
                <dl className="drawer-source-data drawer-business-attributes" aria-label="Offer match evidence">
                  {contact.lead_match.map((item, index) => (
                    <div key={`${item.attribute_key}-${index}`}>
                      <dt>{item.label}</dt>
                      <dd>{typeof item.value === "boolean" ? (item.value ? "Yes" : "No") : item.value}
                        {item.source ? <small className="offer-match-source">{item.source.replace(/_/g, " ")}</small> : null}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <LeadWebsiteEvaluation
                  key={contact.business_id || contact.id}
                  api={api}
                  contact={contact}
                  savedEvaluation={websiteEvaluation}
                />
              ) : null}
              {activeTab === "overview" ? (
                <>
                  {!mapsListing && !showEvaluation ? (
                    <section className="drawer-opportunity-panel">
                      <div className="drawer-section-heading">
                        <h3>Matched signals</h3>
                        {contact.evidence ? <span title={EVIDENCE_HINTS[contact.evidence.label]}>
                          {EVIDENCE_LABELS[contact.evidence.label]}
                        </span> : null}
                      </div>
                      {opportunity.services?.length ? <div className="drawer-matched-services">{opportunity.services.map((service) => <span key={service}>{service}</span>)}</div> : null}
                      {contact.buyer_match?.length ? <BuyerMatchSignals contact={contact} /> : opportunityReasons.length ? (
                        <ul>
                          {opportunityReasons.slice(0, 4).map((reason) => (
                            <li key={reason}>{reason}</li>
                          ))}
                        </ul>
                      ) : (
                        <p>
                          {opportunity.level === "unknown"
                            ? "Signal checks are still pending for this business."
                            : "No matching signal is available from the latest checks."}
                        </p>
                      )}
                    </section>
                  ) : null}

                  {!mapsListing ? <p className="drawer-summary">{drawerSummary}</p> : null}

                  {contact.approach ? (
                    <section className="drawer-approach-panel">
                      <div className="drawer-section-heading">
                        <h3>Suggested approach</h3>
                        <span>{contact.approach.best_channel.replace(/_/g, " ")}</span>
                      </div>
                      <p>{contact.approach.channel_reason}</p>
                      {contact.approach.opener ? <strong>{contact.approach.opener}</strong> : null}
                      {contact.approach.talk_track?.length ? (
                        <ul>
                          {contact.approach.talk_track.slice(0, 3).map((item) => <li key={item}>{item}</li>)}
                        </ul>
                      ) : null}
                    </section>
                  ) : onGenerateApproach ? (
                    <section className="drawer-approach-panel is-empty">
                      <div className="drawer-section-heading">
                        <h3>Suggested approach</h3>
                        <button disabled={generatingApproach} type="button" onClick={() => void generateApproach()}>
                          <Sparkles size={13} />
                          {generatingApproach ? "Generating..." : "Generate"}
                        </button>
                      </div>
                      <p>Generate an evidence-grounded opener and talk track for this contact.</p>
                    </section>
                  ) : null}

                  {!mapsListing ? <section className="drawer-structured-section">
                    <h3>Evidence</h3>
                    <dl className="drawer-detail-list drawer-info-card">
                    <DrawerRow icon={<Sparkles size={16} />} label="Found in">
                      {leadSourceLabel(contact)}
                    </DrawerRow>
                    {contact.also_listed_in?.length ? (
                      <DrawerRow icon={<FileText size={16} />} label="Also listed in">
                        <span className="drawer-listings">
                          {contact.also_listed_in.map((listing) => listing.url && /^https?:\/\//i.test(listing.url)
                            ? <a key={listing.label} href={listing.url} target="_blank" rel="noreferrer">{listing.label}</a>
                            : <span key={listing.label}>{listing.label}</span>)}
                        </span>
                      </DrawerRow>
                    ) : null}
                    <DrawerRow icon={<Globe size={16} />} label="Website">
                      {website ? (
                        <a href={website} target="_blank" rel="noreferrer">
                          {displayUrl(website)}
                        </a>
                      ) : (
                        <span>{contactWebsitePresenceLabel(contact)}</span>
                      )}
                    </DrawerRow>
                    </dl>
                  </section> : null}

                  <section className="drawer-structured-section">
                    <h3>Contact</h3>
                    <dl className="drawer-detail-list drawer-info-card">
                    <DrawerRow icon={<Mail size={16} />} label="Email">
                      {email ? (
                        <button type="button" onClick={() => copy(email, "Email")}>
                          {email}
                          <span className={`inline-status verification-${verification}`}>
                            <Check size={11} />
                            {emailAvailabilityLabel(contact)}
                          </span>
                          <Copy size={13} />
                        </button>
                      ) : (
                        <span>No email found</span>
                      )}
                    </DrawerRow>
                    {!mapsListing ? <DrawerRow icon={<ExternalLink size={16} />} label="Contact page">
                      {contactUrl ? (
                        <a href={contactUrl} target="_blank" rel="noreferrer">Open contact page</a>
                      ) : (
                        <span>No contact page found</span>
                      )}
                    </DrawerRow> : null}
                    {!mapsListing ? <DrawerRow icon={<Phone size={16} />} label="Phone">
                      {phone ? (
                        <span className="drawer-phone">
                          <a href={`tel:${phone.replace(/[^\d+]/g, "")}`}>{formatPhone(phone)}</a>
                          <button type="button" aria-label="Copy phone" title="Copy phone" onClick={() => copy(phone, "Phone")}>
                            <Copy size={13} />
                          </button>
                        </span>
                      ) : "No phone found"}
                    </DrawerRow> : null}
                  </dl>
                  </section>

                  <ContactActivityTrail items={activityItems} />

                  {onRecordOutcome ? (
                    <section className="drawer-outcome-panel">
                      <div className="drawer-section-heading">
                        <h3>Sales outcome</h3>
                        <span>{contact.latest_outcome ? outcomeLabel(contact.latest_outcome) : "Not recorded"}</span>
                      </div>
                      <div className="drawer-outcome-control">
                        <select
                          aria-label="Sales outcome"
                          value={selectedOutcome}
                          onChange={(event) => setSelectedOutcome(event.target.value as LeadOutcomeValue | "")}
                        >
                          <option value="">Choose outcome</option>
                          {leadOutcomeOptions.map((option) => (
                            <option key={option.value} value={option.value}>{option.label}</option>
                          ))}
                        </select>
                        <button disabled={!selectedOutcome || savingOutcome} type="button" onClick={() => void recordOutcome()}>
                          {savingOutcome ? "Saving..." : "Record"}
                        </button>
                      </div>
                    </section>
                  ) : null}
                </>
              ) : null}

              {activeTab === "evidence" ? (
                <>
                  <section className="drawer-verification-panel">
                    <div className="drawer-section-heading">
                      <h3>Contact verification</h3>
                      <span>{contactVerificationSummary(contact)}</span>
                    </div>
                    <p>{contact.verification_reason || verificationStatusDescription(contact)}</p>
                    {verificationDetails.length ? (
                      <div className="verification-detail-row">
                        {verificationDetails.map((detail) => (
                          <span key={detail}>{detail}</span>
                        ))}
                      </div>
                    ) : null}
                  </section>

                  <section className={blocked ? "drawer-contact-policy-panel is-blocked" : "drawer-contact-policy-panel"}>
                    <div className="drawer-section-heading">
                      <h3>Contact policy</h3>
                      <span>{contactPolicyStatusLabel(policyStatus)}</span>
                    </div>
                    <p>{contactPolicyDescription(contact)}</p>
                    <div className="review-secondary-row contact-policy-actions">
                      <button
                        type="button"
                        disabled={savingReview || policyStatus === "suppressed"}
                        onClick={() =>
                          void updateContactPolicy(
                            { status: "suppressed", reason: "Manually marked do-not-contact.", scope: "product" },
                            "Do not contact",
                          )
                        }
                      >
                        Do not contact
                      </button>
                      <button
                        type="button"
                        disabled={savingReview || policyStatus === "bounced"}
                        onClick={() =>
                          void updateContactPolicy(
                            { status: "bounced", reason: "Email bounced or failed delivery.", scope: "product" },
                            "Marked bounced",
                          )
                        }
                      >
                        Mark bounced
                      </button>
                      <button
                        type="button"
                        disabled={savingReview || policyStatus === "unsubscribed"}
                        onClick={() =>
                          void updateContactPolicy(
                            { status: "unsubscribed", reason: "Contact requested no further outreach.", scope: "product" },
                            "Marked unsubscribed",
                          )
                        }
                      >
                        Unsubscribed
                      </button>
                      {blocked ? (
                        <button
                          type="button"
                          disabled={savingReview}
                          onClick={() => void updateContactPolicy({ status: "allowed" }, "Contact allowed")}
                        >
                          Clear block
                        </button>
                      ) : null}
                    </div>
                  </section>

                  <section className="drawer-agent-panel">
                    <div className="drawer-section-heading">
                      <h3>Evidence review</h3>
                      <span>{agentAssessment ? "Stored evidence" : "Not reviewed"}</span>
                    </div>
                    {agentAssessment ? (
                      <>
                        <p className="agent-rationale">{agentAssessment.rationale}</p>
                        <div className="agent-evidence-grid">
                          <EvidenceList title="Observed signals" items={agentAssessment.positiveSignals} empty="No positive signals recorded." />
                          <EvidenceList title="Missing evidence" items={agentAssessment.missingEvidence} empty="No missing evidence called out." />
                          <EvidenceList title="Risks" items={agentAssessment.risks} empty="No specific risks captured." />
                        </div>
                      </>
                    ) : (
                      <p className="agent-rationale">Review the stored evidence against the product criteria.</p>
                    )}
                    {onQualifyLead ? (
                      <div className="review-secondary-row">
                        <button type="button" disabled={qualifying} onClick={runAgentCheck}>
                          {qualifying ? "Checking..." : agentAssessment ? "Refresh review" : "Review evidence"}
                        </button>
                      </div>
                    ) : null}
                  </section>

                  <section className="drawer-review-panel">
                    <div className="drawer-section-heading">
                      <h3>Review</h3>
                      <span>{reviewStatusLabel(currentReviewStatus)}</span>
                    </div>
                    <div className="review-action-row">
                      {(["good_fit", "maybe", "not_fit"] as LeadReviewStatus[]).map((status) => (
                        <button
                          className={currentReviewStatus === status ? "active" : ""}
                          disabled={savingReview}
                          key={status}
                          type="button"
                          onClick={() => chooseReviewStatus(status)}
                        >
                          {reviewStatusLabel(status)}
                        </button>
                      ))}
                    </div>
                    <label className="review-note-field">
                      <span>Note</span>
                      <textarea
                        placeholder="Why this contact is or is not worth pursuing"
                        value={reviewNote}
                        onChange={(event) => setReviewNote(event.target.value)}
                      />
                    </label>
                    <div className="review-secondary-row">
                      <button type="button" disabled={savingReview} onClick={saveReviewNote}>
                        Save note
                      </button>
                    </div>
                  </section>

                  {!mapsListing ? <div className="drawer-chip-row">
                    {signals.slice(0, 6).map((signal) => (
                      <span key={signal}>{signal}</span>
                    ))}
                  </div> : null}

                  {!mapsListing && evidenceNotes.length ? (
                    <section className="drawer-section">
                      <h3>Evidence notes</h3>
                      <ul className="drawer-notes">
                        {evidenceNotes.slice(0, 5).map((note) => (
                          <li key={note}>{note}</li>
                        ))}
                      </ul>
                    </section>
                  ) : null}
                </>
              ) : null}

            </div>

            <footer className="drawer-footer drawer-action-footer">
              {dismissedView ? (
                <button
                  className="drawer-restore-action"
                  type="button"
                  disabled={savingReview}
                  onClick={() => void restoreLead()}
                >
                  <RotateCw size={14} />
                  Restore to Leads
                </button>
              ) : (
                <>
                  <div className="drawer-footer-secondary">
                    {shortlisted ? (
                      <button
                        type="button"
                        disabled={savingReview || !canShortlist}
                        onClick={toggleShortlist}
                      >
                        Remove shortlist
                      </button>
                    ) : null}
                  <button
                    className={currentReviewStatus === "not_fit" ? "active" : ""}
                    type="button"
                    disabled={savingReview || blocked}
                    onClick={() => chooseReviewStatus("not_fit")}
                  >
                    Dismiss
                  </button>
                  </div>
                  <button
                    className="drawer-primary-action"
                    type="button"
                    disabled={shortlisted ? savingOutcome || contacted : savingReview || !canShortlist}
                    onClick={shortlisted ? () => void markContacted() : toggleShortlist}
                  >
                    {shortlisted ? <Check size={14} aria-hidden="true" /> : null}
                    {shortlisted ? (contacted ? "Contacted" : "Mark contacted") : "Shortlist"}
                  </button>
                </>
              )}
            </footer>
      </aside>

      {outreachOpen ? (
        <Modal title={contactName || "Outreach"} onClose={() => setOutreachOpen(false)}>
          <div className="outreach-modal-body">
          <div className="outreach-modal-recipient">
            <span>To</span>
            <strong>{contactName || "Unknown contact"}</strong>
            <span>{email || "No email on file"}</span>
          </div>
          <div className="drawer-section-heading">
            <h3>Status</h3>
            <span>{message ? messageStatusLabel(message.status) : canDraft ? "Not generated" : "Shortlist required"}</span>
          </div>
          {message ? (
            <>
              <label className="draft-field">
                <span>Subject</span>
                <input
                  value={draftSubject}
                  onChange={(event) => setDraftSubject(event.target.value)}
                  disabled={message.status === "sent"}
                />
              </label>
              <label className="draft-field">
                <span>Body</span>
                <textarea
                  value={draftBody}
                  onChange={(event) => setDraftBody(event.target.value)}
                  disabled={message.status === "sent"}
                />
              </label>
              {approvedBy && (message.status === "approved" || message.status === "sent") ? (
                <p className="outreach-modal-approved">Approved by {approvedBy}</p>
              ) : null}
              <div className="draft-action-row">
                <button type="button" disabled={savingDraft || !draftBody.trim() || message.status === "sent"} onClick={saveDraft}>
                  Save
                </button>
                <button type="button" disabled={savingDraft || !draftBody.trim()} onClick={copyDraft}>
                  <Copy size={13} />
                  Copy
                </button>
                {message.status === "pending_approval" || message.status === "draft" ? (
                  <button type="button" disabled={savingDraft || !draftBody.trim()} onClick={approveDraft}>
                    Approve
                  </button>
                ) : null}
                {message.status === "approved" && emailSendingAvailable ? (
                  <button type="button" disabled={savingDraft || !canSend} onClick={sendDraft}>
                    Send email
                  </button>
                ) : null}
                {message.status === "sent" ? (
                  <button type="button" disabled={savingDraft} onClick={markReplied}>
                    Mark replied
                  </button>
                ) : null}
              </div>
              {message.status === "approved" && !canSend ? (
                <p className="draft-warning">{sendBlockReason}</p>
              ) : null}
            </>
          ) : canDraft ? (
            <button className="generate-draft-button" type="button" disabled={savingDraft} onClick={generateDraft}>
              Generate draft
            </button>
          ) : (
            <p className="draft-warning">
              {blocked
                ? "This contact is blocked from outreach."
                : shortlisted && !verified
                  ? "Verify this contact before generating outreach."
                  : !email
                    ? "Find an email before generating outreach."
                    : "Mark this contact as Good fit or Maybe, then shortlist it before drafting."}
            </p>
          )}
          </div>
        </Modal>
      ) : null}
    </div>
  );
}

function DrawerRow({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div className="drawer-row">
      <dt>
        <span className="drawer-row-icon">{icon}</span>
        <span className="drawer-row-label">{label}</span>
      </dt>
      <dd>{children}</dd>
    </div>
  );
}

function ContactActivityTrail({ items }: { items: ContactActivityItem[] }) {
  const completedCount = items.filter((item) => item.complete).length;

  return (
    <section className="drawer-activity-panel">
      <div className="drawer-section-heading">
        <h3>Activity</h3>
        <span>
          {completedCount}/{items.length}
        </span>
      </div>
      <ol className="drawer-activity-list">
        {items.map((item) => (
          <li className={`activity-${item.tone}`} key={item.label}>
            <span className="activity-marker" aria-hidden="true">
              {item.complete ? <Check size={11} /> : null}
            </span>
            <span className="activity-copy">
              <strong>{item.label}</strong>
              <span>{item.detail}</span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function EvidenceList({ title, items, empty }: { title: string; items: string[]; empty: string }) {
  const visibleItems = items.filter(Boolean).slice(0, 3);
  return (
    <div className="agent-evidence-list">
      <strong>{title}</strong>
      {visibleItems.length ? (
        <ul>
          {visibleItems.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : (
        <p>{empty}</p>
      )}
    </div>
  );
}

function getRunPrompt(run: { source_input?: string | null; source_inputs?: Record<string, unknown> } | undefined) {
  const prompt = run?.source_inputs?.source_request_prompt;
  if (typeof prompt === "string" && prompt.trim()) return prompt.trim();
  const compiledQuery = run?.source_inputs?.compiled_query;
  if (typeof compiledQuery === "string" && compiledQuery.trim() && !compiledQuery.startsWith("http")) {
    return compiledQuery.trim();
  }
  if (run?.source_input?.trim() && !run.source_input.trim().startsWith("http")) return run.source_input.trim();
  return "";
}

function requestedResultCount(
  run: { max_leads?: number; source_inputs?: Record<string, unknown> } | undefined,
) {
  const value = run?.source_inputs?.requested_result_count;
  if (typeof value === "number" && Number.isFinite(value) && value > 0) return value;
  return run?.max_leads || 25;
}

function storedSearchContract(
  run: { source_inputs?: Record<string, unknown> } | undefined,
): Record<string, unknown> {
  const raw = run?.source_inputs?.business_index_contract;
  const contract = isRecord(raw) ? { ...raw } : {};
  const contractHash = storedSearchContractHash(run);
  if (contractHash) contract.contract_hash = contractHash;
  return contract;
}

function storedSearchContractHash(
  run: { source_inputs?: Record<string, unknown> } | undefined,
): string {
  const value = run?.source_inputs?.search_contract_hash;
  return typeof value === "string" ? value : "";
}

function storedEvidenceMaxAge(
  run: { source_inputs?: Record<string, unknown> } | undefined,
): number {
  const contract = run?.source_inputs?.business_index_contract;
  const value = isRecord(contract) ? contract.evidence_max_age_days : undefined;
  return typeof value === "number" && value > 0 ? value : 30;
}

function isReachableContact(contact: DiscoveryResult) {
  return Boolean(
    !isContactBlocked(contact)
      && verificationStatus(contact) !== "invalid"
      && (contact.contact_email || contact.research?.contact_email || getPhone(contact)),
  );
}

function isBulkOutreachReadyContact(contact: DiscoveryResult) {
  return Boolean(
    !isContactBlocked(contact)
      && canShortlistContact(contact)
      && isVerifiedContact(contact)
      && bulkOutreachEmail(contact),
  );
}

void isBulkOutreachReadyContact;

function bulkOutreachEmail(contact: DiscoveryResult) {
  return contact.contact_email || contact.research?.contact_email || "";
}

function bulkOutreachSkipReason(contact: DiscoveryResult) {
  if (isContactBlocked(contact)) return contactPolicyDescription(contact);
  if (!canShortlistContact(contact)) return "Needs a Good fit or Maybe decision.";
  if (!bulkOutreachEmail(contact)) return "Missing email.";
  if (!isVerifiedContact(contact)) return "Email is not verified.";
  return "Not ready for outreach.";
}

function reviewStatus(contact: DiscoveryResult): LeadReviewStatus {
  return contact.review_status || "unreviewed";
}

function reviewStatusLabel(status: LeadReviewStatus) {
  const labels: Record<LeadReviewStatus, string> = {
    unreviewed: "Needs review",
    good_fit: "Accepted",
    maybe: "Maybe",
    not_fit: "Rejected",
  };
  return labels[status];
}

function verificationStatus(contact: DiscoveryResult): ContactVerificationStatus {
  return contact.verification_status || "unverified";
}

function verificationStatusLabel(status: ContactVerificationStatus) {
  const labels: Record<ContactVerificationStatus, string> = {
    unverified: "Unverified",
    valid: "Verified",
    risky: "Risky",
    invalid: "Invalid",
    unknown: "Unknown",
  };
  return labels[status];
}

function emailAvailabilityLabel(contact: DiscoveryResult) {
  const status = verificationStatus(contact);
  if (status === "valid") return "deliverable";
  if (status === "risky") return "risky";
  if (status === "invalid") return "invalid";
  if (status === "unknown") return "unknown";
  return "found";
}

function verificationStatusDescription(contact: DiscoveryResult) {
  const status = verificationStatus(contact);
  if (status === "valid") return "This contact passed the configured verification check.";
  if (status === "risky") return "The contact may be reachable but has verification risk.";
  if (status === "invalid") return "The contact failed the configured verification check.";
  if (status === "unknown") return "The configured verification check could not confirm this contact.";
  return "This contact has not been verified yet.";
}

function contactPolicyStatus(contact: DiscoveryResult): ContactPolicyStatus {
  return contact.contact_policy_status || "allowed";
}

function isContactBlocked(contact: DiscoveryResult) {
  return contactPolicyStatus(contact) !== "allowed";
}

function contactPolicyStatusLabel(status: ContactPolicyStatus) {
  const labels: Record<ContactPolicyStatus, string> = {
    allowed: "Allowed",
    suppressed: "Do not contact",
    unsubscribed: "Unsubscribed",
    bounced: "Bounced",
  };
  return labels[status];
}

function contactPolicyDescription(contact: DiscoveryResult | undefined) {
  if (!contact) return "No contact policy has been set.";
  if (contact.contact_policy_reason) return contact.contact_policy_reason;
  const status = contactPolicyStatus(contact);
  if (status === "suppressed") return "This contact is manually blocked from outreach.";
  if (status === "unsubscribed") return "This contact requested no further outreach.";
  if (status === "bounced") return "This contact is blocked because email delivery bounced.";
  return "This contact can be shortlisted, drafted, and sent after the normal checks pass.";
}

function contactVerificationSummary(contact: DiscoveryResult) {
  const status = verificationStatus(contact);
  const score = typeof contact.verification_score === "number" ? ` · ${contact.verification_score}` : "";
  const provider = contact.verification_provider ? ` via ${contact.verification_provider}` : "";
  return `${verificationStatusLabel(status)}${score}${provider}`;
}

function verificationDetailChips(details: Record<string, unknown> | null | undefined) {
  if (!details) return [];
  const chips: string[] = [];
  const providerStatus = rawValueToString(details.provider_status);
  const providerReason = rawValueToString(details.provider_reason);
  if (providerStatus) chips.push(providerStatus.replace(/_/g, " "));
  if (providerReason && providerReason !== providerStatus) chips.push(providerReason.replace(/_/g, " "));
  if (truthyDetail(details.accept_all)) chips.push("accept-all");
  if (truthyDetail(details.disposable)) chips.push("disposable");
  if (truthyDetail(details.role)) chips.push("role account");
  if (truthyDetail(details.free)) chips.push("free email");
  if (truthyDetail(details.toxic)) chips.push(`toxicity: ${rawValueToString(details.toxic)}`);
  const suggestion = rawValueToString(details.did_you_mean);
  if (suggestion) chips.push(`suggested: ${suggestion}`);
  return chips.slice(0, 6);
}

function truthyDetail(value: unknown) {
  if (typeof value === "boolean") return value;
  if (typeof value === "string") return !["", "false", "no", "0", "unknown"].includes(value.trim().toLowerCase());
  if (typeof value === "number") return value > 0;
  return false;
}

function isVerifiedContact(contact: DiscoveryResult) {
  return verificationStatus(contact) === "valid";
}

function getAgentAssessment(contact: DiscoveryResult) {
  const qualification = contact.qualification;
  if (!qualification) return undefined;
  const fitStatus = legacyAdjustedFitStatus(
    contact,
    qualification.fit_status || deriveAgentFitStatus(qualification.qualified, qualification.score, qualification.recommended_next_step),
  );
  const criteriaEvidence = (qualification.criteria || []).flatMap((criterion) => criterion.evidence || []);
  const criteriaMissing = (qualification.criteria || []).flatMap((criterion) => criterion.missing_evidence || []);
  return {
    fitStatus,
    score: clampScore(qualification.score),
    rationale: qualification.rationale || "No rationale captured.",
    positiveSignals: [...new Set([...(qualification.positive_signals || []), ...criteriaEvidence])],
    missingEvidence: [...new Set([...(qualification.missing_evidence || []), ...criteriaMissing])],
    risks: [...new Set([...(qualification.risks || []), ...(contact.research?.disqualifiers || [])])],
  };
}

function deriveAgentFitStatus(qualified: boolean, score: number, nextStep?: string): AgentFitStatus {
  if (qualified && score >= 65) return "good_fit";
  if (score >= 50 && !/do not/i.test(nextStep || "")) return "maybe";
  return "not_fit";
}

function canShortlistContact(contact: DiscoveryResult) {
  const searchStatus = searchMatchStatus(contact);
  if (searchStatus === "unknown" || searchStatus === "not_matched") return false;
  const status = reviewStatus(contact);
  if (status === "not_fit") return false;
  if (searchStatus === "matched" || status === "good_fit" || status === "maybe") return true;
  const assessment = getAgentAssessment(contact);
  return assessment?.fitStatus === "good_fit" || assessment?.fitStatus === "maybe";
}

function searchMatchStatus(contact: DiscoveryResult): "matched" | "not_matched" | "unknown" | "" {
  return contactSearchMatch(contact).status;
}

function contactSearchMatch(contact: DiscoveryResult): {
  status: "matched" | "not_matched" | "unknown" | "";
  reason: string;
} {
  for (const raw of getRawObjects(contact)) {
    const status = rawValueToString(getRawValue(raw, "search_match.status"));
    if (status === "matched" || status === "not_matched" || status === "unknown") {
      return {
        status,
        reason: rawValueToString(getRawValue(raw, "search_match.reason")),
      };
    }
  }
  return { status: "", reason: "" };
}

function clampScore(value: number | null | undefined) {
  return Math.max(0, Math.min(100, Math.round(Number(value || 0))));
}

function legacyAdjustedFitStatus(contact: DiscoveryResult, status: AgentFitStatus): AgentFitStatus {
  if (contact.qualification?.score_breakdown || status !== "good_fit") return status;
  return legacyMissingProblemEvidence(contact) ? "maybe" : status;
}

function legacyMissingProblemEvidence(contact: DiscoveryResult) {
  const qualification = contact.qualification;
  if (!qualification) return false;
  const missing = [
    ...(qualification.missing_evidence || []),
    ...((qualification.criteria || []).flatMap((criterion) => criterion.missing_evidence || [])),
  ];
  return missing.some((item) => /quote|quoting|estimate|estimating|pricing|workflow|software usage|product\/problem|problem signal|problem fit/i.test(item || ""));
}

function contactListCategoryLabel(contact: DiscoveryResult) {
  const explicitType = cleanContactListText(contact.research?.business_type || "");
  if (explicitType && !isNoisyEnrichmentText(explicitType) && !isContactMetadataText(explicitType)) {
    return truncateText(explicitType, 42);
  }

  const combined = [
    contact.company_name,
    contact.description,
    contact.research?.summary,
    ...(contact.research?.signals || []),
  ]
    .filter(Boolean)
    .join(" ");
  if (/paint|stain|wallpaper|drywall|coating/i.test(combined)) return "Painting provider";
  if (/contract|renovation|repair|install/i.test(combined)) return "Service contractor";
  if (/landscap|roof|plumb|hvac|electric|clean/i.test(combined)) return "Local service provider";
  return "Local business";
}

function contactListEvidenceLine(contact: DiscoveryResult) {
  const assessment = getAgentAssessment(contact);
  const candidates = [
    assessment?.positiveSignals[0],
    contact.research?.signals?.[0],
    assessment?.rationale,
    contact.research?.summary,
    contact.description,
  ];
  for (const candidate of candidates) {
    const cleaned = cleanContactEvidenceText(candidate || "");
    if (
      cleaned &&
      !isNoisyEnrichmentText(cleaned) &&
      !isInternalQualificationText(cleaned) &&
      !isLowValueContactListText(cleaned)
    ) {
      return truncateText(cleaned, 88);
    }
  }
  if (bulkOutreachEmail(contact) && isVerifiedContact(contact)) return "Verified email available";
  if (bulkOutreachEmail(contact)) return "Email available";
  if (getPhone(contact)) return "Phone available";
  return "";
}

function contactListPrimarySignal(contact: DiscoveryResult) {
  const opportunity = contactOpportunityAssessment(contact);
  if (opportunity.level !== "unknown" && opportunity.signals[0]) {
    return truncateText(opportunity.signals[0], 88);
  }

  const rating = getRating(contact);
  const reviews = getReviewCount(contact);
  if (rating && reviews) return `${rating} stars · ${reviews} reviews`;
  if (isVerifiedContact(contact) && bulkOutreachEmail(contact)) return "Verified email available";
  if (contact.website_url || contact.research?.website_url) return "Public website available";
  if (bulkOutreachEmail(contact)) return "Public email available";
  if (getPhone(contact)) return "Public phone available";
  return "Public business listing available";
}

function contactWebsitePresenceLabel(contact: DiscoveryResult) {
  const status = contactResolvedWebsiteStatus(contact);
  if (status === "unavailable") return "Website unavailable";
  if (status === "parked") return "Parked website recorded";
  return "Website not verified";
}

function contactDrawerSummary(contact: DiscoveryResult) {
  const summary = cleanContactListText(contact.research?.summary || "");
  if (summary && !isNoisyEnrichmentText(summary) && summary.length <= 260) {
    return summary;
  }

  const assessment = getAgentAssessment(contact);
  const rationale = cleanContactListText(assessment?.rationale || "");
  if (rationale && !isNoisyEnrichmentText(rationale) && !isInternalQualificationText(rationale)) {
    return truncateText(rationale, 260);
  }

  const signals = [
    ...(assessment?.positiveSignals || []),
    ...(contact.research?.signals || []),
  ]
    .map(cleanContactEvidenceText)
    .filter((signal) => signal && !isNoisyEnrichmentText(signal) && !isLowValueContactListText(signal))
    .slice(0, 2);
  const geography = contact.geography || contact.research?.geography || "";
  const website = contact.website_url || contact.research?.website_url || "";
  const contactSignal = bulkOutreachEmail(contact)
    ? isVerifiedContact(contact)
      ? "a verified email"
      : "an email"
    : getPhone(contact)
      ? "a phone number"
      : "";
  const description = [
    `${contact.company_name} is listed as a ${contactListCategoryLabel(contact).toLowerCase()}${geography ? ` in ${geography}` : ""}.`,
    website ? `Public website evidence is available from ${displayUrl(website)}.` : "",
    contactSignal ? `ScoutLead found ${contactSignal} for outreach review.` : "",
    signals.length ? `Signals: ${signals.join("; ")}.` : "",
  ]
    .filter(Boolean)
    .join(" ");
  return description || "No research summary captured yet.";
}

function cleanContactListText(value: string) {
  return value
    .replace(/\s+/g, " ")
    .replace(/\bfrom\s+\d+\s+inspected\s+pages?\b/gi, "")
    .replace(/\bcontact\s+us\b/gi, "")
    .trim()
    .replace(/[|,;\s]+$/g, "")
    .trim();
}

function cleanContactEvidenceText(value: string) {
  const cleaned = cleanContactListText(value);
  const parts = cleaned
    .split(/\s+\|\s+/)
    .map((part) => part.trim())
    .filter((part) => part && !isContactMetadataText(part));
  return parts.join(" ").trim();
}

function isNoisyEnrichmentText(value: string) {
  return /website enrichment found|inspected pages|skip to content|home kitchen cabinet|call us or fill out/i.test(value);
}

function isInternalQualificationText(value: string) {
  return /matched (?:cached|existing) (?:public )?business evidence|fit \d+|source quality \d+|reachability \d+/i.test(value);
}

function isLowValueContactListText(value: string) {
  return /^(public email|email found|phone found|verified|unknown)$/i.test(value.trim()) || isContactMetadataText(value);
}

function isContactMetadataText(value: string) {
  const text = value.trim();
  return (
    isAddressLikeText(text) ||
    /^(phone|rating|reviews?):/i.test(text) ||
    /^reviews?\s+\d+/i.test(text)
  );
}

function isAddressLikeText(value: string) {
  return /\b\d{1,6}\s+[^|,;]*(?:\bst(?:reet)?\b|\brd\b|\broad\b|\bave(?:nue)?\b|\bdr(?:ive)?\b|\bblvd\b|\bboulevard\b|\bunit\b|\bsuite\b|\bste\b|#)/i.test(
    value,
  );
}

function contactMissingEvidenceLine(contact: DiscoveryResult) {
  const missing = getAgentAssessment(contact)?.missingEvidence.find((item) => {
    const cleaned = cleanContactListText(item || "");
    return cleaned && !isNoisyMissingEvidence(cleaned);
  });
  if (missing) return `Missing: ${truncateText(missing, 110)}`;
  if (!contact.contact_email && !contact.research?.contact_email) return `Missing: email`;
  if (!isVerifiedContact(contact)) return `Missing: verified contact`;
  return "";
}

function isNoisyMissingEvidence(value: string) {
  return /solo|owner[-\s]?operated|company size|number of employees|employee count|crew size|owner name not found|specific product\/problem (fit evidence is (weak|limited)|signal not found)|explicit quote or estimate workflow signal not found/i.test(
    value,
  );
}

function messageStatusLabel(status: string) {
  const labels: Record<string, string> = {
    draft: "Draft",
    pending_approval: "Pending approval",
    approved: "Approved",
    sent: "Sent",
    failed: "Failed",
    replied: "Replied",
    cancelled: "Cancelled",
  };
  return labels[status] || status.replace(/_/g, " ");
}

function contactActivityItems(contact: DiscoveryResult, message: Message | undefined): ContactActivityItem[] {
  const review = reviewStatus(contact);
  const verification = verificationStatus(contact);
  const policy = contactPolicyStatus(contact);
  const reviewed = review !== "unreviewed";
  const approvedAt = messageApprovalDate(message);
  const sentAt = message?.sent_at || contact.last_contacted_at || "";
  const messageFailed = message?.status === "failed" || message?.status === "cancelled";
  const messageSent = Boolean(sentAt || message?.status === "sent" || message?.status === "replied");
  const messageApproved = Boolean(approvedAt || messageSent || message?.status === "approved");
  const items: ContactActivityItem[] = [
    {
      label: "Found",
      detail: formatActivityDate(contact.created_at) || "Captured",
      complete: true,
      tone: "done",
    },
    {
      label: "Verified",
      detail: [
        verificationStatusLabel(verification),
        contact.verification_checked_at ? formatActivityDate(contact.verification_checked_at) : "",
      ]
        .filter(Boolean)
        .join(" · "),
      complete: verification !== "unverified",
      tone: activityToneForVerification(verification),
    },
    {
      label: "Reviewed",
      detail: [reviewStatusLabel(review), contact.reviewed_at ? formatActivityDate(contact.reviewed_at) : ""]
        .filter(Boolean)
        .join(" · "),
      complete: reviewed,
      tone: reviewed ? activityToneForReview(review) : "pending",
    },
    {
      label: "Shortlisted",
      detail: contact.shortlisted_at ? formatActivityDate(contact.shortlisted_at) || "Shortlisted" : "Not shortlisted",
      complete: Boolean(contact.shortlisted_at),
      tone: contact.shortlisted_at ? "done" : "pending",
    },
    {
      label: "Draft",
      detail: message
        ? [messageStatusLabel(message.status), formatActivityDate(message.created_at)].filter(Boolean).join(" · ")
        : "No draft yet",
      complete: Boolean(message),
      tone: messageFailed ? "blocked" : message ? "done" : "pending",
    },
    {
      label: "Approved",
      detail: messageApproved ? formatActivityDate(approvedAt || message?.updated_at || sentAt) || "Approved" : "Not approved",
      complete: messageApproved,
      tone: messageApproved ? "done" : messageFailed ? "blocked" : "pending",
    },
    {
      label: "Outreach",
      detail: message?.status === "replied"
        ? `Replied · ${formatActivityDate(message.updated_at) || "Marked replied"}`
        : messageSent
          ? `Sent · ${formatActivityDate(sentAt || message?.updated_at) || "Sent"}`
          : message?.status === "approved"
            ? "Approved, not sent"
            : "Not sent",
      complete: messageSent,
      tone: messageFailed ? "blocked" : message?.status === "approved" ? "warning" : messageSent ? "done" : "pending",
    },
  ];

  if (policy !== "allowed") {
    items.push({
      label: "Blocked",
      detail: [
        contactPolicyStatusLabel(policy),
        contact.contact_policy_checked_at ? formatActivityDate(contact.contact_policy_checked_at) : "",
      ]
        .filter(Boolean)
        .join(" · "),
      complete: true,
      tone: "blocked",
    });
  }

  return items;
}

function renderBulkTemplatePreview(
  template: string,
  contact: DiscoveryResult | undefined,
  product: Product | undefined,
) {
  if (!contact) return template.trim();
  const geography = contact.geography || contact.research?.geography || product?.target_geography || "";
  const fitReason =
    contact.qualification?.rationale ||
    contact.research?.summary ||
    contact.description ||
    "";
  const contactName = getContactName(contact);
  const tokens: Record<string, string> = {
    business_name: contact.company_name,
    company_name: contact.company_name,
    contact_name: contactName || `${contact.company_name} team`,
    recipient_name: contactName || `${contact.company_name} team`,
    geography,
    service_area: geography,
    fit_reason: fitReason,
    website_url: contact.website_url || contact.research?.website_url || "",
    product_name: product?.product_name || "our product",
    product_description: product?.product_description || "",
    value_proposition: product?.value_proposition || "",
    problem: product?.problem_being_solved || "field-service quoting",
    outreach_objective: product?.outreach_objective || "",
  };
  return template
    .replace(/{{\s*([a-zA-Z0-9_]+)\s*}}/g, (_match, key: string) => tokens[key.toLowerCase()] || "")
    .trim();
}

function mergeBatchMessages(current: Message[], updates: Message[]) {
  const merged = new Map(current.map((message) => [message.id, message]));
  for (const message of updates) {
    merged.set(message.id, message);
  }
  return Array.from(merged.values());
}

function activityToneForVerification(status: ContactVerificationStatus): ContactActivityTone {
  if (status === "valid") return "done";
  if (status === "risky" || status === "unknown") return "warning";
  if (status === "invalid") return "blocked";
  return "pending";
}

function activityToneForReview(status: LeadReviewStatus): ContactActivityTone {
  if (status === "not_fit") return "blocked";
  if (status === "maybe") return "warning";
  if (status === "good_fit") return "done";
  return "pending";
}

function messageApprovalDate(message: Message | undefined) {
  if (!isRecord(message?.approval)) return "";
  return rawValueToString(message.approval.approved_at);
}

function formatActivityDate(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return formatDate(date.toISOString());
}

function emptyBatchCopy(
  contactCount: number,
  state?: "setup" | "scoring" | "retrying" | "ready" | "empty" | "partial" | "failed",
  failureClass?: "rate_limit" | "quota" | "other" | null,
) {
  if (contactCount) {
    return {
      title: "No leads match this view.",
      detail: "Change the search or filter to inspect the leads in this batch.",
    };
  }
  if (state === "retrying") {
    return {
      title: "Retrying this lead batch.",
      detail: "The previous attempt failed. The worker has queued an automatic retry.",
    };
  }
  if (state === "scoring") {
    return {
      title: "Preparing this saved search.",
      detail: "Refresh shortly to see the latest available leads.",
    };
  }
  if (state === "setup") {
    return {
      title: "No lead batch has been generated yet.",
      detail: "Run this saved search to match businesses already stored in the database.",
    };
  }
  if (state === "failed") {
    const cause = failureClass === "rate_limit"
      ? "The search service is temporarily busy."
      : failureClass === "quota"
        ? "The search service is temporarily unavailable."
        : "The saved search stopped before completion.";
    return {
      title: "This lead batch could not be completed.",
      detail: `${cause} Please try again shortly.`,
    };
  }
  return {
    title: "No matching leads are available yet.",
    detail: "Results appear after matching businesses are evaluated. You can also try adjusting your search filters.",
  };
}

function outcomeLabel(value: string) {
  return leadOutcomeOptions.find((option) => option.value === value)?.label || value.replace(/_/g, " ");
}

function contactChannelLabel(value: LeadOutcomeChannel) {
  if (value === "phone") return "Call";
  if (value === "contact_form") return "Contact form";
  if (value === "instagram") return "Instagram";
  if (value === "text") return "Text";
  if (value === "email") return "Email";
  if (value === "visit") return "Visit";
  return "Other";
}

/** Contacted row summary, most urgent first so truncation drops the least useful part. */
function ContactedRowStatus({ contact }: { contact: DiscoveryResult }) {
  const due = contact.next_follow_up_at ? followUpDue(contact.next_follow_up_at) : null;
  const stage = contact.outreach_stage || "details_missing";
  return (
    <span className="contact-evidence-line contacted-row-status">
      <span className={stage === "details_missing" ? "is-missing" : undefined}>{outreachStages[stage]}</span>
      {due ? <span className={due.overdue ? "is-overdue" : undefined}
        title={`Follow-up due ${contactDate(contact.next_follow_up_at!)}`}>{due.text}</span> : null}
      {contact.last_touch_channel ? <span>Last: {contactChannelLabel(contact.last_touch_channel)}</span> : null}
      {contact.demo_visited ? <span>Demo visited</span> : null}
    </span>
  );
}

function refillPolicyLabel(value: Territory["refill_policy"]) {
  if (value === "when_depleted") return "Refill when depleted";
  if (value === "biweekly") return "Every two weeks";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function profileServiceLabel(value: string) {
  if (value === "website_availability") return "No website";
  if (value === "website_upgrade") return "Website needs improvement";
  return profileValueLabel(value);
}

function profileSignalLabel(value: string) {
  const labels: Record<string, string> = {
    website_unavailable: "Missing or unavailable website",
    reviews_under_15: "Reviews under 15",
  };
  return labels[value] || profileValueLabel(value);
}

function profileExclusionLabel(value: string) {
  const labels: Record<string, string> = {
    closed: "Closed or inactive",
    chains: "Chains",
    franchises: "Franchises",
    directories: "Directories",
    agencies: "Marketing agencies",
  };
  return labels[value] || profileValueLabel(value);
}

function profileValueLabel(value: string) {
  return titleCase(value.replace(/_/g, " "));
}

function matchesLeadText(contact: DiscoveryResult, search: string) {
  const needle = search.trim().toLowerCase();
  return !needle || [
    contact.company_name,
    contactListCategoryLabel(contact),
    contact.geography,
    contact.research?.geography,
    contactOpportunityReasons(contact).join(" "),
  ].filter(Boolean).join(" ").toLowerCase().includes(needle);
}

function matchesWorkflowView(
  contact: DiscoveryResult,
  view: LeadWorkflowView,
  context: { includeAllLeads: boolean; thisWeekCutoffMs: number },
) {
  const dismissed = reviewStatus(contact) === "not_fit" || isContactBlocked(contact);
  if (view === "contacted") return Boolean(contact.last_contacted_at && (!dismissed || contact.outreach_stage === "lost"));
  if (view === "dismissed") return dismissed;
  if (dismissed) return false;

  if (view === "inbox") {
    return Boolean(
      !contact.shortlisted_at
      && !contact.last_contacted_at
      && (context.includeAllLeads || reviewStatus(contact) === "unreviewed"),
    );
  }
  if (view === "this_week") {
    if (context.includeAllLeads) return true;
    const createdAt = new Date(contact.created_at).getTime();
    return Number.isFinite(createdAt) && createdAt >= context.thisWeekCutoffMs;
  }
  if (view === "shortlisted") {
    return Boolean(
      contact.shortlisted_at
      && !contact.last_contacted_at
    );
  }
  return true;
}

function contactAudienceLabel(
  contact: DiscoveryResult,
  territories: Territory[],
  runs: DiscoveryRun[],
) {
  const territoryId = contact.territory_id
    || runs.find((run) => run.id === contact.campaign_id)?.territory_id;
  return territories.find((territory) => territory.id === territoryId)?.label || "Unassigned";
}

function LeadRowMeta({ contact, opportunity }: {
  contact: DiscoveryResult;
  opportunity: LeadOpportunitySummary | null;
}) {
  const address = contact.geography || contact.research?.geography || getAddress(contact);
  const location = address ? shortLocation(address) : "";
  const domain = displayUrl(contact.website_url || contact.research?.website_url || "");
  const channels = [
    { label: "Email", Icon: Mail, available: contact.contact_email || contact.research?.contact_email },
    { label: "Phone", Icon: Phone, available: getPhone(contact) },
    { label: "Contact form", Icon: FileText, available: getContactUrl(contact) },
  ].filter(({ available }) => available);

  return (
    <small className="lead-row-meta">
      {opportunity ? <OpportunityPitch opportunity={opportunity} /> : null}
      {location ? <span className="lead-row-place" title={address}>{location}</span> : null}
      {domain ? <span className="lead-row-domain" title={domain}>{domain}</span> : null}
      {channels.length ? (
        <span
          className="lead-row-reach"
          role="img"
          aria-label={`Contact channels: ${channels.map(({ label }) => label).join(", ")}`}
        >
          {channels.map(({ label, Icon }) => (
            <span key={label} title={label} aria-hidden="true"><Icon size={14} /></span>
          ))}
        </span>
      ) : <span className="lead-row-reach is-unreachable">No contact found</span>}
    </small>
  );
}

function LeadIdentityDetails({ contact }: { contact: DiscoveryResult }) {
  const address = contact.geography || contact.research?.geography || getAddress(contact);
  const domain = displayUrl(contact.website_url || contact.research?.website_url || "");
  const website = domain || (contactResolvedWebsiteStatus(contact) === "missing" ? "No website found" : "");
  if (!address && !website) return null;

  return (
    <small className="lead-identity-details">
      {address ? <span>{address}</span> : null}
      {website ? <span>{website}</span> : null}
    </small>
  );
}

function formatLeadAge(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const elapsed = Date.now() - date.getTime();
  const hours = Math.max(0, Math.floor(elapsed / 3_600_000));
  if (hours < 1) return "Now";
  if (hours < 24) return `${hours}h`;
  const days = Math.floor(hours / 24);
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days}d`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

type ContactOpportunity = {
  level: "high" | "moderate" | "low" | "none" | "unknown";
  signals: string[];
  services?: string[];
};

// Some sources emit placeholders such as "Website Quality Score: null"; they say nothing.
function isMeaningfulSignal(message: string) {
  return Boolean(message) && !/:\s*(?:null|undefined|none|nan|n\/a)?\s*$/i.test(message);
}

function contactOpportunityAssessment(contact: DiscoveryResult): ContactOpportunity {
  const searchMatch = contactSearchMatch(contact);
  if (searchMatch.status === "unknown") {
    return {
      level: "unknown",
      signals: [
        searchMatch.reason || "Current evidence is still being checked against the search criteria.",
      ],
    };
  }
  const profileOpportunity = contactProfileMatchOpportunity(contact);
  if (profileOpportunity) return { ...profileOpportunity, signals: profileOpportunity.signals.filter(isMeaningfulSignal) };
  const websiteStatus = contactResolvedWebsiteStatus(contact);
  for (const raw of getRawObjects(contact).reverse()) {
    const value = getRawValue(raw, "digital_opportunity")
      ?? getRawValue(raw, "raw_payload.digital_opportunity")
      ?? getRawValue(raw, "evidence.digital_opportunity")
      ?? getRawValue(raw, "business_index_opportunity_evidence.digital_opportunity");
    if (!isRecord(value)) continue;
    const levelValue = typeof value.level === "string" ? value.level.toLowerCase() : "unknown";
    const level = (["high", "moderate", "low", "none"] as const).find((item) => item === levelValue) || "unknown";
    const signalRecords = Array.isArray(value.signals)
      ? value.signals
          .filter(isRecord)
      : [];
    const noWebsiteSignals = signalRecords.filter((signal) =>
      ["no_website_found", "no_website_listed"].includes(rawValueToString(signal.key)),
    );
    const signals = signalRecords
      .filter(
        (signal) =>
          websiteStatus !== "present"
          || !["no_website_found", "no_website_listed"].includes(rawValueToString(signal.key)),
      )
      .map((signal) => (typeof signal.message === "string" ? signal.message.trim() : ""))
      .filter(isMeaningfulSignal);
    if (websiteStatus === "present" && noWebsiteSignals.length && !signals.length) {
      return { level: "none", signals: [] };
    }
    if (
      websiteStatus !== "present"
      && noWebsiteSignals.length > 0
      && noWebsiteSignals.length === signalRecords.length
    ) {
      return {
        level: "unknown",
        signals: ["No website is recorded in the checked sources; verify before outreach."],
      };
    }
    return { level, signals };
  }
  return { level: "unknown", signals: [] };
}

function contactProfileMatchOpportunity(contact: DiscoveryResult): ContactOpportunity | null {
  for (const raw of getRawObjects(contact).reverse()) {
    const profileMatch = getRawValue(raw, "profile_match");
    if (!isRecord(profileMatch)) continue;
    const evidence = isRecord(profileMatch.signals) ? profileMatch.signals : {};
    const services = Array.isArray(profileMatch.matched_services)
      ? profileMatch.matched_services
          .filter(isRecord)
          .map((service) => rawValueToString(service.label))
          .filter(Boolean)
      : [];
    const selectedSignals = Object.entries(evidence).flatMap(([key, value]) =>
      isRecord(value) ? [[key, value] as const] : [],
    );
    if (!selectedSignals.length) {
      return { level: "unknown", signals: [], services };
    }
    const retiredWebsitePageSignals = new Set([
      "no_quote_flow",
      "quote_or_booking_form_present",
      "no_contact_form",
      "contact_form_present",
      "primary_cta_present",
      "click_to_call_present",
    ]);
    const matchedSignals = selectedSignals.filter(
      ([key, value]) => value.matched === true && !retiredWebsitePageSignals.has(key),
    );
    if (!matchedSignals.length) {
      return { level: "none", signals: [], services };
    }
    const hasConfirmedSignal = matchedSignals.some(([, value]) =>
      rawValueToString(value.confidence || "confirmed") === "confirmed",
    );
    return {
      level: hasConfirmedSignal ? "high" : "moderate",
      signals: matchedSignals.map(([key, value]) => profileSignalMessage(key, value)),
      services,
    };
  }
  return null;
}

function profileSignalMessage(signalKey: string, evidence: Record<string, unknown>) {
  const value = evidence.value;
  if (signalKey === "website_quality_score") {
    return "Website available to review.";
  }
  if (signalKey === "website_status") {
    if (rawValueToString(value) === "not_listed") {
      return "No website is listed in the latest source profile.";
    }
    if (rawValueToString(value) === "missing") return "No website was found after verification.";
    if (rawValueToString(value) === "unavailable") return "The known website was unreachable during the latest check.";
    if (rawValueToString(value) === "unknown") return "Website presence has not been verified.";
    return `Verified website status: ${rawValueToString(value).replace(/_/g, " ")}.`;
  }
  if (signalKey === "website_unavailable") {
    if (rawValueToString(value) === "not_listed") {
      return "No website is listed in the source profile; website presence is not yet independently verified.";
    }
    return `Website status is confirmed as ${rawValueToString(value) || "unavailable"}.`;
  }
  if (signalKey === "reviews_under_15") {
    const count = typeof value === "number" && Number.isFinite(value) ? value : 0;
    return `The business has ${count} public review${count === 1 ? "" : "s"}.`;
  }
  if (typeof value === "boolean") {
    const statements: Record<string, [string, string]> = {
      primary_cta_present: [
        "Primary call to action found.",
        "No primary call to action was found.",
      ],
      click_to_call_present: [
        "Click-to-call link found.",
        "No click-to-call link was found.",
      ],
      mobile_viewport_present: [
        "Mobile viewport configuration found.",
        "Mobile viewport configuration was not found.",
      ],
      online_payment_or_financing_present: [
        "Online payment or financing option found.",
        "No online payment or financing option was found.",
      ],
      service_area_pages_present: [
        "Service-area content found.",
        "No service-area content was found.",
      ],
    };
    const statement = statements[signalKey];
    if (statement) return statement[value ? 0 : 1];
  }
  const factKey = rawValueToString(evidence.fact_key) || signalKey;
  return `${profileValueLabel(factKey)}: ${rawValueToString(value) || String(value)}`;
}

function contactResolvedWebsiteStatus(contact: DiscoveryResult) {
  let storedStatus = "";
  for (const raw of getRawObjects(contact)) {
    const status = rawValueToString(
      getRawValue(raw, "business_attributes.website_status.value")
      ?? getRawValue(raw, "business_attributes.website_status"),
    );
    if (["unavailable", "parked"].includes(status)) return status;
    if (status && !storedStatus) storedStatus = status;
  }
  if (contact.website_url || contact.research?.website_url) return "present";
  return storedStatus || "unknown";
}

function verifiedMatchCount(contact: DiscoveryResult) {
  return (contact.buyer_match ?? []).filter(({ status }) => status === "verified").length;
}

function contactOpportunityReasons(contact: DiscoveryResult) {
  const assessment = contactOpportunityAssessment(contact);
  if (assessment.signals.length) return assessment.signals;

  const painSignals = (contact.research?.pain_indicators || [])
    .map((signal) => signal.trim())
    .filter(Boolean);
  if (painSignals.length) return [...new Set(painSignals)];

  const missing = contactMissingEvidenceLine(contact)
    .replace(/^Missing:\s*/i, "")
    .trim();
  if (missing && !/specific product\/problem fit evidence is weak/i.test(missing)) return [missing];

  const evidence = contactListEvidenceLine(contact).trim();
  return evidence ? [evidence] : [];
}

function contactSignals(contact: DiscoveryResult) {
  const signals = [
    ...(contact.research?.signals || []),
    ...(contact.research?.pain_indicators || []).map((signal) => `Pain: ${signal}`),
    ...(contact.qualification?.criteria || []).flatMap((criterion) => criterion.evidence || []),
  ];
  return signals.length ? [...new Set(signals)].slice(0, 5) : [contact.status.replace(/_/g, " ")];
}

function runTitle(runName: string, query: string) {
  const cleaned = runName.replace(/\s+discovery\s+\d{4}-.*/i, "").trim();
  if (cleaned && !/^contacts$/i.test(cleaned) && !/\bdiscovery\b/i.test(runName)) return titleCase(cleaned);
  const intentTitle = titleFromQuery(query);
  if (intentTitle) return intentTitle;
  const beforeWith = query.split(/\s+with\s+/i)[0]?.trim();
  return titleCase(beforeWith || "Contact list");
}

function titleFromQuery(query: string) {
  const clean = query
    .replace(/^(list|find|get|show)\s+/i, "")
    .replace(/^(independent|local|small)\s+/i, "")
    .trim();
  const match = clean.match(/^(.+?)\s+(?:in|near|around)\s+(.+?)(?:\s+(?:with|that|who|which|where)\b|$)/i);
  if (!match) return "";
  const subject = match[1]
    .replace(/\bcontacts?\b/gi, "")
    .replace(/\bcompanies\b/gi, "businesses")
    .trim();
  const location = match[2].replace(/[,.].*$/, "").trim();
  if (!subject || !location) return "";
  return `${titleCase(subject)} · ${titleCase(location)}`;
}

function titleCase(value: string) {
  return value
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => `${word.slice(0, 1).toUpperCase()}${word.slice(1)}`)
    .join(" ");
}

function displayUrl(value: string) {
  if (!value) return "";
  try {
    const parsed = new URL(value);
    return parsed.hostname.replace(/^www\./, "");
  } catch {
    return value;
  }
}

function truncateText(value: string, maxLength: number) {
  const compact = value.replace(/\s+/g, " ").trim();
  if (compact.length <= maxLength) return compact;
  return `${compact.slice(0, Math.max(0, maxLength - 3)).trim()}...`;
}
