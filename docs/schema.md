# Database schema

One DuckDB file (`data/headline_echo.duckdb`). DuckDB is an embedded, single-file SQL database
like SQLite, but column-oriented, which suits the window and aggregate queries of the metrics.
Every table links to `entities` through `entity_id`. The links are enforced by the code
(the loaders only write rows for topics in `entities`; `daily_joined` joins through it) rather
than by declared foreign keys, so a topic can be untracked without deleting its history.

## Raw layer and the joined view

Written by `ingest.py` (raw tables) and `transform.py` (view).

```mermaid
erDiagram
    entities ||--o{ raw_pageviews : "views per day"
    entities ||--o{ raw_guardian : "tagged articles"
    entities ||--o{ ingest_log : "fetch history"
    entities ||--o{ daily_joined : "one row per day"

    entities {
        varchar entity_id PK
        varchar wiki_title
        varchar guardian_tag
        varchar guardian_query
        varchar category
        varchar display_name
    }
    raw_pageviews {
        varchar entity_id PK, FK
        date day PK
        varchar wiki_title
        bigint views
        timestamp fetched_at
    }
    raw_guardian {
        varchar article_id PK
        varchar entity_id PK, FK
        varchar web_title
        timestamp published_at
        varchar section_id
        varchar web_url
        varchar content_type
        varchar matched_by
    }
    ingest_log {
        varchar source
        varchar entity_id FK
        date period_start
        date period_end
        integer row_count
        varchar status
        varchar message
        timestamp run_at
    }
    daily_joined {
        varchar entity_id FK
        date day
        bigint views
        bigint articles
    }
```

- `raw_pageviews` and `raw_guardian` have composite primary keys, so re-fetching a day or an
  article updates the row instead of duplicating it (idempotent loads).
- `raw_guardian` keys on `(article_id, entity_id)`: one article can be tagged with several topics.
- `ingest_log` is the watermark: the last successful `period_end` per source and topic is where
  the next fetch starts.
- `daily_joined` is a **view**: views per day, plus Guardian articles counted after filtering out
  live blogs and roundups. It is the only input to the metrics layer.

## Metrics layer

Rebuilt from `daily_joined` by `metrics.py` and `quality.py` on every update (the tables are
replaced, not appended). Here PK marks the column(s) that identify a row; these tables are
recreated by the code, so the keys are not declared in the database. Only the main columns are shown.

```mermaid
erDiagram
    entities ||--o{ baseline_daily : "expected views per day"
    entities ||--o{ coverage_events : "bursts of articles"
    coverage_events ||--|| event_metrics : "measured as"
    event_metrics ||--o{ event_aligned : "days around the burst"
    entities ||--o{ lag_correlation : "lead/lag"
    entities ||--|| entity_summary : "summarised as"
    entities }o--|| category_summary : "grouped by category"
    entities ||--o{ quality_flags : "flags"

    baseline_daily {
        varchar entity_id PK, FK
        timestamp day PK
        bigint views
        bigint articles
        double baseline
        double lift
    }
    coverage_events {
        varchar event_id PK
        varchar entity_id FK
        timestamp start_day
        timestamp end_day
        bigint duration_days
        double articles
    }
    event_metrics {
        varchar event_id PK, FK
        varchar entity_id FK
        double peak_lift
        double amplification
        double decay_days
        bigint lead_days
        double afterlife_lift
        boolean complete
    }
    event_aligned {
        varchar event_id FK
        bigint rel_day
        double lift
    }
    lag_correlation {
        varchar entity_id FK
        bigint lag
        double corr
    }
    entity_summary {
        varchar entity_id PK, FK
        bigint n_events
        double median_amplification
    }
    category_summary {
        varchar category PK
        bigint n_entities
        double median_amplification
    }
    quality_flags {
        varchar level
        varchar check_name
        varchar entity_id FK
        varchar detail
    }
```

Column-level definitions of the metrics (lift, amplification, decay, lead days) are in
[method.md](method.md). The dashboard reads only from these tables and `daily_joined`, plus
`raw_guardian` for article lists.
