# Signal research pilot: 10 Toronto dental clinics (Dec 19, 2026)

Question: what evidence of need can be observed on real businesses, how often, from which sources, and which sellers would pay for it.

Method: 5 clinics hiring on Indeed + 5 from the top of Google Maps "dentist Toronto ON". For each, the Google listing (rating, count, hours, owner posts, 50 newest reviews), and the clinic's own website (platform, booking software, ad pixels, who built it, phones, review counts shown, careers page, sitemap last update). Read by hand in a browser; automated detection was simple text matching, so treat tech detection as indicative.

Sample bias: hiring clinics come from Indeed; the others are Maps top results (popular, often advertising).

## Data

| Clinic | Hiring (Indeed) | Google | Newest-50 reviews in last ~3 mo | Owner reply rate | 1–2★ in sample | 1–2★ topics | Website | Ads / tracking | Booking tech | Site last updated | Other |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Maral Dental Clinic (Scarborough) | Receptionist, part-time | 4.6 (118) | 9 (6 in 2 days) | ~86% | 8 | billing, "$99 promo" bait | WordPress; review widget shows **79** reviews vs Google 118 | Meta pixel, Google Ads tag | none detected | 2026-11-11 | 2 phones (site vs Instagram); owner post Nov 2; 20% off promo; evenings and weekends |
| ROSHI Queen Dental | Receptionist **and** assistant | no rating; **"Opens Feb 6"** | – | – | – | – | site blocked by the browser extension | – | – | – | **New clinic not yet open** |
| Brookdale Dentistry | Receptionist | 4.7 (178) | 3 | 84% | 7 | **rude receptionist**, phone | built by TASProMarketing | GTM only | none | 2026-12-04 | |
| WestClair Dental | Dental assistant | 4.8 (477) | 22 | 38% | 4 | **rude receptionist**, phone | built by Elarafy | GTM only | none | 2026-10-29 | **Keywords stuffed into Google listing name** |
| Orthodontics on Danforth | Treatment coordinator | 4.2 (38) | 1 | **5%** | 7 | treatment outcome, follow-up communication | Sesame 24-7 (ortho platform) | GTM only | none | unknown | |
| Altima Coxwell Dental Centre | not seen | 4.9 (289), **Sponsored on Maps** | 4 | 100% | 0 | – | WordPress; chain | Google Ads | none | 2026-12-14 | Site phone ≠ Google phone (likely call tracking) |
| Dentistry in Motion | not seen | 4.8 (808), **Sponsored on Maps** | 36 | 62% | 2 | wait time | WordPress | Google Ads | **RecallMax** (site and Google booking link) | 2026-12-15 | |
| Bathurst Walk In Dental | not seen | 4.8 (125) | **0** | 46% | 2 | billing | Wix; © 2019; page title "Home" | **none** | YAPI? (unverified) | 2026-10-26 | |
| Bloor Dental Clinic | not seen | 4.8 (657) | 33 | 96% | 2 | hygienist upselling | WordPress | Google Ads | none | 2026-12-05 | Site phone ≠ Google phone (likely call tracking) |
| Annex Dental Clinic | not seen | 4.2 (51) | **0** | 60% | 9 | rude or uncaring staff | Wix | **none** | YAPI? (unverified) | **2023-05-12** | |

## Signals and how often they appeared (n = 10)

