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


def run(con) -> None:
    con.execute(DAILY_JOINED)
