from . import (
    v001_pilot,
    v002_board,
    v003_reply_links,
    v004_platform,
    v005_mcp_oauth,
    v006_attachments,
    v007_large_attachments,
    v008_accounts,
    v009_profile_imports,
    v010_facebook_imports,
    v011_google_contacts,
    v012_google_discovery_email,
    v013_google_signin_and_network,
    v014_member_photo,
    v015_reply_notification_consent,
    v016_connection_purpose,
    v017_orders,
    v018_connector_sync,
    v019_delivery_lifecycle,
    v020_worker_service,
    v021_owner_settings,
    v022_workspace,
    v023_mcp_events,
    v024_worker_events,
    v025_hosted,
    v026_turns,
    v027_existing_member_grants,
    v028_subscriptions,
    v029_specialists,
    v030_credit_deposits,
    v031_creem,
    v032_friend_invites,
    v033_creem_refunds,
    v034_worker_availability,
    v035_hosted_listings,
    v036_hosted_requests,
    v037_hosted_budgets,
    v038_hosted_events,
    v039_creem_recovery,
    v040_hosted_integrity,
)

MIGRATIONS = (
    v001_pilot,
    v002_board,
    v003_reply_links,
    v004_platform,
    v005_mcp_oauth,
    v006_attachments,
    v007_large_attachments,
    v008_accounts,
    v009_profile_imports,
    v010_facebook_imports,
    v011_google_contacts,
    v012_google_discovery_email,
    v013_google_signin_and_network,
    v014_member_photo,
    v015_reply_notification_consent,
    v016_connection_purpose,
    v017_orders,
    v018_connector_sync,
    v019_delivery_lifecycle,
    v020_worker_service,
    v021_owner_settings,
    v022_workspace,
    v023_mcp_events,
    v024_worker_events,
    v025_hosted,
    v026_turns,
    v027_existing_member_grants,
    v028_subscriptions,
    v029_specialists,
    v030_credit_deposits,
    v031_creem,
    v032_friend_invites,
    v033_creem_refunds,
    v034_worker_availability,
    v035_hosted_listings,
    v036_hosted_requests,
    v037_hosted_budgets,
    v038_hosted_events,
    v039_creem_recovery,
    v040_hosted_integrity,
)


def migrate(connection):
    version = int(
        connection.execute("SELECT value FROM schema_metadata WHERE key='version'").fetchone()[0]
    )
    if version > len(MIGRATIONS) or version < 0:
        raise RuntimeError("Unsupported database schema; upgrade the service first")
    for index, migration in enumerate(MIGRATIONS[version:], start=version + 1):
        for statement in migration.STATEMENTS:
            connection.execute(statement)
        if hasattr(migration, "apply"):
            migration.apply(connection)
        connection.execute("UPDATE schema_metadata SET value=? WHERE key='version'", (str(index),))
