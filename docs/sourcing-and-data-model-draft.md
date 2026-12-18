# Lead sourcing and data model: draft for discussion

Status: draft, not agreed. Nothing here is built yet.
Based on: the code (`agent/source_providers`, `agent/business_index`, `agent/search_specs`) and read-only queries of the dev and production databases on 2026-12-17.

---

## 1. What the data shows today (production)

| Area | Finding |
|---|---|
| Size | 9,043 businesses · 152,653 facts · 25,085 raw source results · 9,480 contacts · 1,453 leads |
| Categories | 40 categories; "home service plumbing" is 54% of businesses. Names are inconsistent, e.g. "home service painting providers", "painting providers", "independent painting contractors", and a search query ("residential painting contractors in scarborough on") stored as a category |
| Type and size facts | Chain 6, franchise 5, directory 0, agency 0 out of 9,043. Customer kind unknown for 96%. Embeddings for 9% |
| Freshness | 45% of facts are past their expiry (69,198 of 152,653) |
| Evidence | Almost every fact has a source URL and evidence |
| Google content stored | **75,439 fact rows from Google Places** and **7,491 raw Google payloads** in `source_items` (see section 2) |
| Contacts | 11% have an email; 66 have a name; 9 emails verified valid |

### Why sources get rejected

| Source | Main reason | Count |
|---|---|---|
| Google Places | "Independent source fields conflict with the requested trade" | 628 |
| OpenStreetMap | Same: type conflict | 386 |
| OpenStreetMap | No URL | 107 |
| Web search | Directory, list or review page (Yelp, Bark, "5 best…") | 20 |
| Web search | Job pages; software or vendor pages; social posts | 11 / 7 / 6 |

Many more are parked as "needs review" ("Publication policy returned staged": 1,111; "query is not independent evidence of the trade": 224).

**Takeaways:**
1. The type check already rejects a lot. **Business type is the main precision problem** at the source stage.
2. Web search has **not** failed outright. It works as built: it returns pages, and most pages are directories, jobs or vendors. It needs a "page → official business site" step, plus queries shaped to find business sites.

### What dismissed leads look like
(These come from experiment products, so treat the patterns as hints, not benchmarks.)

| Lead source | Leads | Dismissed |
|---|---|---|
| Google Places | 646 | **18%** |
| Website presence check | 420 | **78%** |
| Company website seed | 178 | 45% |
| OpenStreetMap | 78 | 67% |

- By category, dismissal ranges from about 1% (painting) to 86–100% (plumbing, dentists, law firms, insurance). The rate is driven by **which product the lead was for**, not by data quality alone.
- Leads with an email were dismissed less (30%) than leads without (50%).
- Most dismissals happened in the weeks of Nov 16 – Nov 30, in bulk bursts (6–7 a minute). 596 of 598 have **no reason**.

---

## 2. Compliance assumption: Google Places

Working assumption, to confirm with counsel: Google Maps Platform terms allow storing **place IDs** indefinitely, but not caching other Places content (name, phone, rating, website, raw payload) beyond limited, temporary use.

Today the database holds **75k Google-sourced fact rows and 7.5k raw Google payloads**. Under that assumption, the target is:
- Keep the `place_id` only (as an external reference).
- Show Google details **live** when a user opens a lead, if needed (this costs one request per view).
- Get the facts we keep (identity, website, phone) from **storable** sources: the business's own website, OpenStreetMap (ODbL: attribution and share-alike apply), open data and registries.

---

## 3. Target structure

```
 Sources (adapters)  ──►  Observations  ──►  Entity resolution  ──►  Core  ──►  Product
 one per source            what each          same business?          businesses   matches → leads
 → one common shape        source returned    (domain, phone,         facts        decisions + reasons
                           + retention class   name + place)           contacts
                                                                        external refs
```

### 3.1 Adapters: one common output shape
Every source outputs **observations** in one shape:

```
Observation {
  source, external_id, kind: business | web_page | contact,
  name?, domain?, address?, phone?, location?,
  types[]   (source's own type labels, e.g. OSM tag, Google type)
  facts[]   (fact_type, value, evidence quote/url)
  url, raw?
  retention: storable | reference_only | user_owned
}
```
The adapters are the only source-specific code. Everything after them is shared.

### 3.2 Source roles
| Role | Sources | Output |
|---|---|---|
| Find local businesses | Google Places, OpenStreetMap, Apify map scrapers | Business observations |
| Find web businesses | Google Search, Tavily, Brave | **Web pages**, which then go through "page → official site → business" |
| Fill in facts | The business's own website, Apify page scrapers, open data | Fact observations for a known business |
| Verify | Email checkers, live Google lookup | A verification update |

### 3.3 Core tables

| Table | Holds | Change from today |
|---|---|---|
| `businesses` | Identity from storable sources | Stop copying Google fields here |
| `business_external_refs` (new) | (business, source, external_id) | New: holds `place_id`, OSM id, Apify item id |
| `business_types` (new) | (business, type, confidence, evidence) | Replaces the single `category_key` |
| `business_facts` (today's `business_attributes`) | One fact per row: source, evidence, observed_at, expires_at, **retention** | Add retention and fact-type link; expiry by fact type |
| `fact_types` (grows from `signal_definitions`) | Value type, extractors that can produce it, how long it stays valid | New role: decides what is "checkable" |
| `contacts` | Email/phone/name/role, source, verification, **compliance basis** | Add source and basis |
| `source_items` | Observations log | Keep raw only when storable |

### 3.4 Business types: an open hierarchy, not a trade list
- A type tree anchored to a standard classification (NAICS or similar), with **aliases**: OSM tags, Google types and free-text terms map onto a type.
- A business can have several types, each with a confidence and evidence (map tag, website services, registry code).
- A product's "Who" becomes types plus facts. The AI proposes the mapping; code stores it.

### 3.5 The product layer
- A lead links a product to a business, plus the product's own decisions, notes and outreach.
- Match results are computed from current facts, not frozen copies.
- Dismissals capture a **reason** (one tap). That's the main precision signal, and it stays private to the product.

---

## 4. How a search would run

1. **Plan:** from the search setup, decide what each role needs (discovery for "event venues in Toronto"; website reading for "has online ordering").
2. **Index first:** reuse known businesses with fresh enough facts. Go to sources only for what's missing.
3. **Fan out with budgets:** Google daily cap, Apify spend cap, Tavily credits, each per source.
4. **Normalize and resolve:** adapters → observations → merge duplicates into one business.
5. **Enrich candidates only:** fetch the facts the filters need, only for businesses that passed the type check.
6. **Match and save leads,** linked to their facts and sources.

---

## 5. Decisions needed

1. **Raw payloads:** keep raw data from storable sources for debugging and re-parsing, or only the extracted facts?
2. **Apify:** one configurable adapter driven by a mapping (today), or one adapter per actor?
3. **Conflicting facts:** newest wins, most-trusted source wins, or keep both?
4. **Sharing:** facts are shared across workspaces; user-imported data stays private (proposed).
5. **Google cleanup:** what to do with the 75k Google fact rows and 7.5k raw payloads already stored, once the assumption is confirmed.

## 6. Suggested order
1. Compliance: retention class on sources and facts; stop storing Google content beyond `place_id`; plan the cleanup of what's stored.
2. External references table, and identity backfilled from storable sources.
3. Fact-type catalog with expiry per fact type.
4. Business-type hierarchy with aliases; map today's 40 categories into it.
5. Website reading as the main storable fact source, with quotes as evidence.
6. Web search: "page → official site → business" step.
7. Dismissal reasons and per-product ranking.
