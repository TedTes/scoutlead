import { ArrowRight, Check, ChevronDown, Copy, LoaderCircle, Pencil, Plus, Search, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties } from "react";

import { SearchSignalFields } from "../components/SearchSignalFields";
import { ProductSearchDraftFields } from "../components/ProductSearchDraftFields";
import { matchSearchTrade, parseSearchFilters } from "../utils/search-filters";
import { useToast } from "../shared-ui";
import { useAppData } from "../state/app-data";
import type { AttributeLeadWorkflow, LeadMatchAttribute, LeadMatchRule, LocationCity, LocationCountry, LocationRegion, ProductSearchDraft, ProductSignalSuggestions, ProfileCreateInput, ProfileCustomerKind, ProfileExclusion, ProfileOptions, SearchDraftIntent, Territory } from "../types/domain";

const SYSTEM_EXCLUSIONS: ProfileExclusion[] = ["closed", "directories"];
const VISIBLE_OPPORTUNITY_KEYS = new Set(["website_availability", "website_upgrade"]);
const MAX_SELECTED_CITIES = 5;
const PRIMARY_TRADE_COUNT = 6;
const MIN_GOOGLE_RATING = 0;
const MAX_GOOGLE_RATING = 5;
const MIN_GOOGLE_REVIEWS = 0;
const MAX_GOOGLE_REVIEWS = 500;
type FormMode = "create" | "edit" | "clone";

export function AudienceProfileScreen({ defaultFolderId = "" }: { defaultFolderId?: string }) {
  const { selectedProductId } = useAppData();
  return <ProductAudienceSetup key={selectedProductId} defaultFolderId={defaultFolderId} />;
}

function ProductAudienceSetup({ defaultFolderId }: { defaultFolderId: string }) {
  const { selectedProduct, selectedProductId, selectedProfile, territoryApi } = useAppData();
  const saved = selectedProduct?.search_draft;
  const [draftId] = useState(() => saved?.schema_version === 1 && saved.source === "local_businesses" &&
    saved.unavailable.length && (saved.niche_id || saved.trade || saved.city_ids.length || saved.places.length) &&
    !selectedProfile ? saved.generated_from : null);
  const [originalDraft, setOriginalDraft] = useState<ProductSignalSuggestions | null>();

  useEffect(() => {
    if (!draftId) return;
    let active = true;
    void territoryApi.getProductSignalSuggestions(selectedProductId, draftId).then(
      (draft) => { if (active) setOriginalDraft(draft.status === "ready" && draft.draft_id === draftId ? draft : null); },
      () => { if (active) setOriginalDraft(null); },
    );
    return () => { active = false; };
  }, [draftId, selectedProductId, territoryApi]);

  if (draftId && originalDraft === undefined) {
    return <section className="audience-setup-screen audience-compact-screen">
      <p className="audience-row-status" role="status"><LoaderCircle className="sl-spin" size={14} /> Loading search criteria…</p>
    </section>;
  }
  return <ProductAudienceProfile defaultFolderId={defaultFolderId} originalDraft={originalDraft} />;
}

