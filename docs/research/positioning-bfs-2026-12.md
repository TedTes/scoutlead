# ScoutLead positioning: broad pass (Dec 19, 2026)

> **Superseded in part.** This pass treated "tools already exist" as a reason to avoid a space, without checking whether those tools have customers or work well. Use it only as a map of what exists. Demand evidence is in [real-needs-2026-12.md](real-needs-2026-12.md).

Goal: a wide, shallow look across business types, sellers, signal families and existing alternatives, ending in positioning hypotheses and where to dig deeper. The one deep example so far is [dental-pilot-2026-12.md](dental-pilot-2026-12.md). Most sources found are vendor marketing; treat their claims as claims.

## 1. What already exists (the most important finding)

| Layer | Who | What it means for ScoutLead |
|---|---|---|
| Lists of businesses | Google Maps scrapers (Outscraper ~$3 per 1,000), Apify actors | **Commodity.** "Find dentists in Toronto" has no value on its own. |
| New business filings | Data Axle, ZoomInfo, many Apify feeds ($3–10 per 1,000, mostly US states) | **Commodity** in the US. |
| Contacts | Apollo, ZoomInfo, Hunter | Commodity; thin on small local businesses. |
| Hiring signals | Crunchbase, UserGems, Amplemarket, SignalsAPI | Crowded, but aimed at tech and mid-market companies. |
| Website-audit leads for web agencies | LeadBuckets, NIQIS, LeadWebia, WebbedLeads, Apify actors | **Crowded.** ScoutLead's original website-gap idea is already sold cheaply. |
| Website signals for anyone selling marketing to small businesses | Insites Lead Signals (200+ signals, plain-language filters, e.g. "WordPress with no booking widget") | Direct overlap with website-fact filtering. |
| Pre-opening restaurant leads | Preopening Restaurants Resource (covers Toronto), Restaurant Data Company, Datassential, Open Soon | Proves sellers **pay for timing** in one vertical ($70–$999 a month). |
| Do-it-yourself workflows | **Clay**: Google Maps listings, then an AI agent reads each website and recent reviews, then finds owner emails | Can build almost anything ScoutLead does, but costs $185–495 a month plus 5–15 credits per AI row, and the user must design the workflow and decide which signals mean need. |

**Conclusion:** data, single signals, and "an AI reads the website" are not defensible on their own. What's left is (a) the **judgement** of which evidence means need *for a given product*, done for the user and kept right with feedback; (b) **change over time**, which point-in-time tools don't track; and (c) local coverage outside the US data feeds.

## 2. Who pays and what they look for

