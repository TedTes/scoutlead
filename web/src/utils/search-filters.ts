import type { LeadMatchAttribute, LeadMatchRule, LocationCity, ProfileOptions } from "../types/domain";

const tradeAliases: Record<string, string[]> = {
  plumbing: ["plumber", "plumbers"],
  electrical: ["electrician", "electricians"],
  roofing: ["roofer", "roofers"],
  cleaning: ["cleaners"],
  landscaping: ["landscapers"],
};

const signalAliases: Record<string, string[]> = {
  online_booking_present: ["online booking", "online scheduling"],
  click_to_call_present: ["tap to call", "click to call"],
  public_email_present: ["public email"],
  public_phone_present: ["public phone", "phone number"],
  google_review_count: ["google reviews", "reviews", "review count"],
  google_rating: ["google rating", "rating", "stars"],
};

const websitePhrases: Record<string, string[]> = {
  website_availability: ["no website", "without a website", "without website", "missing website"],
  website_upgrade: ["website needs improvement", "website needs an upgrade", "outdated website", "weak website"],
};

const normalize = (value: string) => value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  .replace(/[^a-z0-9.]+/g, " ").trim();
const hasPhrase = (value: string, phrase: string) => ` ${value} `.includes(` ${normalize(phrase)} `);

function tradeNames({ label, key }: ProfileOptions["business_types"][number]) {
  return [label, key, `${label}s`, ...(tradeAliases[key.replace(/^home_service_/, "")] ?? [])];
}

export function matchSearchTrade(value: string, trades: ProfileOptions["business_types"]) {
  const text = normalize(value).replace(/\.$/, "");
  const matches = trades.filter((trade) => tradeNames(trade).some((name) => normalize(name) === text));
  return matches.length === 1 ? matches[0] : undefined;
}

export function parseSearchFilters(
  query: string,
  trades: ProfileOptions["business_types"],
  cities: LocationCity[],
  attributes: LeadMatchAttribute[],
  services: ProfileOptions["services"],
) {
  const text = normalize(query).replace(/\.$/, "");
  const trade = [...trades].sort((left, right) => right.label.length - left.label.length)
    .find((entry) => tradeNames(entry).some((name) => hasPhrase(text, name)));
  const cityMatches = cities.filter(({ name }) => hasPhrase(text, name));
  const selectedCities = cityMatches.filter((city) => !cityMatches.some((other) =>
    city.id !== other.id && other.name.length > city.name.length && hasPhrase(normalize(other.name), city.name)));
  const serviceKeys = services.filter(({ key, label }) => [label, ...(websitePhrases[key] ?? [])]
    .some((phrase) => hasPhrase(text, phrase))).map(({ key }) => key);
  const rules: LeadMatchRule[] = [];

  for (const { key, label, value_type: type } of attributes) {
    const phrases = [label, ...(signalAliases[key] ?? [])].map(normalize);
    const phrase = phrases.find((candidate) => candidate && hasPhrase(text, candidate));
    if (!phrase) continue;
    const escaped = phrase.replace(/[.*+?^\$(){}|[\]\\]/g, "\\$&");
    const rule: LeadMatchRule = { attribute: key, operator: "present", value: null, providers: [] };
    if (type === "boolean") {
      const missing = new RegExp(`\\b(?:no|without|missing) (?:a |any )?${escaped}\\b`).test(text);
      rule.operator = "equals";
      rule.value = !missing;
    } else if (type === "number") {
      const amount = text.match(new RegExp(`\\b(at least|at most|exactly) (\\d+(?:\\.\\d+)?) ${escaped}\\b`));
      if (amount) {
        rule.operator = amount[1] === "at least" ? "at_least" : amount[1] === "at most" ? "at_most" : "equals";
        rule.value = Number(amount[2]);
      }
    }
    rules.push(rule);
  }

  return { trade, cities: selectedCities.slice(0, 5), serviceKeys, rules: rules.slice(0, 12) };
}
