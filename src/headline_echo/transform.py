"""Raw -> analysis tables. Built as SQL views so they always reflect the latest raw data.

Step 5 of the plan (derived metrics: amplification ratio, decay, lead/lag) is added
here once the validation plots confirm the join works.
"""

from __future__ import annotations

DAILY_JOINED = """
CREATE OR REPLACE VIEW daily_joined AS
WITH coverage AS (
    SELECT entity_id, CAST(published_at AS DATE) AS day, count(*) AS articles
    FROM raw_guardian
    WHERE content_type IS NULL OR list_contains(?, content_type)
    GROUP BY ALL
)
SELECT
    p.entity_id,
    p.day,
    p.views,
    coalesce(c.articles, 0) AS articles
FROM raw_pageviews p
LEFT JOIN coverage c USING (entity_id, day)
ORDER BY p.entity_id, p.day;
"""


def run(con, settings: dict | None = None) -> None:
    keep = (settings or {}).get("guardian", {}).get("keep_types", ["article"])
    # Views cannot take parameters, so the list is inlined as a SQL literal.
    literal = "[" + ", ".join("'" + t.replace("'", "''") + "'" for t in keep) + "]"
    con.execute(DAILY_JOINED.replace("?", literal))
