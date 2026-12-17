## What this can and can't show

- **Both signals usually follow the same real-world events.** Guardian articles and Wikipedia views
  move together even if no Guardian reader ever opens Wikipedia, so moving together is not evidence
  that one causes the other.
- **Most Wikipedia visits arrive through search engines, not news sites.** A rise in views means more
  people looked the topic up, from any starting point: TV, social media, conversation or other outlets.
- **The clearest findings are the mismatches:** views rising without Guardian coverage, coverage
  without extra views, and views rising *before* the articles. None of them depends on assuming
  that coverage sends people to Wikipedia.

"News" in the dashboard means Guardian articles; "curiosity" means English Wikipedia pageviews.

## Data

| Source | What is used | Notes |
|---|---|---|
| Wikimedia Pageviews API | Daily views per article, English Wikipedia, all access methods, **human traffic only** (`agent=user`) | CC0. Automated traffic that is not identified as such can still appear as spikes. |
| Guardian Open Platform | Article **metadata** (headline, time, section, URL, content type) matched by editor-assigned topic tag | Non-commercial developer key. No article text is stored. |

Tables, keys and relations: [schema.md](schema.md).

Coverage counts include only normal articles (live blogs excluded) and drop roundups whose titles
match the configured patterns (e.g. "at a glance"). Both settings are in `config/default.toml`.

## Baseline: what "normal" means

For each topic and day, **expected views** = the median of the previous 28 days' views
(the day itself is excluded, so a spike cannot raise its own baseline), multiplied by a
weekday factor (the topic's typical ratio of views to that median on that weekday).
At least 14 days of history are needed before a baseline is used.

**Lift** = views ÷ expected views. A lift of 1.5 means 50% more curiosity than normal.

## Coverage bursts (events)

A day is a burst day when a topic gets **at least 4 articles** *and* at least its own
90th-percentile daily count. Burst days separated by at most one quiet day are merged into
one event. Thresholds are per topic, so a heavily covered topic needs a bigger spike to count.

## Metrics per burst

| Metric | Definition |
|---|---|
| Peak lift | Highest lift from the day before the burst to 3 days after it ends |
| Extra views | Sum of (views − expected) from the day before the burst to 14 days after it ends. Can be negative. |
| Views per article (amplification) | Extra views ÷ articles in the burst |
| Decay days | Days from the peak-lift day until views are within 10% of expected. Empty if that does not happen within the window. |
| Days early | Consecutive days immediately before the burst with lift ≥ 1.5. Above 0 = "curiosity first". |
| Afterlife | Median lift 8–14 days after the burst. Above 1 = interest that outlasts the news. |

Category and topic figures are **medians** across bursts, so single extreme events do not dominate.

## Topic discovery

`headline-echo discover` (also the first step of `weekly`) scans everything the Guardian published
in the last 7 days and adds a topic tag automatically only when it passes all of these rules:
at least 5 counted articles that week; at least 3× its weekly average over the previous 4 weeks
(a surge, so ever-present tags are skipped); a topic tag, not a series or a whole section; a
matching English Wikipedia article that is not a disambiguation page. At most 5 topics are added
per run. Automatically added topics are marked `added_by = discover <date>`, get a category from
their Guardian section (people-type topics land in the section's category; fix by hand if needed),
and are backfilled from the start date. The surge check counts all content types, so it is
slightly stricter than the weekly count.

## Lead/lag

For each topic: correlation (Spearman) between *unusual coverage* (articles minus their own
28-day median) on day *t* and *unusual curiosity* (log lift) on day *t + lag*, for lags −7…+7.
Using deviations rather than raw counts removes shared trends and weekly rhythms, which otherwise
make every lag look correlated.

## Patterns tab

**Fewer extra views per burst (possible attention fatigue).** For each topic, the median *extra
views per Guardian article* of its bursts of articles in the last three complete months, compared
with the three months before. A burst with no extra views counts as 0 (negative values are clipped),
so a change of −100% means recent bursts came with no extra views at all. Falling values fit
attention fatigue, but smaller events, more outlets covering the same story, or search engines
answering without a click would look the same. A topic needs at least 2 bursts in each window. Few bursts make
this noisy: read it as a prompt, not a measurement.

**Topics that move together.** A *spike day* is a day with views at least 1.5× expected. For a
pair of topics, take the topic with fewer spike days and count how many of them fall within a day of
a spike of the other topic. Subtract the number expected by coincidence if the two were unrelated,
and divide by what remains possible; the result is 0–100%. Links need at least 3 days in common and
30% or more, and each topic keeps only its 3 strongest. A solid line means the Guardian also tagged
the two topics on the same articles; a dashed line means the topics spike together in Wikipedia views only.
Spiking together does not show that one causes the other: a third event usually drives both.

## Limits — read before drawing conclusions

- **Association, not cause.** A real-world event usually drives both coverage and curiosity.
  Timing (days early, lead/lag) makes some readings more or less plausible; it proves nothing.
- **One outlet, one language.** The Guardian's editorial choices are not "the media", and
  English Wikipedia readers are global (large shares in the US and India), not British.
- **Tags are editorial.** Re-tagging by the Guardian changes coverage counts; the quality check
  flags sudden volume shifts.
- **Overlapping bursts** share follow-up windows, so their extra views partly double-count.
- **Recent bursts** have incomplete windows; their decay and extra-view figures will change.
- **Redirects.** Pageviews are counted for the exact title only; `check-entities` verifies titles.
