# headline-echo

**Does news coverage make people curious?** headline-echo compares how often *The Guardian*
covers a topic with how many people look that topic up on English Wikipedia, and measures what
happens to public curiosity when coverage spikes.

<!-- TODO: save a screenshot of the Overview page (your real data) as docs/screenshot.png,
     then remove these comment markers around the image line:
![Overview of the dashboard](docs/screenshot.png)
-->

## Findings so far

<!-- TODO: write 3–5 sentences from YOUR data once it covers 30+ topics. Example shape:
- Geopolitical stories produce the largest jumps in curiosity (median peak ≈ N× normal) but fade within N days.
- Environment coverage barely moves curiosity: about N extra views per article.
- In N% of coverage bursts, curiosity was already rising before the Guardian published.
-->
*To be written.*

## Try it in two minutes (no API keys needed)

```bash
git clone https://github.com/YOUR_USERNAME/headline-echo.git
cd headline-echo
uv sync --extra ui
uv run headline-echo demo
```

The demo uses a counts-only snapshot of real data if one is included, otherwise clearly labelled
synthetic data. Requires [uv](https://docs.astral.sh/uv/).

## Run it on live data

1. Get a free [Guardian developer key](https://open-platform.theguardian.com/access/).
2. `cp .env.example .env` and fill in the key and a contact address (Wikimedia requires one).
3. Copy `config/entities.candidates.csv` to `config/entities.csv` and edit the topic list.
4. `uv run headline-echo check-entities` — fixes titles and suggests tags.
5. `uv run headline-echo update` — fetches data, builds metrics, prints a quality report.
6. `uv run headline-echo ui` — opens the dashboard.

Each week, run `uv run headline-echo weekly`: it first adds Guardian topics that are taking off
(rules in `[discover]`, `config/default.toml`), then fetches only what is new for every topic.
Preview discovery with `discover --dry-run`; remove a wrong pick with `untrack <entity_id>`.

## How it works

Ingestion (Guardian + Wikimedia APIs) → raw tables in a local DuckDB file → `daily_joined` view →
metric tables (baseline, coverage bursts, per-burst metrics, lead/lag) → Streamlit dashboard.
Definitions and limits: [docs/method.md](docs/method.md). Research questions: [docs/questions.md](docs/questions.md).

## Limits

Association, not cause; one English-language outlet; English Wikipedia readers are global; tags
are editorial choices. Details in [docs/method.md](docs/method.md#limits--read-before-drawing-conclusions).

## Data and licences

- Code: MIT, see [LICENSE](LICENSE).
- Pageview data: Wikimedia Foundation, CC0.
- Article metadata: Guardian Open Platform, under its developer terms. This repository stores
  and publishes no Guardian content; demo snapshots contain daily article *counts* only.
