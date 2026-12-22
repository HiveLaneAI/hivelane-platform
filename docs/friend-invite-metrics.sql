-- Read-only, aggregate only. Bind :start and :end to Unix seconds.
WITH cohort AS (
    SELECT viewer, min(previewed_at) AS first_seen
    FROM friend_invite_visits
    WHERE previewed_at >= :start AND previewed_at < :end
    GROUP BY viewer
), conversions AS (
    SELECT c.viewer, min(v.accepted_at) AS accepted_at
    FROM cohort c
    LEFT JOIN friend_invite_visits v
      ON v.viewer = c.viewer AND v.previewed_at >= c.first_seen
      AND v.accepted_at BETWEEN c.first_seen AND c.first_seen + 604800
    GROUP BY c.viewer
)
SELECT count(*) AS eligible_recipients, count(accepted_at) AS new_friends,
       1.0 * count(accepted_at) / nullif(count(*), 0) AS conversion_7d
FROM conversions;

-- Per-invitation totals for the creation window. Aggregate share attempts
-- separately so multiple sharing methods do not multiply the request count.
WITH shares AS (
    SELECT invite, sum(attempts) AS attempts FROM friend_invite_shares GROUP BY invite
)
SELECT i.id AS invite, i.created_at, coalesce(s.attempts, 0) AS share_actions,
       count(v.viewer) AS eligible_previews, count(v.requested_at) AS requests,
       count(v.accepted_at) AS accepted, count(CASE WHEN v.outcome='declined' THEN 1 END) AS declined,
       avg(v.accepted_at - v.requested_at) AS mean_seconds_to_accept
FROM friend_invites i
LEFT JOIN shares s ON s.invite = i.id
LEFT JOIN friend_invite_visits v ON v.invite = i.id
WHERE i.created_at >= :start AND i.created_at < :end
GROUP BY i.id;