function ProductAudienceProfile({ defaultFolderId, originalDraft }: {
  defaultFolderId: string;
  originalDraft?: ProductSignalSuggestions | null;
}) {
  const { audienceFolders, createProfile, updateProfile, profileBatch, selectedProduct, territories,
    selectedProductId, selectedProfile, territoryApi, autoSaveProduct } = useAppData();
  const productWorkflow = selectedProduct?.lead_workflow;
  const canChooseSignalType = !productWorkflow;
  const latestSearch = territories.find((search) =>
    search.product_id === selectedProductId && search.status !== "archived");
  const latestWorkflow = latestSearch?.search_contract?.attribute_workflow;
  const savedDraft = selectedProduct?.search_draft;
  const defaultWorkflow = savedDraft?.workflow ?? selectedProduct?.search_signal_defaults ?? latestWorkflow ?? productWorkflow;
  const isBasicProduct = selectedProduct?.source_evidence?.source === "basic_product";
  const [storedDefaults] = useState(() => {
    if (!savedDraft) return !isBasicProduct && latestSearch ? previousSearchDefaults(latestSearch, defaultWorkflow) : null;
    if (!originalDraft) return savedDraft;
    return {
      ...savedDraft, trade: originalDraft.trade, places: originalDraft.places, country_code: originalDraft.country_code,
      niche_id: null, region_code: "", city_ids: [],
    };
  });
  const initialDraft = useMemo(() => storedDefaults?.country_code === "MX"
    ? { ...storedDefaults, country_code: null, region_code: "", city_ids: [], places: [] }
    : storedDefaults, [storedDefaults]);
  const productFolders = audienceFolders.filter((folder) => folder.product_id === selectedProductId);
  const { showToast } = useToast();
  const [profileOptions, setProfileOptions] = useState<ProfileOptions | null>(null);
  const [optionsError, setOptionsError] = useState(false);
  const [attributeCatalog, setAttributeCatalog] = useState<LeadMatchAttribute[]>([]);
  const [attributeCatalogError, setAttributeCatalogError] = useState(false);
  const [searchText, setSearchText] = useState("");
  const [searchFeedback, setSearchFeedback] = useState("");
  const [moreTradesOpen, setMoreTradesOpen] = useState(false);
  const [intent, setIntent] = useState<SearchDraftIntent>(() => initialDraft ? { ...initialDraft, schema_version: 1 } : {
    schema_version: 1, target: "", source: null, source_label: null,
    trade: null, places: [], country_code: null, unavailable: [],
  });
  const [generation, setGeneration] = useState<ProductSignalSuggestions>();
  const [appliedDraftId, setAppliedDraftId] = useState<string | undefined>(savedDraft?.generated_from ?? undefined);
  const [generationError, setGenerationError] = useState(false);
  const [retryGeneration, setRetryGeneration] = useState(false);
  const [showDraftFilters, setShowDraftFilters] = useState(Boolean(defaultWorkflow?.rules.length || defaultWorkflow?.exclude_rules?.length));
  const skipAutoApply = useRef(Boolean(initialDraft));
  const [signalDraft, setSignalDraft] = useState<{
    productId: string;
    kind: "website" | "attributes";
    rules: LeadMatchRule[];
    excludeRules: LeadMatchRule[];
    match?: AttributeLeadWorkflow["match"];
  }>();
  const currentDraft = signalDraft?.productId === selectedProductId ? signalDraft : undefined;
  const usesAttributeRules = currentDraft
    ? currentDraft.kind === "attributes"
    : initialDraft ? Boolean(initialDraft.workflow) : Boolean(defaultWorkflow || isBasicProduct);
  const initialWorkflow = initialDraft ? initialDraft.workflow : defaultWorkflow;
  const selectedRules = currentDraft?.rules ?? initialWorkflow?.rules ?? [];
  const excludeRules = currentDraft?.excludeRules ?? initialWorkflow?.exclude_rules ?? [];
  const matchMode = currentDraft?.match ?? initialWorkflow?.match ?? "all";
  const [mode, setMode] = useState<FormMode>("create");
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [runNicheId, setNicheId] = useState<string | undefined>(initialDraft?.niche_id ?? undefined);
  const [countries, setCountries] = useState<LocationCountry[]>([]);
  const [regions, setRegions] = useState<LocationRegion[]>([]);
  const [cities, setCities] = useState<LocationCity[]>([]);
  const [countryCode, setCountryCode] = useState<string>(initialDraft?.country_code ?? "CA");
  const [regionCode, setRegionCode] = useState(initialDraft?.region_code ?? "");
  const [selectedCityIds, setSelectedCityIds] = useState<string[]>([]);
  const [cityQuery, setCityQuery] = useState("");
  const [citiesBusy, setCitiesBusy] = useState(true);
  const [customerKinds, setCustomerKinds] = useState<Array<Exclude<ProfileCustomerKind, "both">>>(
    initialDraft?.customer_kind && initialDraft.customer_kind !== "both" ? [initialDraft.customer_kind] : ["residential", "commercial"],
  );
  const [minGoogleRating, setMinGoogleRating] = useState(optionalNumberInput(initialDraft?.min_google_rating, MIN_GOOGLE_RATING));
  const [maxGoogleRating, setMaxGoogleRating] = useState(optionalNumberInput(initialDraft?.max_google_rating, MAX_GOOGLE_RATING));
  const [minReviewCount, setMinReviewCount] = useState(optionalNumberInput(initialDraft?.min_review_count, MIN_GOOGLE_REVIEWS));
  const [maxReviewCount, setMaxReviewCount] = useState(optionalNumberInput(initialDraft?.max_review_count, MAX_GOOGLE_REVIEWS));
  const [batchSize, setBatchSize] = useState(initialDraft?.batch_size ?? 25);
  const [refillPolicy, setRefillPolicy] = useState<Territory["refill_policy"]>(initialDraft?.refill_policy ?? "when_depleted");
  const [folderId, setFolderId] = useState(defaultFolderId);
  const [services, setServices] = useState<string[]>(initialDraft?.website_services ?? []);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [searchFailed, setSearchFailed] = useState(false);
  const [tradeAddOpen, setTradeAddOpen] = useState(false);
  const [newTrade, setNewTrade] = useState("");
  const [tradeActionBusy, setTradeActionBusy] = useState("");
  const [tradeActionError, setTradeActionError] = useState("");
  const submittingRef = useRef(false);
  const localSetupHeading = useRef<HTMLHeadingElement>(null);
  const focusLocalFilters = useRef(false);
  const locationRequest = useRef(0);
  const hasLocalSource = intent.source === "local_businesses" || mode !== "create";
  const hasUnsupported = mode === "create" && Boolean(intent.unavailable.length);
  const showLocalSearch = hasLocalSource && !hasUnsupported;

  useEffect(() => {
    if (!showLocalSearch || !focusLocalFilters.current) return;
    focusLocalFilters.current = false;
    localSetupHeading.current?.focus();
  }, [showLocalSearch]);

  useEffect(() => {
    if (!selectedProductId || mode !== "create" || selectedProfile || generationError ||
      (generation ? generation.status !== "pending" : !isBasicProduct || initialDraft)) return;
    let active = true;
    let timer: number | undefined;
    const read = async () => {
      try {
        let result = await territoryApi.getProductSignalSuggestions(selectedProductId);
        if (active && !generation && (result.status === "not_requested" || (retryGeneration && result.status === "unavailable"))) {
          result = await territoryApi.requestProductSearchDraft(selectedProductId);
        }
        if (!active) return;
        setGeneration(result);
        setGenerationError(result.status === "unavailable" || result.status === "not_requested");
      } catch {
        if (active) setGenerationError(true);
      }
    };
    if (generation?.status === "pending") timer = window.setTimeout(read, 2500);
    else void read();
    return () => { active = false; window.clearTimeout(timer); };
  }, [generation, generationError, initialDraft, isBasicProduct, mode, retryGeneration, selectedProductId, selectedProfile, territoryApi]);

  useEffect(() => {
    let active = true;
    setOptionsError(false);
    void territoryApi.getProfileOptions().then(
      (options) => { if (active) setProfileOptions(options); },
      () => { if (active) setOptionsError(true); },
    );
    return () => { active = false; };
  }, [territoryApi]);

  useEffect(() => {
    let active = true;
    void territoryApi.getLeadMatchAttributes().then(
      (catalog) => { if (active) setAttributeCatalog(catalog); },
      () => { if (active) setAttributeCatalogError(true); },
    );
    return () => { active = false; };
  }, [territoryApi]);

  const refreshProfileOptions = async () => {
    const options = await territoryApi.getProfileOptions();
    setProfileOptions(options);
    return options;
  };

  const addTrade = async () => {
    const label = newTrade.trim();
    if (!label || tradeActionBusy) return;
    setTradeActionBusy("add");
    setTradeActionError("");
    try {
      const created = await territoryApi.createTrade(label);
      await refreshProfileOptions();
      setNewTrade("");
      setTradeAddOpen(false);
      setNicheId(created.id);
      showToast({ title: `${created.label} added`, tone: "green" });
    } catch (error) {
      setTradeActionError(error instanceof Error ? error.message : String(error));
    } finally {
      setTradeActionBusy("");
    }
  };

  const hideTrade = async (tradeId: string, label: string) => {
    if (tradeActionBusy) return;
    setTradeActionBusy(tradeId);
    setTradeActionError("");
    try {
      await territoryApi.updateTrade(tradeId, { active: false });
      await refreshProfileOptions();
      if (nicheId === tradeId) setNicheId("");
      showToast({ title: `${shortTradeLabel(label)} hidden`, message: "This only changes your trade choices. Existing searches and data remain available.", tone: "green" });
    } catch (error) {
      setTradeActionError(error instanceof Error ? error.message : String(error));
    } finally {
      setTradeActionBusy("");
    }
  };

  useEffect(() => {
    if (mode === "create" && !editing) setFolderId(defaultFolderId);
  }, [defaultFolderId, editing, mode, selectedProductId]);

  useEffect(() => {
    let active = true;
    const requestId = ++locationRequest.current;
    setCitiesBusy(true);
    const country = initialDraft?.country_code ?? "CA";
    void Promise.all([
      territoryApi.listLocationCountries(),
      territoryApi.listLocationRegions(country),
      territoryApi.listLocationCities(country, initialDraft?.region_code || undefined),
    ]).then(([countryOptions, regionOptions, cityOptions]) => {
      if (!active || requestId !== locationRequest.current) return;
      setCountries(countryOptions.filter(({ code }) => code === "CA" || code === "US"));
      setRegions(regionOptions);
      setCities(cityOptions);
      setSelectedCityIds(matchDraftCities(cityOptions, initialDraft?.city_ids ?? [],
        initialDraft?.country_code ? initialDraft.places : []));
    }).catch(() => {
      if (active && requestId === locationRequest.current) setOptionsError(true);
    }).finally(() => {
      if (active && requestId === locationRequest.current) setCitiesBusy(false);
    });
    return () => { active = false; };
  }, [initialDraft, territoryApi]);

  const loadLocationScope = async (nextCountry: string, nextRegion: string, selectedIds?: string[], selectedNames: string[] = []) => {
    const requestId = ++locationRequest.current;
    setCitiesBusy(true);
    try {
      const [regionOptions, cityOptions] = await Promise.all([
        territoryApi.listLocationRegions(nextCountry),
        territoryApi.listLocationCities(nextCountry, nextRegion || undefined),
      ]);
      if (requestId !== locationRequest.current) return;
      setCountryCode(nextCountry);
      setRegionCode(nextRegion);
      setRegions(regionOptions);
      setCities(cityOptions);
      setSelectedCityIds(matchDraftCities(cityOptions, selectedIds ?? [], selectedNames));
      setCityQuery("");
    } catch (error) {
      if (requestId === locationRequest.current) {
        showToast({ title: "Cities could not be loaded", message: error instanceof Error ? error.message : String(error), tone: "red" });
      }
    } finally {
      if (requestId === locationRequest.current) setCitiesBusy(false);
    }
  };

  const businessTypes = profileOptions?.business_types || [];
  const profileTrade = mode === "create" && intent.trade ? matchSearchTrade(intent.trade, businessTypes) : undefined;
  const nicheId = profileTrade?.id ?? runNicheId ?? "";
  const selectedNiche = businessTypes.find((option) => option.id === nicheId);
  const tradeUse = new Map<string, number>();
  for (const search of territories) {
    if (search.product_id === selectedProductId && search.status !== "archived") {
      tradeUse.set(search.niche_id, (tradeUse.get(search.niche_id) ?? 0) + 1);
    }
  }
  const orderedTrades = [...businessTypes].sort((left, right) =>
    (tradeUse.get(right.id) ?? 0) - (tradeUse.get(left.id) ?? 0));
  const hasMoreTrades = orderedTrades.length > PRIMARY_TRADE_COUNT;
  const primaryTrades = orderedTrades.slice(0, PRIMARY_TRADE_COUNT);
  const visibleBusinessTypes = moreTradesOpen ? orderedTrades : primaryTrades.concat(
    selectedNiche && !primaryTrades.includes(selectedNiche) ? [selectedNiche] : [],
  );
  const setSearchRules = (rules: LeadMatchRule[], match = matchMode, excludes = excludeRules) =>
    setSignalDraft({ productId: selectedProductId, kind: "attributes", rules, excludeRules: excludes, match });
  const serviceOptions = profileOptions?.services || [];
  const enabledServices = serviceOptions.filter((service) => service.enabled && VISIBLE_OPPORTUNITY_KEYS.has(service.key));
  const enabledServiceKeys = new Set(enabledServices.map((service) => service.key));
  const ratingRangeValid = Number(minGoogleRating) <= Number(maxGoogleRating);
  const reviewRangeValid = Number(minReviewCount) <= Number(maxReviewCount);
  const selectedCities = useMemo(() => { const selected = new Set(selectedCityIds); return cities.filter((city) => selected.has(city.id)); }, [cities, selectedCityIds]);
  const visibleCities = useMemo(() => { const query = cityQuery.trim().toLowerCase(); return query ? cities.filter((city) => `${city.name} ${city.region_name || ""}`.toLowerCase().includes(query)) : cities; }, [cities, cityQuery]);
  const citySearchResults = useMemo(() => {
    if (!cityQuery.trim() || selectedCityIds.length >= MAX_SELECTED_CITIES) return [];
    const selected = new Set(selectedCityIds);
    return visibleCities.filter((city) => !selected.has(city.id));
  }, [cityQuery, selectedCityIds, visibleCities]);
  const chosenServices = usesAttributeRules ? [] : services;
  const validSignals = usesAttributeRules
    ? [...selectedRules, ...excludeRules].every((rule) => validSignalRule(rule, attributeCatalog))
    : services.every((service) => enabledServiceKeys.has(service));
  const attributeWorkflow: AttributeLeadWorkflow | null = usesAttributeRules
    ? { kind: "business_attributes", match: matchMode, rules: selectedRules, exclude_rules: excludeRules }
    : chosenServices.length ? null : { kind: "business_attributes", match: "all", rules: [], exclude_rules: [] };
  const valid = Boolean(selectedProductId && showLocalSearch && !citiesBusy && (mode === "edit" || countryCode === "CA" || countryCode === "US") &&
    selectedNiche && selectedCities.length && selectedCities.length <= MAX_SELECTED_CITIES &&
    customerKinds.length && validSignals && ratingRangeValid && reviewRangeValid);
  const activeBatch = useMemo(() => profileBatch?.audience.id === selectedProfile?.id ? profileBatch : null, [profileBatch, selectedProfile?.id]);

  const toggleCity = (city: LocationCity) => {
    skipAutoApply.current = true;
    if (selectedCityIds.includes(city.id)) {
      setSelectedCityIds(selectedCityIds.filter((id) => id !== city.id));
      return;
    }
    if (selectedCityIds.length >= MAX_SELECTED_CITIES) {
      showToast({ title: `Choose up to ${MAX_SELECTED_CITIES} cities`, message: "Remove a selected city before adding another.", tone: "red" });
      return;
    }
    setSelectedCityIds([...selectedCityIds, city.id]);
  };

  const applyGeneratedDraft = (next: ProductSignalSuggestions) => {
    skipAutoApply.current = true;
    setIntent(next);
    setAppliedDraftId(next.draft_id ?? undefined);
    setNicheId(undefined);
    setSearchRules(next.include.map(({ rule }) => rule), "all", next.exclude.map(({ rule }) => rule));
    setShowDraftFilters(Boolean(next.include.length || next.exclude.length));
    setServices([]);
    setSelectedCityIds([]);
    if (next.source === "local_businesses" && next.country_code) {
      void loadLocationScope(next.country_code, "", [], next.places);
    }
  };

  const changeDraftIntent = (next: SearchDraftIntent) => {
    skipAutoApply.current = true;
    setIntent(next);
    if (next.trade !== intent.trade) setNicheId(undefined);
    if (!showLocalSearch && next.source === "local_businesses" && !next.unavailable.length) {
      focusLocalFilters.current = true;
    }
    if (hasLocalSource || next.source !== "local_businesses") return;
    if (next.country_code && next.country_code !== countryCode) {
      void loadLocationScope(next.country_code, "", [], next.places);
    } else if (!selectedCityIds.length && next.country_code && next.places.length) {
      setSelectedCityIds(matchDraftCities(cities, [], next.places));
    }
  };

  useEffect(() => {
    if (generation?.status === "ready" && mode === "create" && !skipAutoApply.current &&
      (generation.source !== "local_businesses" || ((profileOptions || optionsError) && !citiesBusy))) {
      applyGeneratedDraft(generation);
    }
  }, [generation, mode, profileOptions, optionsError, citiesBusy]);

  const beginEdit = (nextMode: "edit" | "clone") => {
    if (!selectedProfile) return;
    setSearchFailed(false);
    setMode(nextMode);
    setEditing(true);
    setName(nextMode === "clone" ? `${selectedProfile.label} copy` : selectedProfile.label);
    setNicheId(selectedProfile.niche_id);
    const storedLocations = selectedProfile.locations || [];
    const nextCountry = (storedLocations[0]?.country_code || selectedProfile.country_code || "CA").toUpperCase();
    const nextRegion = storedLocations.length && storedLocations.every((location) => location.region_code === storedLocations[0]?.region_code) ? storedLocations[0]?.region_code || "" : "";
    if (nextMode === "clone" && nextCountry === "MX") {
      void loadLocationScope("CA", "");
    } else {
      void loadLocationScope(
        nextCountry,
        nextRegion,
        storedLocations.map((location) => location.id),
        storedLocations.length ? storedLocations.map((location) => location.city) : [selectedProfile.city],
      );
    }
    setCustomerKinds(selectedProfile.customer_kind === "both" ? ["residential", "commercial"] : [selectedProfile.customer_kind]);
    setMinGoogleRating(optionalNumberInput(selectedProfile.min_google_rating, MIN_GOOGLE_RATING));
    setMaxGoogleRating(optionalNumberInput(selectedProfile.max_google_rating, MAX_GOOGLE_RATING));
    setMinReviewCount(optionalNumberInput(selectedProfile.min_review_count, MIN_GOOGLE_REVIEWS));
    setMaxReviewCount(optionalNumberInput(selectedProfile.max_review_count, MAX_GOOGLE_REVIEWS));
    setBatchSize(selectedProfile.batch_size);
    setRefillPolicy(selectedProfile.refill_policy);
    setFolderId(selectedProfile.folder_id || "");
    setServices(selectedProfile.service_keys);
    const savedWorkflow = selectedProfile.search_contract?.attribute_workflow ?? productWorkflow;
    setSignalDraft({
      productId: selectedProductId,
      kind: savedWorkflow ? "attributes" : "website",
      rules: savedWorkflow?.rules ?? [],
      excludeRules: savedWorkflow?.exclude_rules ?? [],
      match: savedWorkflow?.match,
    });
  };

  const fitFilters = {
    customer_kind: customerKinds.length === 2 ? "both" as const : customerKinds[0] || "both",
    min_google_rating: boundedMinimum(minGoogleRating, MIN_GOOGLE_RATING),
    max_google_rating: boundedMaximum(maxGoogleRating, MAX_GOOGLE_RATING),
    min_review_count: boundedMinimum(minReviewCount, MIN_GOOGLE_REVIEWS),
    max_review_count: boundedMaximum(maxReviewCount, MAX_GOOGLE_REVIEWS),
  };

  const submit = async () => {
    if (!valid || !selectedCities.length || submittingRef.current) return;
    submittingRef.current = true;
    setSaving(true);
    setSearchFailed(false);
    const markets = selectedCities.map((city) => ({ city: city.name, place_label: city.label, place_provider: "geonames", place_external_id: city.id, country_code: city.country_code, region_code: city.region_code, region_name: city.region_name, latitude: city.latitude, longitude: city.longitude }));
    try {
      if (mode === "edit" && selectedProfile) {
        await updateProfile(selectedProfile.id, { label: name.trim() || autoName(selectedNiche?.label, selectedCities, chosenServices, serviceOptions), folder_id: folderId || null, niche_id: nicheId, ...fitFilters, locations: markets.map((market) => ({ id: market.place_external_id, city: market.city, label: market.place_label, provider: market.place_provider, external_id: market.place_external_id, country_code: market.country_code, region_code: market.region_code, region_name: market.region_name, latitude: market.latitude, longitude: market.longitude })), service_keys: chosenServices, attribute_workflow: attributeWorkflow, batch_size: batchSize, refill_policy: refillPolicy, exclusion_keys: SYSTEM_EXCLUSIONS });
        setEditing(false);
        showToast({ title: "Search updated", message: "New criteria will apply to the next batch.", tone: "green" });
      } else {
        if (mode === "create") await saveDefaults(defaults);
        const previousContext = selectedProfile?.search_contract?.draft_context;
        const draftContext = mode === "create" ? buildDraftIntent() : previousContext && {
          ...previousContext,
          country_code: countryCode === "US" ? "US" as const : "CA" as const,
          places: selectedCities.map(({ label }) => label),
        };
        const input: ProfileCreateInput = {
          product_id: selectedProductId, folder_id: folderId || null,
          name: name.trim() || autoName(selectedNiche?.label, selectedCities, chosenServices, serviceOptions),
          niche_id: nicheId, ...fitFilters, markets, services: chosenServices, attribute_workflow: attributeWorkflow,
          signals: [], draft_context: draftContext, allow_partial: mode === "clone" && Boolean(draftContext?.unavailable.length),
          exclude: SYSTEM_EXCLUSIONS, limit: batchSize, refill_policy: refillPolicy, exclude_already_delivered: true,
          ...(mode === "clone" && selectedProfile ? { clone_from_id: selectedProfile.id } : {}),
        };
        await createProfile(input);
        setEditing(false);
        setMode("create");
        showToast({ title: mode === "clone" ? "Search copied" : "Search created", tone: "green" });
      }
    } catch (error) {
      if (mode === "edit") {
        showToast({ title: "Search could not be saved", message: error instanceof Error ? error.message : String(error), tone: "red" });
      } else {
        setSearchFailed(true);
      }
    } finally {
      submittingRef.current = false;
      setSaving(false);
    }
  };

  const buildDraftIntent = (): SearchDraftIntent => ({
    schema_version: 1,
    target: intent.target,
    source: intent.source,
    source_label: intent.source_label,
    trade: intent.trade,
    places: intent.places,
    country_code: intent.country_code,
    unavailable: intent.unavailable,
  });

  const buildProductDraft = (): ProductSearchDraft => ({
    ...buildDraftIntent(),
    schema_version: 2,
    customer_kind: initialDraft?.customer_kind ?? "both",
    min_google_rating: initialDraft?.min_google_rating ?? null,
    max_google_rating: initialDraft?.max_google_rating ?? null,
    min_review_count: initialDraft?.min_review_count ?? null,
    max_review_count: initialDraft?.max_review_count ?? null,
    batch_size: initialDraft?.batch_size ?? 25,
    refill_policy: initialDraft?.refill_policy ?? "when_depleted",
    generated_from: appliedDraftId ?? null,
    niche_id: initialDraft?.trade === intent.trade ? initialDraft?.niche_id ?? null : null,
    region_code: initialDraft?.region_code ?? "",
    city_ids: initialDraft?.city_ids ?? [],
    website_services: chosenServices,
    workflow: attributeWorkflow,
  });

  const defaultsReady = mode === "create" && !selectedProfile && validSignals &&
    (initialDraft || appliedDraftId || skipAutoApply.current) &&
    intent.unavailable.every(({ label, evidence_needed }) => label.trim() && evidence_needed.trim());
  const defaults = defaultsReady ? JSON.stringify(buildProductDraft()) : "";
  const [defaultsStatus, saveDefaults] = useSearchDefaultsAutosave(selectedProductId, defaults, savedDraft, autoSaveProduct);

  const fillSearch = () => {
    if (!searchText.trim()) return;
    const parsed = parseSearchFilters(searchText, businessTypes, cities,
      mode === "create" ? [] : attributeCatalog, mode === "create" ? [] : enabledServices);
    const applied: string[] = [];
    if (parsed.trade && !profileTrade) {
      setNicheId(parsed.trade.id);
      applied.push("trade");
    }
    if (parsed.cities.length) {
      setSelectedCityIds(parsed.cities.map(({ id }) => id));
      applied.push("places");
    }
    if (parsed.rules.length && (usesAttributeRules || canChooseSignalType)) {
      setSearchRules(parsed.rules);
      applied.push("signals");
    } else if (parsed.serviceKeys.length && (!usesAttributeRules || canChooseSignalType)) {
      setSignalDraft({ productId: selectedProductId, kind: "website", rules: selectedRules, excludeRules });
      setServices(parsed.serviceKeys);
      applied.push("website opportunities");
    }
    setSearchFeedback(applied.length
      ? `Filled ${applied.join(", ")}. Review the filters before running the search.`
      : mode === "create" ? "Enter a supported trade or city." : "Choose a supported trade, place, or signal.");
  };

  if (selectedProfile && !editing) {
    const scoring = activeBatch?.state === "scoring" || activeBatch?.state === "retrying";
    const unavailableCriteria = selectedProfile.search_contract?.draft_context?.unavailable ?? [];
    return <section className="audience-status-screen">
      <header className="audience-page-heading audience-status-heading"><div><span>Saved search</span><h1>{selectedProfile.label}</h1><p>{selectedProfile.niche_label || "Local businesses"} · {profileLocationSummary(selectedProfile)}</p></div><div className="audience-status-actions"><button className="secondary" type="button" onClick={() => beginEdit("clone")}><Copy size={14} /> Copy</button><button className="secondary" type="button" onClick={() => beginEdit("edit")}><Pencil size={14} /> Edit</button></div></header>
      <div className="audience-status-panel"><span className={`audience-state is-${activeBatch?.state || "setup"}`}>{scoring ? <LoaderCircle className="sl-spin" size={15} /> : <Check size={15} />}{batchStateLabel(activeBatch?.state)}</span><strong>{activeBatch?.result_count || 0} leads in the current batch</strong><p>{batchStateCopy(activeBatch)}</p></div>
      {unavailableCriteria.length ? <section className="audience-draft-summary">
        <h2>Criteria that still need a data source</h2>
        <ul>{unavailableCriteria.map(({ effect, label }, index) => (
          <li key={index}>{effect === "exclude" ? "Exclude" : "Include"} · {label}</li>
        ))}</ul>
      </section> : null}
    </section>;
  }

  const formHint = citiesBusy ? "Loading cities…"
    : getFormHint(selectedNiche?.id ?? "", selectedCities.length, customerKinds.length, validSignals, ratingRangeValid, reviewRangeValid);
  const generatedName = autoName(selectedNiche?.label, selectedCities, chosenServices, serviceOptions);

  const preparingCriteria = !hasLocalSource && isBasicProduct && !initialDraft && !appliedDraftId && !generationError;
  const searchAction = mode === "edit" ? "Save search" : mode === "clone" ? "Create copy" : "Run";
  const hasSignalFilters = usesAttributeRules ? Boolean(selectedRules.length || excludeRules.length) : Boolean(chosenServices.length);
  const signalSection = (
    <section className="audience-compact-section" aria-labelledby="audience-status-title">
        <header className="audience-section-heading"><h2 id="audience-status-title">Signals</h2></header>
        {!showDraftFilters && !hasSignalFilters && mode === "create" ? (
          <button type="button" className="secondary" onClick={() => setShowDraftFilters(true)}><Plus size={14} /> Add filters</button>
        ) : <>
        {canChooseSignalType ? (
          <select className="product-settings-input search-signal-type" aria-label="Signal type"
            value={usesAttributeRules ? "attributes" : "website"}
            onChange={(event) => setSignalDraft({
              productId: selectedProductId,
              kind: event.target.value === "website" ? "website" : "attributes",
              rules: selectedRules,
              excludeRules,
              match: matchMode,
            })}>
            <option value="attributes">Business attributes</option>
            <option value="website">Website opportunities</option>
          </select>
        ) : null}
        {usesAttributeRules ? (
          attributeCatalogError ? <p className="audience-row-error" role="alert">Signals are unavailable.</p>
            : <div className="search-signal-editor">
                <fieldset>
                  <legend>Include</legend>
                  <SearchSignalFields catalog={attributeCatalog} rules={selectedRules} match={matchMode} onChange={setSearchRules} />
                </fieldset>
                <fieldset>
                  <legend>Exclude</legend>
                  <SearchSignalFields catalog={attributeCatalog} rules={excludeRules} excluding
                    onChange={(rules) => setSearchRules(selectedRules, matchMode, rules)} />
                </fieldset>
                {!selectedRules.length && !excludeRules.length ? <p className="audience-row-status">This search uses trade, places, and the other filters below.</p> : null}
              </div>
        ) : (
          <div className="audience-website-opportunity" role="group" aria-labelledby="audience-status-title">
            <div className="audience-opportunity-options">
              {enabledServices.map((service) => <label key={service.key}><input checked={services.includes(service.key)} type="checkbox" value={service.key} onChange={() => setServices(toggleValue(services, service.key))} /><span>{opportunityLabel(service.key, service.label)}</span></label>)}
            </div>
          </div>
        )}
        </>}
    </section>
  );
  const draftFields = mode === "create" ? (
    <ProductSearchDraftFields intent={intent} onChange={changeDraftIntent} scope={<>
      {intent.trade || initialDraft?.trade ? <label className="field"><span>Trade</span>
        <select className="product-settings-input" value={intent.trade ?? ""} onChange={(event) =>
          changeDraftIntent({ ...intent, trade: event.target.value || null })}>
          <option value="">Any trade</option>
          {intent.trade && !businessTypes.some(({ label }) => label === intent.trade) ? (
            <option value={intent.trade}>{intent.trade}</option>
          ) : null}
          {businessTypes.map(({ id, label }) => <option key={id} value={label}>{label}</option>)}
        </select>
      </label> : null}
      {intent.places.length ? <dl className="audience-draft-targeting">
        <div><dt>Places</dt><dd>{intent.places.join(", ")}</dd></div>
      </dl> : null}
    </>}>
      {hasSignalFilters || showDraftFilters || showLocalSearch ? signalSection : null}
    </ProductSearchDraftFields>
  ) : null;

  return <section className="audience-setup-screen audience-compact-screen">
    <form className="audience-compact-form audience-product-search" onSubmit={(event) => { event.preventDefault(); void submit(); }}
      onChangeCapture={() => { skipAutoApply.current = true; }}>
      {generationError ? <div className="audience-criteria-retry">
        <p className="audience-row-error" role="alert">Couldn’t load search criteria.</p>
        <button className="secondary" type="button" onClick={() => {
          setRetryGeneration(true);
          setGeneration(undefined);
          setGenerationError(false);
        }}>Try again</button>
      </div> : null}
      {preparingCriteria ? <p className="audience-row-status" role="status">
        <LoaderCircle className="sl-spin" size={14} /> Preparing search criteria…
      </p> : <div className="audience-compact-card">
        {draftFields}
        {showLocalSearch ? <>
        {mode === "create" ? <header className="audience-compact-section audience-source-setup-heading">
          <h2 ref={localSetupHeading} tabIndex={-1}>Local listings setup</h2>
        </header> : null}
        {!profileTrade ? <section className="audience-compact-section" aria-labelledby="audience-trade-title">
          <header className="audience-section-heading"><h2 id="audience-trade-title">Business type</h2></header>
          {!nicheId && intent.trade ? <p className="audience-row-status">Suggested business type · {intent.trade}</p> : null}
          <div className="audience-compact-field">
            <div className="audience-trade-chips" role="group" aria-label="Trade">
              {visibleBusinessTypes.map((businessType) => <div className={`audience-trade-chip${nicheId === businessType.id ? " is-selected" : ""}`} key={businessType.id}><button aria-pressed={nicheId === businessType.id} className="audience-trade-select" disabled={tradeActionBusy === businessType.id} type="button" onClick={() => { skipAutoApply.current = true; setNicheId(businessType.id); }}>{nicheId === businessType.id ? <Check size={13} /> : null}{shortTradeLabel(businessType.label)}</button><button aria-label={`Hide ${shortTradeLabel(businessType.label)} from my trades`} className="audience-trade-hide" disabled={Boolean(tradeActionBusy)} title="Hide from my trades" type="button" onClick={() => void hideTrade(businessType.id, businessType.label)}>{tradeActionBusy === businessType.id ? <LoaderCircle className="sl-spin" size={12} /> : <X size={12} />}</button></div>)}
              {hasMoreTrades ? (
                <button type="button" className="audience-more-trades" aria-expanded={moreTradesOpen}
                  onClick={() => setMoreTradesOpen((open) => !open)}>{moreTradesOpen ? "Fewer trades" : "More trades"}</button>
              ) : null}
              {tradeAddOpen ? <div className="audience-trade-add-inline"><input aria-label="New trade name" autoFocus placeholder="Add a trade" size={Math.max(10, Math.min(22, newTrade.length + 2))} value={newTrade} onChange={(event) => setNewTrade(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void addTrade(); } if (event.key === "Escape") { setTradeAddOpen(false); setNewTrade(""); } }} /><button aria-label="Add trade" disabled={!newTrade.trim() || Boolean(tradeActionBusy)} type="button" onClick={() => void addTrade()}>{tradeActionBusy === "add" ? <LoaderCircle className="sl-spin" size={13} /> : <Check size={13} />}</button><button aria-label="Cancel adding trade" disabled={Boolean(tradeActionBusy)} type="button" onClick={() => { setTradeAddOpen(false); setNewTrade(""); }}><X size={13} /></button></div> : <button aria-label="Add trade" className="audience-trade-add" title="Add trade" type="button" onClick={() => { setTradeAddOpen(true); setTradeActionError(""); }}><Plus size={15} /></button>}
            </div>
            {tradeActionError ? <p className="audience-row-error">{tradeActionError}</p> : null}
            {!profileOptions && !optionsError ? <p className="audience-row-status"><LoaderCircle className="sl-spin" size={14} />Loading trades</p> : null}
            {profileOptions && !visibleBusinessTypes.length ? <p className="audience-empty-options">No trades available.</p> : null}
            {optionsError ? <p className="audience-row-error">Trades are unavailable.</p> : null}
          </div>
        </section> : null}

        <section className="audience-compact-section" aria-labelledby="audience-market-title">
          <header className="audience-section-heading"><h2 id="audience-market-title">Places</h2></header>
          {!selectedCities.length && intent.places.length ? <p className="audience-row-status">Suggested places · {intent.places.join(", ")}</p> : null}
          <div className="audience-compact-field audience-location-field audience-location-scope">
            <div className="audience-location-controls">
              <label><span>Country</span><select value={countryCode} onChange={(event) => void loadLocationScope(event.target.value, "")}>
                {mode === "edit" && countryCode === "MX" ? <option value="MX" hidden>Mexico</option> : null}
                {countries.map((country) => <option key={country.code} value={country.code}>{country.name}</option>)}
              </select></label>
              <label><span>Province or state</span><select value={regionCode} onChange={(event) => void loadLocationScope(countryCode, event.target.value)}>
                <option value="">All {countryCode === "CA" ? "provinces and territories" : countryCode === "US" ? "states" : "regions"}</option>
                {regions.map((region) => <option key={region.code} value={region.code}>{region.name}</option>)}
              </select></label>
              <div className="audience-city-toolbar">
                {selectedCityIds.length < MAX_SELECTED_CITIES || cityQuery ? <label className="audience-city-search"><Search aria-hidden="true" size={14} /><input aria-label="Search cities to add" placeholder="Search cities to add" type="search" value={cityQuery} onChange={(event) => setCityQuery(event.target.value)} /></label> : null}
                <strong>{selectedCities.length} selected</strong>
                {selectedCities.length ? <button type="button" onClick={() => setSelectedCityIds([])}>Clear</button> : null}
              </div>
            </div>
            {selectedCities.length ? <div className="audience-selected-cities" aria-label="Selected cities">
              {selectedCities.map((city) => <button aria-label={`Remove ${city.name}`} key={city.id} title={`Remove ${city.name}`} type="button" onClick={() => toggleCity(city)}><span>{city.name}</span><X size={12} /></button>)}
            </div> : null}
            {citiesBusy ? <p className="audience-row-status"><LoaderCircle className="sl-spin" size={14} />Loading cities</p> : null}
            {!citiesBusy && cityQuery.trim() && selectedCityIds.length < MAX_SELECTED_CITIES ? <div className="audience-city-results" aria-label="City search results">
              {citySearchResults.map((city) => <button key={city.id} type="button" onClick={() => { toggleCity(city); setCityQuery(""); }}><span><strong>{city.name}</strong>{city.region_name ? <small>{city.region_name}</small> : null}</span><Plus aria-hidden="true" size={14} /></button>)}
              {!citySearchResults.length ? <p className="audience-empty-options">No additional cities match “{cityQuery}”.</p> : null}
            </div> : null}
            {!citiesBusy && cityQuery.trim() && selectedCityIds.length >= MAX_SELECTED_CITIES ? <p className="audience-city-limit">Remove a selected city before adding another.</p> : null}
          </div>
        </section>

        {mode !== "create" ? signalSection : null}

        <details className="audience-search-filters">
          <summary>{mode === "create" ? "Listing filters for this run" : "Filters"}</summary>
          <div className="audience-compact-section audience-bottom-criteria">
          <section className="audience-inline-criteria" aria-labelledby="audience-customer-title">
            <header className="audience-section-heading"><h2 id="audience-customer-title">Customer type</h2></header>
            <div className="audience-customer-kind" role="group" aria-labelledby="audience-customer-title">
              <div className="audience-customer-options">
                {(["residential", "commercial"] as const).map((value) => <label key={value}><input checked={customerKinds.includes(value)} type="checkbox" value={value} onChange={() => setCustomerKinds(toggleValue(customerKinds, value))} /><span>{value[0].toUpperCase() + value.slice(1)}</span></label>)}
              </div>
            </div>
          </section>
          <section className="audience-inline-criteria" aria-labelledby="audience-rating-title">
            <header className="audience-section-heading"><h2 id="audience-rating-title">Rating</h2></header>
            <DualRangeFilter label="Rating" hideLabel min={MIN_GOOGLE_RATING} max={MAX_GOOGLE_RATING} step={0.1} minimum={Number(minGoogleRating)} maximum={Number(maxGoogleRating)} format={(value) => value.toFixed(1)} onMinimumChange={(value) => setMinGoogleRating(String(value))} onMaximumChange={(value) => setMaxGoogleRating(String(value))} />
          </section>
          <section className="audience-inline-criteria" aria-labelledby="audience-reviews-title">
            <header className="audience-section-heading"><h2 id="audience-reviews-title">Reviews</h2></header>
            <DualRangeFilter label="Reviews" hideLabel min={MIN_GOOGLE_REVIEWS} max={MAX_GOOGLE_REVIEWS} step={1} minimum={Number(minReviewCount)} maximum={Number(maxReviewCount)} format={(value) => value === MAX_GOOGLE_REVIEWS ? `${value}+` : String(value)} onMinimumChange={(value) => setMinReviewCount(String(value))} onMaximumChange={(value) => setMaxReviewCount(String(value))} />
          </section>
          </div>
        </details>

        <section className="audience-advanced-section audience-compact-advanced">
          <button aria-expanded={advancedOpen} className="audience-advanced-toggle" type="button" onClick={() => setAdvancedOpen((open) => !open)}><span><strong>Advanced</strong><small>Folder, batch size, automatic refill, and exclusions</small></span><ChevronDown className={advancedOpen ? "is-open" : ""} size={17} /></button>
          {advancedOpen ? <div className="audience-advanced-fields audience-compact-advanced-fields"><label className="audience-field"><span>Folder</span><select className="audience-input" value={folderId} onChange={(event) => setFolderId(event.target.value)}><option value="">Automatic by trade</option>{productFolders.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}</select></label><label className="audience-field"><span>First batch</span><select className="audience-input" value={batchSize} onChange={(event) => setBatchSize(Number(event.target.value))}>{(profileOptions?.batch_size_presets || [15, 25, 40]).map((value) => <option key={value} value={value}>{value} leads</option>)}</select></label><label className="audience-field"><span>Refill</span><select className="audience-input" value={refillPolicy} onChange={(event) => setRefillPolicy(event.target.value as Territory["refill_policy"])}><option value="when_depleted">When depleted</option><option value="manual">Manual</option><option value="weekly">Weekly</option><option value="biweekly">Every two weeks</option><option value="monthly">Monthly</option></select></label><p>Always excludes closed businesses and directories.</p></div> : null}
        </section>
        </> : null}
      </div>}

      {showLocalSearch ? <details className="audience-quick-search-disclosure">
        <summary>{mode === "create" ? "Fill local listings setup from text" : "Fill filters from text"}</summary>
        <div className="audience-quick-search">
        <label className="audience-quick-search-input">
          <Search size={16} aria-hidden="true" />
          <input aria-label="Describe your search" value={searchText} maxLength={250}
            placeholder={mode === "create" ? "e.g. Plumbers in Toronto" : "Describe the businesses you want to find"}
            onChange={(event) => { setSearchText(event.target.value); setSearchFeedback(""); }}
            onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); fillSearch(); } }} />
        </label>
        <button className="secondary" type="button" disabled={!searchText.trim() || citiesBusy}
          onClick={fillSearch}>Fill filters</button>
        {searchFeedback ? <p role="status">{searchFeedback}</p> : null}
        </div>
      </details> : null}
      {mode === "create" && defaultsStatus !== "idle" ? <p className="audience-defaults-status" role="status">
        {defaultsStatus === "saving" ? "Saving product criteria…" :
          defaultsStatus === "error" ? "Product criteria could not be saved." : "Product criteria saved"}
      </p> : null}

      {searchFailed ? <p className="audience-row-error" role="alert">Couldn’t run the search. Try again.</p> : null}

      <footer className="audience-compact-footer">
        {showLocalSearch ? (
          <label className="audience-footer-name"><span>Search name</span><input aria-label="Search name" placeholder={generatedName || "Generated after you choose who, where, and why"} type="text" value={name} onChange={(event) => setName(event.target.value)} /><small>{name.trim() ? "Custom name" : "Auto-generated · editable"}</small></label>
        ) : (
          <p className="audience-footer-source" id="audience-source-status" aria-live="polite">
            {preparingCriteria ? "Preparing search criteria." : intent.source === "needs_source"
              ? "The required data source is unavailable."
              : hasUnsupported ? "A data source is required for the criteria above before this search can run."
                : "Choose a data source to run the search."}
          </p>
        )}
        <div className="audience-footer-submit">
          {showLocalSearch && formHint ? <p aria-live="polite">{formHint}</p> : null}
          <div>
            {editing ? <button className="secondary" type="button" onClick={() => setEditing(false)}>Cancel</button> : null}
            <button className="runbtn audience-create-button" disabled={!valid || saving} type="submit"
              aria-describedby={!showLocalSearch ? "audience-source-status" : undefined}>
              {saving ? <LoaderCircle className="sl-spin" size={15} /> : null}
              <span>{searchAction}</span>
              {!saving ? <ArrowRight size={15} /> : null}
            </button>
          </div>
        </div>
      </footer>
    </form>
  </section>;
}

