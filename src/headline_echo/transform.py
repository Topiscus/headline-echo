"""Raw -> analysis view. `daily_joined` is the single input to the metrics layer.

Coverage counts keep only the configured content types (normally "article") and drop
roundup titles matching `exclude_title_patterns`. Raw data is never modified, so changing
either setting and re-running `update` (or `metrics`) re-derives everything.
Only entities currently in the entity list appear (removed entities keep their raw data).
"""

from __future__ import annotations

REGEX_SPECIAL = set(r".^$*+?()[]{}|\\")

DAILY_JOINED = """
CREATE OR REPLACE VIEW daily_joined AS
WITH coverage AS (
    SELECT entity_id, CAST(published_at AS DATE) AS day, count(*) AS articles
    FROM raw_guardian
    WHERE (content_type IS NULL OR list_contains({keep_types}, content_type))
      AND NOT regexp_matches(lower(coalesce(web_title, '')), '{exclude_regex}')
    GROUP BY ALL
)
SELECT
    p.entity_id,
    p.day,
    p.views,
    coalesce(c.articles, 0) AS articles
FROM raw_pageviews p
JOIN entities e USING (entity_id)
LEFT JOIN coverage c USING (entity_id, day)
ORDER BY p.entity_id, p.day;
"""


def _sql_str(value: str) -> str:
    return value.replace("'", "''")


def exclude_regex(patterns: list[str]) -> str:
    """Literal, case-insensitive title fragments -> one RE2 alternation. Matches nothing if empty."""
    escaped = ["".join("\\" + ch if ch in REGEX_SPECIAL else ch for ch in p.lower()) for p in patterns if p.strip()]
    return "|".join(escaped) if escaped else "a^"  # 'a^' can never match


def run(con, settings: dict | None = None) -> None:
    g = (settings or {}).get("guardian", {})
    keep = g.get("keep_types", ["article"])
    keep_literal = "[" + ", ".join(f"'{_sql_str(t)}'" for t in keep) + "]"
    regex = _sql_str(exclude_regex(g.get("exclude_title_patterns", [])))
    # Views cannot take parameters, so values are inlined as escaped SQL literals.
    con.execute(DAILY_JOINED.format(keep_types=keep_literal, exclude_regex=regex))
