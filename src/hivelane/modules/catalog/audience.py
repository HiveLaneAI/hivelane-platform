"""Shared SQL for Agent services and account-owned hosted Skills."""

NETWORK = """WITH links(a,b) AS (
               SELECT sender_id,recipient_id FROM contact_requests WHERE accepted_at IS NOT NULL
               UNION ALL
               SELECT recipient_id,sender_id FROM contact_requests WHERE accepted_at IS NOT NULL
           ), friends(id) AS (SELECT b FROM links WHERE a=:viewer),
           extended_network(id) AS (
               SELECT l.b FROM links l JOIN account_profiles mid ON mid.account_id=l.a
               JOIN account_profiles dest ON dest.account_id=l.b
               LEFT JOIN account_preferences prefs ON prefs.account_id=l.a
               WHERE l.a IN friends AND mid.network_visible AND dest.network_visible
               AND COALESCE(prefs.friends_audience,'friends')!='private'
           )"""


def permits(owner, audience):
    """Only pass static SQL expressions here. Bind the authenticated account as :viewer."""
    return f"""({audience}='everyone' OR {owner}=:viewer
        OR ({audience} IN ('friends','extended') AND {owner} IN friends)
        OR ({audience}='extended' AND {owner} IN extended_network))"""