function normalizeDraftLabel(value: string) {
  return value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim().toLowerCase();
}

function matchDraftCities(cities: LocationCity[], ids: string[], names: string[]) {
  const selected = new Set(ids);
  for (const name of names) {
    const value = normalizeDraftLabel(name);
    const matches = cities.filter((city) => [city.name, city.label].some((label) => normalizeDraftLabel(label) === value));
    if (matches.length === 1) selected.add(matches[0].id);
  }
  return cities.filter((city) => selected.has(city.id)).slice(0, MAX_SELECTED_CITIES).map((city) => city.id);
}

function previousSearchDefaults(search: Territory, defaultWorkflow?: AttributeLeadWorkflow | null): ProductSearchDraft {
  const locations = search.locations ?? [];
  const country = (locations[0]?.country_code || search.country_code)?.toUpperCase();
  const firstRegion = locations[0]?.region_code ?? "";
  const context = search.search_contract?.draft_context;
  const services = (search.service_keys ?? []).filter((key) => VISIBLE_OPPORTUNITY_KEYS.has(key));
  return {
    schema_version: 1,
    source: "local_businesses",
    source_label: context?.source_label ?? null,
    target: context?.target ?? "",
    trade: search.niche_label ?? null,
    places: locations.length ? locations.map(({ label, city }) => label || city).slice(0, MAX_SELECTED_CITIES)
      : [search.place_label, search.city].filter((place): place is string => Boolean(place)),
    country_code: country === "US" || country === "MX" ? country : "CA",
    unavailable: context?.unavailable ?? [],
    niche_id: search.niche_id,
    region_code: locations.every(({ region_code }) => region_code === firstRegion) ? firstRegion : "",
    city_ids: (locations.length ? locations.map(({ id, external_id }) => external_id || id)
      : [search.place_external_id].filter((id): id is string => Boolean(id))).slice(0, MAX_SELECTED_CITIES),
    website_services: services,
    workflow: search.search_contract?.attribute_workflow ?? (services.length ? null : defaultWorkflow ?? null),
    customer_kind: search.customer_kind,
    min_google_rating: search.min_google_rating ?? null,
    max_google_rating: search.max_google_rating ?? null,
    min_review_count: search.min_review_count ?? null,
    max_review_count: search.max_review_count ?? null,
    batch_size: search.batch_size,
    refill_policy: search.refill_policy,
  };
}

