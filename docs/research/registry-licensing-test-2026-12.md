# Registry and licensing sources test (2026-12-19)

Follow-up to [owner-contact-test-2026-12.md](owner-contact-test-2026-12.md).

**Question.** Can public registries and licensing bodies supply the owner name that websites lack, especially for the trades? Does that work on the same 20 Toronto businesses?

## Sources checked

| Source | Cost and access | People named? | What it adds |
|---|---|---|---|
| **Corporations Canada** (federal corporations) | Free search, with an official API for director data | **Yes, directors and significant owners (people who hold 25% or more).** Also their home addresses, which we should not store | Filing status (overdue annual filings, intent to dissolve) |
| **Ontario Business Registry** | Free search; the profile report is **$8 per corporation** | Not in the free search; directors and officers are in the paid report | Legal entity, status, registration date, and the numbered company behind a business name. Results sort by "Most Recent", so new businesses can be found |
| **TSSA fuels contractors** (HVAC and gas) | Free; plain GET search; updated monthly | **Only for sole proprietors: "PERSON O/A BUSINESS"** | Whether the business is licensed to do gas work at all |
| **CPA Ontario firm directory** | Free; 8,471 firms | No people on the firm page. Many firm names contain the CPA's own name ("A Garg CPA Professional Corporation") | Whether the firm is registered with CPA Ontario, and its disciplinary history |
| **Toronto business licences** (open data) | Free; open licence; refreshed daily; API | A "Client Name" (the licensee) field, usually a company | Auto repair needs a "Public Garage" licence. Includes issue date and phone |

## Results on the 20-business sample

| Business | What the registries and licensing bodies added |
|---|---|
| Pink Media Events | The Ontario business name is held by a federal corporation, whose director is a **full name matching the site's "Andriana, founder"**. This turns a first name into a full name. Annual filings overdue |
| Aura Finance | Federal: the **sole director, who also owns 25% or more, is the person named on the site as staff**, so we now know the owner. Annual filings overdue, and a notice of intent to dissolve has been sent. **Not registered with CPA Ontario**, though it markets itself as an accounting firm |
| CPA4IT | Ontario professional corporation; CPA Ontario lists it as active, with no discipline record |
| BBS Accounting | CPA Ontario: "BBS Accounting Professional Corporation", active. The federal "BBS Accounting Ltd." is an unrelated firm in Mattawa, so **a name match is not proof** |
| Climax Heating & AC | TSSA: Climax Air Conditioning Inc., 417 Bloor St W. The Ontario registry shows 4+ sibling "Climax Heating…" corporations in York Region |
| **Comfort Kings HVAC, ASAP HVAC** | **Not registered with TSSA.** Combined with the earlier finding of throwaway domains, these are confirmed not to be real licensed contractors |
| Green Heating and Air | Not found under that name with TSSA or in the Ontario registry; it may trade under a different legal name |
| Dupont Auto Repair | Ontario: the business name was registered in 2023 by a numbered Ontario company. The Toronto "Public Garage" licences are held by similarly named companies, so the match is uncertain |
| Spadina Auto | Ontario: Spadina Auto Inc., active. Toronto: "Public Garage" licence held by Spadina Auto Inc. since 2000 |
| Devoted To You | Ontario: Devoted To You Inc. (2006), active. The website already gave the owner |
| Landscapers, event planners | No licensing body covers them; only the Ontario registry applies |

**Owner names gained:** 2 (Pink Media's full name; Aura's owner confirmed). Free sources gave **no owner names for the trades in the sample.**

## Wider counts

- **TSSA, Toronto (249 contractors):**
  - 31 (12%) are sole proprietors listed under the owner's own name;
  - 26 are numbered companies, whose owners are behind the $8 Ontario report;
  - the rest are named corporations.
- **Toronto "Public Garage" licences:**
  - 2,983 active;
  - 9% are held by a person rather than a company;
  - **211 issued since June 2026**, which is a "new garage" timing signal.

## What this means

1. **Owner names for the trades are not free in Ontario.** Most trades are Ontario corporations, and their directors sit behind the $8 profile report.
   - At $8 per lead, this only makes sense for high-value leads, or when the user asks for it per lead.
   - The registry's terms for resale or bulk use still need checking before any automation.
2. **Federal corporations are the free exception.** Directors are listed, and there's an official API. Pink Media shows that following a business name to its registrant ("12457873 CANADA INC.") pays off.
   - Home addresses come back too; ScoutLead must store only names.
3. **The bigger value is the licence check, not the owner name.**
   - "Not TSSA-registered" removed 2 of the 4 HVAC results Maps ranked near the top.
   - "Not a CPA Ontario firm" separates an accounting firm from a bookkeeping shop.

   These are hard yes/no facts that buyers can verify, which matches the "visible proof per lead" gap from the Upwork tally.
4. **The registries also produce timing signals:**
   - new registrations (Ontario registry, sorted by most recent);
   - new Public Garage licences (Toronto open data, daily);
   - overdue filings or intent to dissolve (federal).

   New businesses fit the Upwork demand directly. They need websites, accounting, insurance and suppliers.
5. **Matching names to entities is the hard engineering part.**
   - Fuzzy names, sibling corporations and unrelated firms with the same name ("BBS Accounting Ltd." in Mattawa) mean every registry fact needs a match check, using address and phone.
   - When the match is unsure, say so rather than guess.

## Not done

- Ordering any $8 Ontario profile report (that would be a purchase).
- Reading the terms of use of each registry for automated or bulk use.
- The "Export as Excel" download in the Ontario registry (not used).
- Licensing bodies outside these (ESA electricians, plumbers' certificates, Landscape Ontario membership).

Sources:
- [Ontario Business Registry](https://ontario.ca/businessregistry) and its [guide to the corporation profile report](https://www.ontario.ca/page/guide-corporation-profile-report)
- [Corporations Canada federal corporation search](https://ised-isde.canada.ca/cc/lgcy/fdrlCrpSrch.html) and its [director API notice](https://www.ised-isde.canada.ca/site/corporations-canada/en/director-information-now-available-api-store)
- [TSSA fuels contractor registry](https://www.tssa.org/fuels-contractor)
- [CPA Ontario firm directory](https://cpaontario.ca/protecting-the-public/directories/firm)
- [Toronto Open Data, business licences and permits](https://open.toronto.ca/dataset/municipal-licensing-and-standards-business-licences-and-permits/)
