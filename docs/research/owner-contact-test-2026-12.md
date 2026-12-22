# Owner-contact test: 20 Toronto businesses (2026-12-19)

**Question.** The Upwork tally found that 48 of 49 buyers want a named contact. How often can ScoutLead get the owner or decision-maker, and a usable email, from sources it can legitimately use (the business's own website)?

**Method.**
- **Sample:** the first 4 organic Google Maps results (sponsored results skipped) for each of 5 kinds of business: landscaping, HVAC, auto repair, event planner and small-business accounting, all in Toronto. Midas was swapped for the next result because it is a chain.
- **What was read:** each site's home, about, team and contact pages. A local crawler (httpx) went first, then I checked by hand. LinkedIn, SMTP probing and paid tools were not used.

## Results

| # | Business | Kind | Owner or decision-maker on site | Email found | Notes |
|---|---|---|---|---|---|
| 1 | GTA Landscaping | landscaping | no ("Vlad and his team" appears in a review) | info@ | Spam text in Dutch injected into the site, so it looks hacked |
| 2 | RAINscapeTO | landscaping | Executive Director of the parent non-profit | none | Non-profit program; has a booking form |
| 3 | S.A Landscape Associates | landscaping | no | info@ | |
| 4 | Valley Landscaping Toronto (.shop) | landscaping | – | – | Site unreachable |
| 5 | Comfort Kings HVAC (.sbs) | HVAC | no | info@ | Looks like a lead-gen site, not a real shop |
| 6 | Climax Heating & AC | HVAC | no | info@ | |
| 7 | Green Heating and Air | HVAC | no ("The owner Hassan" appears in a review) | info@ | Says "family-owned" |
| 8 | ASAP HVAC Toronto (pages.dev) | HVAC | no | none | Looks like a lead-gen site |
| 9 | Dupont Auto Repair | auto | no | info@ | Leftover lorem-ipsum testimonials on the homepage |
| 10 | Auto Expert 4 You (lovable.app) | auto | no | none | Site renders with JavaScript only; looks like a lead-gen site |
| 11 | Ken Brown Garage | auto | – | – | No website |
| 12 | Spadina Auto | auto | – | – | Blocks bots (HTTP 409); not checked |
| 13 | Devoted To You | events | **Founder, full name** | **personal (first name@)** | |
| 14 | Events 365 | events | – | – | No website |
| 15 | Pink Media Events | events | **Founder, first name only** | **personal (first name@)** | |
| 16 | Toronto Corporate Event Planner | events | unclear | hello@ | Footer lists an outside "Event Partner" |
| 17 | T2inc.ca | accounting | Founder, CPA (full name, also in JSON-LD) | support@ / media@ | Montreal online firm with a Toronto location page |
| 18 | BBS Accounting CPA | accounting | Managing Director, CPA (full name) | info@ | |
| 19 | Aura Finance | accounting | staff named; owner unclear | info@ | |
| 20 | CPA4IT | accounting | CEO, CPA (full name) | contact@ | Spam Gmail addresses in blog comments, which a naive crawler would pick up |

## Tally (n = 20)

| Outcome | Count |
|---|---|
| Owner or decision-maker clearly named on the site | 5 (6 counting the non-profit director) |
| …and a personal email for that person | **2** (both event planners) |
| Only a generic address (info@, contact@, hello@, support@) | 11 |
| No email on the site | 3 |
| No website, unreachable, or blocks bots | 4 |
| Owner's first name only from Google reviews quoted on the site | 2 more (GTA Landscaping, Green Heating) |
| Looks like a lead-gen or fake listing among the organic top results | 4 (Comfort Kings, ASAP, Auto Expert, Valley) |

By kind:
- **Trades (landscaping, HVAC, auto): 0 of 12** named an owner on their own site.
- **Owner-led service businesses (events, accounting): 5 of 8** named one.

## What this means

1. **The website alone does not close the gap.** It yields a named owner for about 1 business in 4, and an owner's personal email for about 1 in 10. The trades, which make up most of the small-business demand on Upwork, name nobody at all.
2. **A generic email is the norm (11 of 20).** For a 3-to-10-person shop, info@ often reaches the owner anyway. So the honest product promise is a working email plus the owner's name where it can be found, not "verified owner email" across the board.
3. **Reviews are a real source of owner names.** "The owner Hassan", "Vlad and his team", "Sanjeev and his team": customers name the owner, and owners sign their replies to reviews. It is limited: only first names, and the Google API returns 5 reviews per place.
4. **The top Maps results are polluted.** 4 of 20 look like lead-gen or fake listings (.sbs, pages.dev, lovable.app, .shop domains with generic text). Filtering these out is a quality feature buyers will notice. A cheap rule: a free-hosting domain plus no address or people on the site.
5. **Website-quality signals turned up incidentally:**
   - a hacked site (Dutch spam text);
   - lorem-ipsum testimonials;
   - JavaScript-only sites;
   - spam in blog comments.

   These are concrete "needs a website fix" evidence for the agency and web-services use case.

## Not tested yet (next, if wanted)

- **Ontario business registry:** whether director or officer names can be had per corporation, at what cost, and under what terms of use.
- **Licensing bodies:** for example TSSA for HVAC, CPA Ontario's public directory for accountants, OMVIC or garage licensing. Do they list a principal's name?
- **Owner replies to Google reviews:** how often owners sign their replies.
- **Email pattern guess plus verification** (for example first@domain once a first name is known). This needs a decision on SMTP checks or a verification provider.

Sources: the 20 websites above, read on 2026-12-19, and Google Maps search results for the five queries.