function searchDefaultsKey(draft: ProductSearchDraft) {
  return JSON.stringify(draft, (_, value) => value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right))) : value);
}

function useSearchDefaultsAutosave(
  productId: string, draft: string, saved: ProductSearchDraft | null | undefined,
  saveProduct: ReturnType<typeof useAppData>["autoSaveProduct"],
) {
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const latest = useRef({ draft, saved, saveProduct });
  latest.current = { draft, saved, saveProduct };
  const requested = useRef<{ draft: string; request: Promise<void> }>();
  const save = useCallback((snapshot: string) => {
    if (!productId || !snapshot) return;
    if (requested.current?.draft === snapshot) return requested.current.request;
    const values: ProductSearchDraft = JSON.parse(snapshot);
    if (!requested.current && latest.current.saved && searchDefaultsKey(latest.current.saved) === searchDefaultsKey(values)) return;
    setStatus("saving");
    const request = latest.current.saveProduct(productId, { search_draft: values, search_signal_defaults: values.workflow })
      .then(() => {
        if (requested.current?.request === request) setStatus("saved");
      }, () => {
        if (requested.current?.request === request) {
          requested.current = undefined;
          setStatus("error");
        }
      });
    requested.current = { draft: snapshot, request };
    return request;
  }, [productId]);

  useEffect(() => {
    if (!draft) return;
    const timer = window.setTimeout(() => void save(draft), 400);
    return () => window.clearTimeout(timer);
  }, [draft, save]);

  useEffect(() => () => { void save(latest.current.draft); }, [save]);
  return [status, save] as const;
}

