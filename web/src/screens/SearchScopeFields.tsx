import { useEffect, useState } from "react";
import { useAppData } from "../state/app-data";
import type { LocationCity, LocationRegion, SearchScope, SearchScopeAnswers, SearchScopeSelection } from "../types/domain";

export function suggestedSearchCountry(geography: string | null | undefined): "CA" | "US" | null {
  if (/\bcanada\b/i.test(geography ?? "")) return "CA";
  if (/\b(united states|usa)\b/i.test(geography ?? "")) return "US";
  const country = new Intl.Locale(navigator.language).region;
  return country === "CA" || country === "US" ? country : null;
}

export function SearchScopeFields({ scope, value, geography, answers, disabled, onChange, onGeography, onAnswer }: {
  scope: SearchScope;
  value: SearchScopeSelection;
  geography: string;
  answers: SearchScopeAnswers;
  disabled: boolean;
  onChange: (next: SearchScopeSelection) => void;
  onGeography: (next: string) => void;
  onAnswer: (field: keyof SearchScopeAnswers, next: string) => void;
}) {
  const { territoryApi } = useAppData();
  const [catalog, setCatalog] = useState<{ country: string; cities: LocationCity[] }>();
  const [regions, setRegions] = useState<{ country: string; options: LocationRegion[] }>();
  const [cityQuery, setCityQuery] = useState("");
  const [cityError, setCityError] = useState("");
  const country = value.country_code;
  const regionMarket = scope.market_kind === "region";

  useEffect(() => {
    if (!scope.show_market || !country || (regionMarket ? regions?.country : catalog?.country) === country) return;
    let active = true;
    const request = regionMarket
      ? territoryApi.listLocationRegions(country).then((options) => { if (active) setRegions({ country, options }); })
      : territoryApi.listLocationCities(country).then((cities) => { if (active) setCatalog({ country, cities }); });
    void request.catch(
      () => { if (active) setCityError("Couldn’t load market suggestions. You can enter a city or region below."); },
    );
    return () => { active = false; };
  }, [catalog?.country, country, regionMarket, regions?.country, scope.show_market, territoryApi]);

  const cities = !regionMarket && catalog?.country === country ? catalog.cities : [];
  const regionOptions = regions?.country === country ? regions.options : [];
  const countryName = country === "CA" ? "Canada" : "United States";
  const question = scope.questions?.find(({ field }) => field === "market");
  const audienceQuestion = scope.questions?.find(({ field }) => field === "audience");
  const offerQuestion = scope.questions?.find(({ field }) => field === "offer");
  const chosen = cities.filter(({ id }) => value.city_ids.includes(id));
  const query = cityQuery.trim().toLowerCase();
  const suggested = cities.filter(({ id, label }) => !value.city_ids.includes(id) && label.toLowerCase().includes(query))
    .slice(0, 6);
  const toggle = (field: "offer_ids" | "audience_ids" | "city_ids", id: string) => {
    const ids = value[field];
    onChange({ ...value, [field]: ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id] });
    if (field === "city_ids") {
      setCityQuery("");
      onGeography("");
    }
  };

  return <div className="search-scope-fields">
    {scope.questions?.map(({ field, question }) => field !== "market" &&
      !(field === "offer" && scope.offers.length) && !(field === "audience" && scope.audiences.length) ? <label className="field" key={field}>
      <span>{question}</span>
      <input maxLength={300} value={answers[field] ?? ""} disabled={disabled}
        onChange={(event) => onAnswer(field, event.target.value)} />
    </label> : null)}
    {scope.offers.length ? <fieldset disabled={disabled}>
      <legend>What you offer</legend>
      {offerQuestion ? <p>{offerQuestion.question}</p> : null}
      <div className="search-scope-options">
        {scope.offers.map(({ id, label, evidence }) => <label className="search-scope-offer" key={id}>
          <span className="search-scope-chip">
            <input type="checkbox" checked={value.offer_ids.includes(id)} onChange={() => toggle("offer_ids", id)} />
            <span>{label}</span>
          </span>
          {evidence ? <small>{evidence}</small> : null}
        </label>)}
      </div>
    </fieldset> : null}
    {scope.audiences.length ? <fieldset disabled={disabled}>
      <legend>Who to look for</legend>
      {audienceQuestion ? <p>{audienceQuestion.question}</p> : null}
      <div className="search-scope-options">
        {scope.audiences.map(({ id, label }) => <label className="search-scope-chip" key={id}>
          <input type="checkbox" checked={value.audience_ids.includes(id)} onChange={() => toggle("audience_ids", id)} />
          <span>{label}</span>
        </label>)}
      </div>
    </fieldset> : null}
    {scope.show_market ? <fieldset disabled={disabled}>
      <legend>Where to search</legend>
      {question ? <p>{question.question}</p> : null}
      <div className="search-scope-market">
        <label className="field"><span>Country</span>
          <select value={country ?? ""} onChange={(event) => {
            setCityQuery("");
            setCityError("");
            onChange({ ...value, country_code: (event.target.value || null) as SearchScopeSelection["country_code"], city_ids: [] });
            onGeography("");
          }}>
            <option value="">Choose a country</option>
            <option value="CA">Canada</option>
            <option value="US">United States</option>
          </select>
        </label>
        {regionMarket && regionOptions.length ? <label className="field"><span>Province or state</span>
          <select value={regionOptions.find(({ name }) => geography === name || geography === `${name}, ${countryName}`)?.code ?? ""}
            onChange={(event) => {
              const region = regionOptions.find(({ code }) => code === event.target.value);
              onChange({ ...value, city_ids: [] });
              onGeography(region ? `${region.name}, ${countryName}` : "");
            }}>
            <option value="">Choose a province or state</option>
            {regionOptions.map(({ code, name }) => <option key={code} value={code}>{name}</option>)}
          </select>
        </label> : null}
        {country && !regionMarket ? <label className="field"><span>Find a city</span>
          <input type="search" placeholder="Search cities" value={cityQuery}
            onChange={(event) => setCityQuery(event.target.value)} />
        </label> : null}
      </div>
      {cityError ? <small role="status">{cityError}</small> : null}
      {chosen.length || suggested.length ? <div className="search-scope-options">
        {[...chosen, ...suggested].map((city) => {
          const selected = value.city_ids.includes(city.id);
          return <label className="search-scope-chip" key={city.id} title={city.label}>
            <input type="checkbox" checked={selected} aria-label={city.label}
              disabled={!selected && value.city_ids.length >= 5} onChange={() => toggle("city_ids", city.id)} />
            <span>{query ? city.label : city.name}</span>
          </label>;
        })}
      </div> : null}
      {query && !suggested.length && catalog?.country === country ? <small>No additional matching cities.</small> : null}
      {value.city_ids.length >= 5 ? <small>Choose up to 5 cities.</small> : null}
      {!value.city_ids.length && (!regionMarket || !regionOptions.length) ? <label className="field"><span>City or region</span>
        <input maxLength={120} value={geography} placeholder="Enter a city or region"
          onChange={(event) => onGeography(event.target.value)} />
      </label> : null}
    </fieldset> : null}
    {scope.rating ? <fieldset disabled={disabled}>
      <legend>Google rating</legend>
      <p>{scope.rating.question}</p>
      <label className="field search-scope-rating">
        <span>{scope.rating.direction === "minimum" ? "Minimum rating" : "Maximum rating"}</span>
        <input type="number" min={0} max={5} step={0.1} placeholder="Any" value={value.rating ?? ""}
          onChange={(event) => onChange({
            ...value,
            rating: event.target.value === "" ? null : event.target.valueAsNumber,
            rating_direction: scope.rating?.direction ?? null,
          })} />
      </label>
    </fieldset> : null}
  </div>;
}