| Signal | Seen | Where observed | Points to |
|---|---|---|---|
| Hiring front-desk or admin staff | 4 | job board only (0 of 5 hiring clinics had a careers page) | AI receptionist, answering service, scheduling, staffing, training |
| New clinic not yet open | 1 | Google listing ("Opens Feb 6") + job board | Everything a new clinic buys: equipment, software, insurance, signage, marketing |
| Front-desk complaints in 1–2★ reviews | 2 | review text | Front-desk training, AI receptionist; both clinics were also hiring |
| Review collection stopped (0–1 new in ~3 months) | 3 | review dates | Review and reputation tools |
| Owner rarely replies (<50%) | 3 | review replies | Reputation management |
| Paying for ads (Sponsored or Google Ads tag) | 4 | Maps label, website tags | Has a marketing budget: agencies, call tracking, conversion tools |
| No ads or tracking at all | 2 | website tags | Marketing agencies (greenfield) |
| Stale website (last update 2023, © 2019, widget 79 vs 118) | 3 | website, sitemap, vs Google | Website care, redesign, review widgets |
| Agency or platform credit on the site | 3 | website footer | Agencies: incumbent to displace |
| Booking software detected | 1–3 | website, Google booking link | Booking or recall software: switch or integrate |
| Google listing breaks the rules (keyword-stuffed name) | 1 | Google listing | Local SEO and listing compliance |
| Billing or pricing complaints | 2 | review text | Patient billing, financing, transparent pricing tools |
| Phone mismatch | 3 | website vs Google | **Weak**: 2 of 3 were likely call-tracking numbers |

Every clinic showed at least two signals, and the combinations differ: the same 10 clinics make a different lead list for each product.

## Leads per product from this sample

> Correction: a dental receptionist is mostly a physical front-desk role (check-in, payments, insurance), so hiring one is **not** evidence a clinic would buy an AI receptionist. Hiring front desk means "front desk under strain or turning over", which fits staffing, training and onboarding tools. AI receptionist evidence is a phone coverage gap: hours beyond desk coverage, "couldn't get through" reviews, phone-only booking.

- **AI receptionist / answering service:** Maral (part-time desk but advertises evenings, weekends and emergencies: a coverage gap); ROSHI (setting up phones from scratch). No clinic had "couldn't get through" reviews in the sample.
- **Dental staffing, front-desk training, onboarding:** Brookdale and WestClair (hiring + rude-receptionist reviews), Maral, ROSHI.
- **New-clinic suppliers:** ROSHI.
- **Review and reputation tools:** Annex, Bathurst (no new reviews in ~3 months), Orthodontics on Danforth (5% reply rate, 4.2★).
- **Website or marketing agencies:** Annex (site untouched since 2023, no ads), Bathurst (© 2019, no ads), Maral (stale review widget).
- **Booking or recall software:** Dentistry in Motion uses RecallMax (switch target); most others show no booking software.
- **Local SEO / listing management:** WestClair (rule-breaking listing name).

## Can ScoutLead collect these legitimately?

| Source | Signals | Status |
|---|---|---|
| Clinic's own website | ads and tracking tags, booking software, agency credit, last update, review counts shown, careers page | **Yes**: ScoutLead already crawls websites. Fully owned. |
| Google Places API | rating, review count, hours, business status, booking link | Mostly yes, within the daily cap. Whether "opens on <date>" is exposed needs checking. |
| Google reviews (text, dates, replies) | complaints, review activity, reply rate | **Limited**: the API returns only a few reviews per place, so activity and reply rate can't be measured reliably. Reading Maps directly breaks Google's terms. Needs a licensed source or a different approach. |
| Job boards | hiring | Indeed is off-limits. Adzuna and Job Bank need testing for coverage of these exact posts. |
| Google Ads Transparency Center | who is advertising | Public website, no official API. The website ad tag is a legitimate proxy. |

## Takeaways

1. **Website-derived signals are the solid core**: legitimate, already crawled, and they revealed ad budget, tooling, agency, staleness and booking setup.
2. **The strongest "now" signals (hiring, new opening, complaints) live off the website**, where access is the constraint, not detection. Sourcing them is the main open question.
3. **Combinations beat single signals.** Hiring + front-desk complaints + evening hours makes a far stronger case than any one alone.
4. **Some signals need guardrails**: phone mismatches are often call tracking; tech detection by text match has false positives.

## Next

- Test job-data coverage: do Adzuna and Job Bank list these 5 Indeed posts?
- Check exactly what review data the Places API returns, and whether it shows opening dates.
- Repeat for a second vertical (restaurants or home services) to see which signals generalize.
