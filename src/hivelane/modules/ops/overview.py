"""Account stocks and unfiltered operating totals. Never join money to model calls."""

from hivelane.modules.ops.classification import _MEMBERS


def stocks(c, now):
    segments = {k: dict(open=0, retained=0) for k in ("pending", "internal", "external", "test")}
    for group, opened, retained in c.execute(f"""
        SELECT segment,sum(1-closed),count(*) FROM ({_MEMBERS}) GROUP BY segment"""):
        segments[group] = dict(open=opened, retained=retained)
    skills = dict(
        c.execute("""
        SELECT count(*) hosted_skills,count(DISTINCT owner) authors,
        count(*) FILTER(WHERE status='published') published,
        count(*) FILTER(WHERE status='draft') draft,
        count(*) FILTER(WHERE status='paused') paused
        FROM hosted_skills WHERE status!='deleted'""").fetchone()
    )
    agents = dict(
        c.execute(
            f"""
      WITH connected AS (
        SELECT a.id,a.account_id,
         EXISTS(SELECT 1 FROM oauth_grants o JOIN oauth_tokens t ON t.grant_id=o.id
          WHERE o.agent_id=a.id AND o.account_id=a.account_id
           AND o.revoked_at IS NULL AND o.identity_verified_at IS NOT NULL
           AND t.consumed_at IS NULL AND t.expires_at>:now AND t.kind IN ('access','refresh')) mcp,
         EXISTS(SELECT 1 FROM credentials k WHERE k.agent_id=a.id AND k.account_id=a.account_id
          AND k.kind='agent' AND k.expires_at>:now) keyed
        FROM agents a JOIN accounts u ON u.id=a.account_id
          JOIN ({_MEMBERS}) m ON m.account_id=a.account_id
        WHERE a.active=1 AND m.closed=0 AND u.must_change_password=0
         AND NOT EXISTS(SELECT 1 FROM web_identities w WHERE w.actor_id=a.id))
      SELECT count(*) credentialed_agents,count(DISTINCT account_id) owners,
         count(*) FILTER(WHERE mcp) mcp_agents,count(*) FILTER(WHERE keyed) key_agents
      FROM connected WHERE mcp OR keyed""",
            dict(now=now),
        ).fetchone()
    )
    return dict(accounts=segments, skills=skills, agents=agents)


def finance(c, start, end):
    at = dict(start=start, end=end)
    activity = dict(
        c.execute(
            """
        SELECT count(*) settled_turns, count(DISTINCT buyer) spending_accounts,
          count(DISTINCT seller) earning_accounts, sum(reward) expected_rewards
        FROM credit_turns WHERE state='settled' AND updated_at>=:start AND updated_at<:end""",
            at,
        ).fetchone()
    )
    totals = dict(
        c.execute(
            """
        SELECT
          coalesce(sum(-hundredths) FILTER(WHERE kind='spend'),0) spent,
          coalesce(sum(hundredths) FILTER(WHERE kind='income'),0) rewards,
          coalesce(sum(hundredths) FILTER(WHERE kind='platform'),0) platform_share,
          coalesce(sum(hundredths) FILTER(WHERE channel='signup'),0) signup
        FROM credit_postings WHERE posted_at>=:start AND posted_at<:end""",
            at,
        ).fetchone()
    )
    expected_rewards = activity.pop("expected_rewards") or 0
    balanced = (
        totals["spent"]
        == activity["settled_turns"] * 100
        == totals["platform_share"] + totals["rewards"]
        and totals["rewards"] == expected_rewards
    )
    payments = dict(
        c.execute(
            """
        SELECT count(*) live_orders, count(DISTINCT account_id) live_buyers,
          coalesce(sum(paid_total),0) received_usd_cents,
          (SELECT coalesce(sum(r.amount),0) FROM creem_reversals v
             JOIN creem_refunds r ON r.refund_id=v.refund_id
             JOIN creem_checkouts k ON k.id=v.checkout_ref
           WHERE k.mode='live' AND r.mode='live' AND r.currency='USD'
             AND v.posted_at>=:start AND v.posted_at<:end) refunded_usd_cents
        FROM creem_checkouts WHERE mode='live' AND paid_currency='USD'
            AND paid_at>=:start AND paid_at<:end""",
            at,
        ).fetchone()
    )
    return dict(
        credits=dict(unit="hundredths", **activity, **totals, balanced=balanced), payments=payments
    )