| Seller | Trigger they value | Source of that trigger |
|---|---|---|
| Restaurant POS and restaurant tech | Pre-opening, ownership change, second location | Licences, permits, job posts, listings "opening soon" |
| Commercial insurance | New business, hiring (workers' comp), new location (property), vehicles; buys within ~30–90 days | Filings, licences, permits, job posts, leases |
| Commercial cleaning | Office move or new lease; new office or facilities manager hired; act within ~2 weeks | Lease news, job posts |
| Web and marketing agencies | Weak or stale site, no ads, no booking | Website (crowded market) |
| AI receptionist and answering | Missed calls; strongest in home services, medical, legal, real estate | Not directly observable; proxies: extended hours, phone-only booking, "couldn't get through" reviews |
| Booking or vertical software | No booking, or a competitor's widget | Website |
| Staffing, training, HR and payroll | Hiring, turnover, front-desk complaints | Job posts, reviews |
| Suppliers and equipment | Openings, renovations, expansions | Permits, licences |

**Pattern:** for most sellers the strongest triggers are **change events**: opening, moving, expanding, hiring, permits. Pain and neglect come second. Static fit ("is a dentist in Toronto") is the weakest and the most commoditized.

## 3. Signal families × business types

Strength of what's publicly observable: ● strong, ◐ some, ○ little.

| | Presence | Operations (hours, booking, delivery) | Change (open, move, hire, permit) | Pain (complaints) | Spend (ads, tools) | Software used | Regulatory (licences, inspections) | Neglect (stale) |
|---|---|---|---|---|---|---|---|---|
| Local services (clinics, salons, gyms) | ● | ● | ◐ | ● | ◐ | ● | ◐ | ● |
| Trades and home services | ● | ◐ | ◐ | ● | ◐ | ◐ | ◐ | ● |
| Food and hospitality | ● | ● | ● | ● | ◐ | ● | ● | ◐ |
| Independent retail | ● | ◐ | ◐ | ◐ | ◐ | ● | ○ | ◐ |
| Professional services | ◐ | ○ | ◐ | ○ | ◐ | ◐ | ◐ | ◐ |
| B2B small and mid-sized (manufacturing, wholesale) | ◐ | ○ | ◐ | ○ | ○ | ◐ | ◐ | ◐ |
| Online-first (e-commerce, agencies, software) | ◐ | ○ | ● (crowded) | ○ | ● (crowded) | ● (crowded) | ○ | ◐ |
| Institutions (schools, daycares, nonprofits) | ◐ | ◐ | ◐ | ○ | ○ | ◐ | ● | ◐ |
| New businesses (any) | ○ | ○ | ● | ○ | ○ | ○ | ● | ○ |

ScoutLead's sources fit the top rows: local services, trades and hospitality. Online-first and B2B companies are better served by existing tools.

**Access per family** (from the pilot and this pass):

| Family | Legitimate source | Status |
|---|---|---|
| Presence, operations | Google Places (capped), website crawl | Available |
| Software used, spend, neglect | Website crawl (tags, widgets, footer credit, sitemap dates) | **Fully owned**, free |
| Regulatory, openings | City open data: Toronto business licences and building permits are free, daily, with an API | Free; varies by city |
| Hiring | Job boards: Indeed off-limits; Adzuna and Job Bank untested | Open question |
| Pain | Google API gives 5 reviews per place; reading Maps breaks its terms | **Constrained** |
| Change over time | ScoutLead's own snapshots | Owned, but needs re-checking businesses on a schedule; the old background refresh was switched off because of its Google cost |

## 4. Positioning hypotheses

### H1. Change radar for people who sell to local businesses (strongest)
"Know when a business in your territory opens, moves, expands or starts hiring, with proof, before your competitors."
- **For:** change is the trigger most sellers value. Point-in-time tools (Clay, scrapers) don't track it. Sellers already pay for it in one vertical (pre-opening restaurants). Free, legitimate sources exist: licences, permits, new listings, website changes. ScoutLead already has an index to compare against.
- **Against:** needs re-checking on a schedule, which costs money, especially Google. Coverage varies by city. Niche data sellers exist for restaurants and US filings.

### H2. "Describe your product; get leads with proof" for sellers who can't run Clay
ScoutLead does the judgement (which evidence means need for this product), verifies it, shows the proof, and learns from dismiss reasons.
- **For:** Clay is costly and needs an operator. The receptionist example shows the judgement is the hard part, and ScoutLead already has product-to-search specs and dismiss-reason feedback.
- **Against:** Clay templates keep lowering the bar. Small sellers pay little and churn. "Any product" makes the buyer hard to name. A wrong judgement destroys trust fast.

### H3. Own one seller vertical deeply
For example, everything that sells to restaurants, or to clinics: combine that vertical's best signals.
- **For:** vertical data products already sell at $70–$999 a month. Messaging is clear.
- **Against:** narrower than "any product". Each vertical needs its own sources. Incumbents exist (restaurants especially).

### H4. Canada-first local coverage
- **For:** most filing and opening feeds are US state data. Toronto open data is rich and free. Pre-opening data recently expanded to Canada, which suggests demand.
- **Against:** smaller market. It's a geography, not a value proposition; best combined with H1.

### H5. Website-gap leads for web agencies (avoid as a position)
Crowded and cheap (LeadBuckets, NIQIS, LeadWebia, Insites). Keep website facts as a feature, not the pitch.

**Ranking:** H1 + H4 together ("change radar for sellers to local businesses, starting with Canadian cities"), with H2's judgement as how it works underneath. H3 is the fallback if H1 is too broad to sell.

## 5. Suggested deep dives (pick 1–2)

1. **Change radar feasibility, Toronto.** Which change events come from free sources (licences, permits, new Google listings, website changes)? How many a week? How far ahead of the existing paid feeds? What does re-checking cost?
2. **Seller validation.** Two seller types (e.g. commercial insurance brokers and restaurant or hospitality suppliers): what they use and pay today, and whether "change alerts with proof" beats it. Needs real seller conversations, not only reading.
3. **Clay head-to-head.** Can a non-technical seller get the same leads in Clay with a template, and at what time and cost?

## Sources

- Website-audit tools: [LeadBuckets](https://alternativeto.net/software/leadbuckets/about), [LeadWebia](https://www.capterra.com.au/software/1099857/LeadWebia), [Apify website audit leads](https://apify.com/jurassic_jove/website-audit-leads.md)
- Insites: [Lead Signals](https://insites.com/features/lead-signals/), [pricing](https://insites.com/pricing/)
- Clay: [local businesses with Google Maps](https://www.clay.com/claybooks/find-research-and-enrich-local-businesses-using-google-maps-and-clay), [local leads](https://www.clay.com/use-cases/local-leads), [pricing analysis](https://salesforge.ai/blog/clay-pricing), [AI pricing](https://university.clay.com/fr/docs/ai-pricing)
- Outscraper: [review](https://www.salesforge.ai/blog/outscraper-reviews)
- Hiring signals: [SyncGTM roundup](https://syncgtm.com/blog/hiring-signal-tools), [Crunchbase](https://about.crunchbase.com/blog/new-crunchbase-employment-signals)
- New business filings: [Data Axle](https://www.dataaxleusa.com/new-business-list), [Apify filings feed](https://apify.com/esco.api/new-business-filings)
- Pre-opening restaurants: [Canada expansion](https://restauranttechnologynews.com/2025/03/preopening-restaurants-resource-expands-coverage-to-track-new-restaurant-openings-in-canada/), [Starfleet](https://starfleetmedia.com/2026/05/05/why-restaurant-technology-solution-providers-need-to-get-in-before-opening-day/), [Datalane guide](https://www.datalane.com/guides/the-canonical-guide-to-selling-to-restaurants), [SPOTIO POS playbook](https://spotio.com/blog/selling-pos-systems/)
- Insurance triggers: [Kokoquest](https://kokoquest.com/resources/b2b-services/commercial-insurance-lead-generation), [timing playbook](https://fundraiseinsider.com/blog/grow-insurance-agency/)
- Cleaning: [Kokoquest](https://kokoquest.com/resources/facility-services/commercial-cleaning-leads), [Jobber](https://www.getjobber.com/academy/cleaning/how-to-find-commercial-cleaning-contracts)
- AI receptionist fit: [Vendasta](https://www.vendasta.com/blog/ai-receptionist/), [RingCentral](https://www.ringcentral.com/us/en/blog/ai-receptionist-for-small-business/)
- Toronto open data: [portal](https://open.toronto.ca/), [business licences listing](https://opengovca.com/toronto-business?postal=M5V)
- Google reviews limit: [Google forum](https://discuss.google.dev/t/place-api-new/165003), [Places update blog](https://mapsplatform.google.com/resources/blog/help-users-discover-more-new-places-api-updates/)