function validSignalRule(rule: LeadMatchRule, catalog: LeadMatchAttribute[]) {
  const attribute = catalog.find(({ key }) => key === rule.attribute);
  if (!attribute) return false;
  if (rule.operator === "present") return true;
  if (attribute.value_type === "number") return typeof rule.value === "number" && Number.isFinite(rule.value);
  if (rule.operator !== "equals") return false;
  return attribute.value_type === "boolean" ? typeof rule.value === "boolean"
    : typeof rule.value === "string" && Boolean(rule.value.trim());
}

function DualRangeFilter({
  label,
  hideLabel = false,
  min,
  max,
  step,
  minimum,
  maximum,
  format,
  onMinimumChange,
  onMaximumChange,
}: {
  label: string;
  hideLabel?: boolean;
  min: number;
  max: number;
  step: number;
  minimum: number;
  maximum: number;
  format: (value: number) => string;
  onMinimumChange: (value: number) => void;
  onMaximumChange: (value: number) => void;
}) {
  const span = max - min;
  const start = ((minimum - min) / span) * 100;
  const end = ((maximum - min) / span) * 100;
  const style = {
    "--range-start": `${start}%`,
    "--range-end": `${end}%`,
  } as CSSProperties;
  return <label className="audience-range-filter">
    <span className={`audience-range-heading${hideLabel ? " is-values-only" : ""}`}>{!hideLabel ? <span><i aria-hidden="true">G</i>{label}</span> : null}<span className="audience-range-values"><output>{format(minimum)}</output><small>to</small><output>{format(maximum)}</output></span></span>
    <span className="audience-dual-range" style={style}>
      <span aria-hidden="true" className="audience-dual-range-track" />
      <input aria-label={`Minimum Google ${label.toLowerCase()}`} className="is-minimum" max={max} min={min} step={step} type="range" value={minimum} onChange={(event) => onMinimumChange(Math.min(Number(event.target.value), maximum))} />
      <input aria-label={`Maximum Google ${label.toLowerCase()}`} className="is-maximum" max={max} min={min} step={step} type="range" value={maximum} onChange={(event) => onMaximumChange(Math.max(Number(event.target.value), minimum))} />
    </span>
  </label>;
}

