# Preparing an introduction

[Pipeline](research.py) runs only when a networking session requests a page or
profile, or when someone explicitly regenerates a draft. Its only browser
operation is a read. It cannot send, connect, release a hold, or authorize
job processing.

## Search and ranking

- Up to 32 pages rotate through the existing [role catalog](../roles.py),
  connected LinkedIn people searches, public speakers, author pages, teams,
  alumni, the company watchlist and employers with qualifying job matches.
  The session number rotates titles, companies and search offsets.
- Anchor boundaries separate search results. Each page has one indexed lookup
  for people and previous outcomes. Technical roles get priority before one
  extraction request for up to ten profiles. At most two sparse technical
  profiles per page receive an early read. Reuse those reads for up to an hour.
- A preliminary score orders the pool. For shortlisted candidates, check the
  identity, current employer and role on the actual profile before [scoring
  again](ranking.py). The six caps are 30 for work alignment, 25 for shared
  ties and interests, 15 for company relevance, 15 for experience and insight,
  10 for access and 5 for geography. Ordinary matches require 55 or more.
  Premium-only access requires at least 75. A missing contact method or
  irrelevant work disqualifies a profile regardless of other points.
- Private settings supply the school via `networking_settings.alumni_school`
  and optional `fraternity`, `school_aliases`, `regions` and `years_experience`
  via `proactive_preferences`. The experience preference applies to the
  difference between documented years. Without a baseline, 4–12 years of
  stated professional experience earns a smaller bonus. Do not infer years
  from seniority or an affiliation from a query. Same-chapter credit requires
  explicit evidence tying membership to the school.

## Contact and copy

A profile and public work sample can supply a published business address.
The [public email reader](../contact_email.py) and local
[OpenEnrich reader](../openenrich.py) are the only email search paths.
The job-contact orchestrator and Hunter credentials are outside this workflow.
Publication confirms a source, never deliverability. LinkedIn access is
recorded separately even if a professional email takes priority. A generic
message button on a distant connection does not establish free access.

The model receives a limited profile excerpt and, when available, an attributed
work sample. The initial message, email subject, LinkedIn alternative, follow-up
and reason share a single generation request. Require a source quotation and a
specific topic carried through all three messages. Regeneration uses the saved
sources. A rejected suggestion cannot authorize a send or replace a saved draft.

## Verification

Run `.venv/bin/python -m pytest -q tests/test_proactive_research.py` from the
project root. Fixtures replace every external reader and model. A connected
test key fails the test if the Hunter transport is ever called. Check both
public and authenticated research paths, source ownership, negative affiliation
examples, duplicate screening, rotation and strict channel access. Tests do
not measure live provider availability or the number of reachable people.
