# headline-echo

**When do news and public curiosity move together, and when don't they?**
headline-echo puts two daily signals side by side for the same topics: how many articles
*The Guardian* publishes (news) and how many people view the matching English Wikipedia
article (curiosity). It stores both in a local DuckDB file, updated weekly, and shows them in a
Streamlit dashboard.

Both signals usually follow the same real-world events, so moving together does not mean one
causes the other. The most useful findings are the mismatches: spikes in views with no Guardian
coverage, heavy coverage with few extra views, and views that rise before the articles.
See [What this can and can't show](docs/method.md#what-this-can-and-cant-show).

![The News & curiosity page](docs/screenshot.png)
*Screenshot from a counts-only snapshot of the author's data. The public demo uses synthetic data.*

![Patterns tab: topics that spike on the same days](docs/patterns.png)
*Topic map from a counts-only snapshot of the author's data.*

![Worth a closer look tab: topics worth investigating](docs/closer-look.png)
*Informational cards by topic linking to articles with explanations for their relevance.*


## What the dashboard shows

- **News & curiosity:** Guardian articles and Wikipedia views on one timeline, with numbered
  bursts of articles and **?** markers for spikes in views with no Guardian article within two
  days. One line per category below it, and a table of the biggest spikes.
- **Patterns:** topics whose recent bursts came with fewer (or more) extra views than earlier
  ones, and a map of topics that spike on the same days.
- **Worth a closer look:** cards for unusual cases (no Guardian coverage, views stayed high,
  views rose first), with the nearest Guardian articles and links for further reading.
- **Tags & articles** and **Method & limits** pages.

## Findings so far
> [!NOTE]
> *Written by the developer* Topiscus 17/12/26
>
> I was really excited to see that the premise upon which I built this project seemed to offer actual insight on trending information.
> I wanted to be able to inspect whether there was correlation between the coverage of a specific subject & traffic online regarding said subject (hence Wikipedia).
> Now granted, the project doesn't showcase that one directly impacts the other, but more so that information currently trending shows up as activity in both data sources (*inspect columns in the READ.ME screenshot).
> Now on a production level, solutions like this probably exist already & this was merely a personal test on the subject.
> I do find that there might be some use for eg. weekly inspection to get a grasp on big global events without the need to go searching the internet in totality.
> To be fair though, the fact that a piece of information is trending does not itself mean that it is valuable in nature, more so that it is or has at that point been the center of public attention.
> All in all, a very fun experiment.


## Try it in two minutes (no API keys needed)

Requires [uv](https://docs.astral.sh/uv/) and Git.

```bash
git clone https://github.com/Topiscus/headline-echo.git
cd headline-echo
uv sync --extra ui
uv run headline-echo demo
```

The demo uses the counts-only snapshot in `demo_data/snapshot/` if it exists, otherwise
synthetic data (fixed random seed, labelled as synthetic in the dashboard).

**Without uv:** create a virtual environment and install from `requirements.txt` (generated from
`uv.lock`, so the versions are identical):

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows; on macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
headline-echo demo
```

## Run it on live data

1. Get a free [Guardian developer key](https://open-platform.theguardian.com/access/).
2. Copy `.env.example` to `.env` (`Copy-Item .env.example .env` in PowerShell) and fill in the
   key and **your own** contact in `WIKI_USER_AGENT`. Wikimedia asks for a contact in the
   User-Agent of every request.
3. Copy `config/entities.candidates.csv` to `config/entities.csv` and edit the topic list.
4. `uv run headline-echo check-entities` checks Wikipedia titles and suggests Guardian tags.
5. `uv run headline-echo update` fetches data, builds the metrics and prints a quality report.
6. `uv run headline-echo ui` opens the dashboard.

Each week, run `uv run headline-echo weekly`. It first adds Guardian topics that are taking off
(rules in `[discover]` in `config/default.toml`), then fetches only what is new for every topic.
Preview discovery with `discover --dry-run`; remove a wrong pick with `untrack <entity_id>`.

| Command | What it does |
|---|---|
| `update` / `weekly` | Incremental fetch (a watermark per topic and source), then metrics |
| `metrics` | Rebuild metrics and the quality report from stored data |
| `status` | Freshness and errors per topic |
| `tags "<text>"` | Search Guardian tag IDs |
| `export-snapshot` | Write counts-only demo data from your database |
| `reset <source>` | Delete one source's data and watermarks |
| `dagster` | Open the Dagster web view of the pipeline (see below) |

## Orchestration with Dagster

The same pipeline is also defined as [Dagster](https://dagster.io/) assets in
`src/headline_echo/orchestration.py`. Each asset is a thin wrapper around the functions the CLI
uses, so both run identical code.

```bash
uv sync --extra orchestrate
uv run headline-echo dagster      # opens http://localhost:3000
```

```mermaid
flowchart LR
    topics --> wikipedia_pageviews --> daily_joined
    topics --> guardian_articles --> daily_joined
    daily_joined --> metric_tables --> quality_report
```

- **Jobs:** `weekly_update` (same as `weekly`), `update_without_discovery` (same as `update`) and
  `rebuild_metrics` (same as `metrics`). Start one under *Jobs*, or click *Materialize all*.
- **Schedule:** `weekly_update` on Mondays at 08:00 Helsinki time. It is off by default; switch it
  on under *Automation*. It only runs while `headline-echo dagster` is running.
- Each run shows row counts, the latest day fetched, errors per source and the quality flags.
- Steps run one at a time, because DuckDB allows a single writer. Don't run the CLI and Dagster
  against the database at the same time.
- Run history is kept in `.dagster/` (gitignored); usage statistics to Dagster are turned off.

## How it works

```
Guardian Content API ─┐                              ┌─ baseline_daily (expected views)
                      ├─► raw tables ─► daily_joined ┼─ coverage_events, event_metrics
Wikimedia Pageviews ──┘    (DuckDB)       (view)     ├─ lag_correlation, summaries
                                                     └─ quality_flags ──► Streamlit dashboard
```

- **Database:** every table links to `entities` by `entity_id`; diagrams and keys in
  [docs/schema.md](docs/schema.md).

```mermaid
erDiagram
    entities ||--o{ raw_pageviews : "views per day"
    entities ||--o{ raw_guardian : "tagged articles"
    entities ||--o{ ingest_log : "fetch history"
    entities ||--o{ daily_joined : "joined view"
    entities ||--o{ coverage_events : "bursts of articles"
    coverage_events ||--|| event_metrics : "measured as"
```

- **Expected views:** median of the previous 28 days, times a weekday factor. *Lift* = views ÷ expected.
- **Burst of Guardian articles:** days with at least 4 articles and at least the topic's own
  90th percentile, merged when separated by one quiet day.
- Full definitions, thresholds and known limits: [docs/method.md](docs/method.md).
  The questions the project tries to answer: [docs/questions.md](docs/questions.md).

```
src/headline_echo/
  sources/     API clients (Guardian, Wikimedia): retries, rate limits, key redaction
  ingest.py    incremental, idempotent loading
  metrics.py   baselines, bursts, per-burst metrics, lead/lag
  quality.py   checks for missing days, volume shifts, spikes without coverage, ingest errors
  discover.py  weekly topic discovery
  orchestration.py  Dagster assets, jobs and the weekly schedule
  ui/          Streamlit pages, charts and pure analysis functions
tests/         pytest with recorded API responses (no network needed)
```

## Reproducibility

- Python 3.12+, exact dependency versions in `uv.lock` (and `requirements.txt`, exported from it).
  `uv run pytest -q` runs all tests offline.
  After changing dependencies, regenerate the file with
  `uv export --format requirements-txt --no-hashes --all-extras --no-dev -o requirements.txt`.
- GitHub Actions runs the tests and pre-commit checks on pushes to `main` and on pull requests.
- The demo is fully reproducible. Live results are not: they depend on the date range fetched,
  on the Guardian re-tagging articles and on Wikimedia's bot filtering. `export-snapshot` freezes
  the counts behind a set of findings so others can see the same picture.

## Data, privacy and licences

- **Stored locally only:** daily Wikipedia view counts and Guardian article metadata (headline,
  date, section, URL, tags), never article text. The database (`data/`) and your topic list
  (`config/entities.csv`) are gitignored.
- **Published in this repository:** code, documentation and, optionally, a counts-only snapshot
  (daily article counts and view counts per topic). No headlines, URLs or article text.
- **No personal data:** Wikipedia pageviews are aggregate counts per article. Some topics are
  public figures; the data describes attention to a topic, not the people themselves.
- **Secrets:** the Guardian key lives only in `.env`. Pre-commit hooks (gitleaks and a block on
  `.env`) stop it from being committed, and API error messages redact it.
- **Code:** MIT, see [LICENSE](LICENSE).
- **Wikipedia pageviews:** Wikimedia Foundation, released under
  [CC0 1.0](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html).
- **Guardian data:** from the [Guardian Open Platform](https://open-platform.theguardian.com/),
  used under its terms with a non-commercial developer key. Each user needs their own key.

This is an independent student project, not affiliated with or endorsed by Guardian News &
Media or the Wikimedia Foundation.

## How this was built

> [!IMPORTANT]
> *Written by the developer* Topiscus 17/12/26
>
> The technical implementations in this project were built mainly by Claude (Anthropic), while I directed the idea & various design decisions.
> I myself have not nearly enough technical expertise to build something like this from scratch, hence the reliance on an AI model.
> However, I was very curios about the relations between the two data sources, which led to an experimental prototype, which you see now.
> I don't expect this to be original nor particularly exciting, but the idea of combining news coverage with online wikis & the question of whether there is correlation between the two proved to be a fruitful discovery.
> This was mainly a personal project spurred out of curiosity & I am glad I was able to bring it to fruition with my skill level.
> My contribution in the technical domain consisted mainly of prompting, manually typed commands, commits, individual code changes & various questions about individual components & their role in the application.