function autoName(nicheLabel: string | undefined, cities: LocationCity[], services: string[], serviceOptions: ProfileOptions["services"]) { const selected = serviceOptions.filter((service) => services.includes(service.key)); const opportunity = selected.length > 1 ? "Website opportunities" : selected[0] ? opportunityLabel(selected[0].key, selected[0].label) : null; const location = cities.length === 1 ? cities[0].name : cities.length > 1 ? `${cities.length} cities` : null; return [nicheLabel && location ? `${shortTradeLabel(nicheLabel)} in ${location}` : nicheLabel ? shortTradeLabel(nicheLabel) : null, opportunity].filter(Boolean).join(" · "); }
function opportunityLabel(key: string, fallback: string) { if (key === "website_availability") return "No website"; if (key === "website_upgrade") return "Website needs improvement"; return fallback; }
function shortTradeLabel(label: string) {
  const shortened = label
    .replace(/^home[ -]services?\s+/i, "")
    .replace(/\s+(businesses|companies|contractors|services)$/i, "")
    .trim() || label;
  return shortened.replace(/\bhvac\b/gi, "HVAC");
}
function toggleValue<T extends string>(values: T[], value: T): T[] { return values.includes(value) ? values.filter((item) => item !== value) : [...values, value]; }
function getFormHint(nicheId: string, cityCount: number, customerKindCount: number, hasQualification: boolean, ratingRangeValid: boolean, reviewRangeValid: boolean) {
  if (!nicheId) return "Choose a business type.";
  if (!cityCount) return "Select at least one city.";
  if (cityCount > MAX_SELECTED_CITIES) return `Choose no more than ${MAX_SELECTED_CITIES} cities.`;
  if (!customerKindCount) return "Choose at least one customer type.";
  if (!hasQualification) return "Complete the signal filters.";
  if (!ratingRangeValid) return "Minimum rating cannot exceed maximum rating.";
  if (!reviewRangeValid) return "Minimum reviews cannot exceed maximum reviews.";
  return "";
}
function boundedMinimum(value: string, lowerBound: number): number | null { const parsed = Number(value); return Number.isFinite(parsed) && parsed > lowerBound ? parsed : null; }
function boundedMaximum(value: string, upperBound: number): number | null { const parsed = Number(value); return Number.isFinite(parsed) && parsed < upperBound ? parsed : null; }
function optionalNumberInput(value: number | null | undefined, fallback: number): string { return String(value == null ? fallback : value); }
function profileLocationSummary(profile: Territory) { const locations = profile.locations || []; if (locations.length === 1) return locations[0].label || locations[0].city; if (locations.length > 1) return `${locations.length} cities`; return `${profile.place_label || profile.city} · ${profile.radius_km} km`; }
function batchStateLabel(state?: string) { if (state === "scoring") return "Building"; if (state === "retrying") return "Retrying"; if (state === "ready") return "Ready"; if (state === "partial") return "Partial"; if (state === "empty") return "No matches"; if (state === "failed") return "Needs attention"; return "Set up"; }
function batchStateCopy(batch: ReturnType<typeof useAppData>["profileBatch"]) { if (!batch) return "No lead batch has been generated for this saved search yet."; const progress = batch.location_count && batch.location_count > 1 ? ` ${batch.locations_completed || 0} of ${batch.location_count} cities completed.` : ""; if (["scoring", "retrying"].includes(batch.state)) return `ScoutLead is collecting and evaluating businesses. You can leave this page.${progress}`; if (["ready", "partial"].includes(batch.state)) return `${batch.remaining_count} leads remain for review.${progress}`; if (batch.state === "failed") return `The latest batch could not be completed.${progress}`; return "No indexed businesses matched this search."; }
