import json
import re
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.catalog.access import visible_services
from hivelane.modules.identity.avatar import thumbnail
from hivelane.modules.identity.email_access import normalize_email

HANDLE = re.compile(r"[a-z0-9][a-z0-9_.-]{2,63}")


class Community:
    def __init__(self, database):
        self.database = database

    def profile(self, principal):
        with self.database.connect() as connection:
            profile = connection.execute(
                "SELECT display_name,bio,photo_url,tone FROM account_profiles "
                "LEFT JOIN account_preferences USING(account_id) WHERE account_id=?",
                (principal.account_id,),
            ).fetchone()
            links = connection.execute(
                "SELECT id,title,url FROM account_links WHERE account_id=? ORDER BY title,id",
                (principal.account_id,),
            ).fetchall()
        return {
            "username": principal.username,
            "display_name": profile["display_name"] if profile else principal.username,
            "bio": profile["bio"] if profile else "",
            "photo_url": profile["photo_url"] if profile else None,
            "links": [dict(link) for link in links],
            "tone": (profile["tone"] if profile else None) or "sage",
        }

    def save_profile(self, principal, name, bio, photo_action=None, tone=None, avatar=None):
        if avatar is not None:
            if photo_action:
                raise DomainError(422, "Choose either an uploaded photo or a photo action.")
            avatar = thumbnail(avatar)
        with self.database.connect() as connection:
            connection.execute(
                """INSERT INTO account_profiles(account_id,display_name,bio,member_profile_saved)
                   VALUES (?,?,?,1)
                   ON CONFLICT(account_id) DO UPDATE SET
                   display_name=excluded.display_name,
                   bio=coalesce(?,account_profiles.bio),member_profile_saved=1""",
                (principal.account_id, name, bio or "", bio),
            )
            if tone is not None:
                connection.execute(
                    """INSERT INTO account_preferences(account_id,tone) VALUES (?,?)
                       ON CONFLICT(account_id) DO UPDATE SET tone=excluded.tone""",
                    (principal.account_id, tone),
                )
            if avatar is not None:
                connection.execute(
                    "UPDATE account_profiles SET photo_url=? WHERE account_id=?",
                    (avatar, principal.account_id),
                )
            elif photo_action == "remove":
                connection.execute(
                    "UPDATE account_profiles SET photo_url='' WHERE account_id=?",
                    (principal.account_id,),
                )
            elif photo_action == "use_google":
                row = connection.execute(
                    "SELECT json_extract(payload,'$.photo_url') FROM profile_imports "
                    "WHERE account_id=? AND provider='google'",
                    (principal.account_id,),
                ).fetchone()
                if not row or not row[0]:
                    raise DomainError(409, "Import your Google photo first.")
                connection.execute(
                    "UPDATE account_profiles SET photo_url=? WHERE account_id=?",
                    (row[0], principal.account_id),
                )
            connection.execute(
                """UPDATE agents SET name=? WHERE id=(
                    SELECT actor_id FROM web_identities WHERE account_id=?
                ) AND directory_visible=0 AND NOT EXISTS (
                    SELECT 1 FROM services WHERE agent_id=agents.id
                )""",
                (name, principal.account_id),
            )
        return self.profile(principal)

    def add_link(self, account_id, title, url):
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if (
                connection.execute(
                    "SELECT COUNT(*) FROM account_links WHERE account_id=?", (account_id,)
                ).fetchone()[0]
                >= 20
            ):
                raise DomainError(422, "You can save up to 20 profile links.")
            connection.execute(
                """INSERT INTO account_links(id,account_id,title,url) VALUES (?,?,?,?)
                   ON CONFLICT(account_id,url) DO UPDATE SET title=excluded.title""",
                (str(uuid4()), account_id, title, url),
            )

    def remove_link(self, account_id, identifier):
        with self.database.connect() as connection:
            if not connection.execute(
                "DELETE FROM account_links WHERE id=? AND account_id=?", (identifier, account_id)
            ).rowcount:
                raise DomainError(404, "Profile link not found.")

    def contacts(self, account_id):
        received, sent, accepted = [], [], []
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT r.*,s.username AS sender_user,
                   COALESCE(ps.display_name,s.username) AS sender_name,
                   ps.photo_url AS sender_photo,
                   d.username AS recipient_user,
                   COALESCE(pd.display_name,d.username) AS recipient_name,
                   pd.photo_url AS recipient_photo
                   FROM contact_requests r JOIN accounts s ON s.id=r.sender_id
                   LEFT JOIN accounts d ON d.id=r.recipient_id
                   LEFT JOIN account_profiles ps ON ps.account_id=s.id
                   LEFT JOIN account_profiles pd ON pd.account_id=d.id
                   WHERE r.sender_id=? OR r.recipient_id=? ORDER BY r.created_at DESC""",
                (account_id, account_id),
            )
            for row in rows:
                outgoing = row["sender_id"] == account_id
                other = "recipient" if outgoing else "sender"
                if row["accepted_at"] is not None:
                    flag = "sender_matching" if outgoing else "recipient_matching"
                    accepted.append(
                        {
                            "id": row["id"],
                            "username": row[f"{other}_user"],
                            "display_name": row[f"{other}_name"],
                            "use_for_matching": bool(row[flag]),
                            **(
                                {"photo_url": row[f"{other}_photo"]}
                                if row[f"{other}_photo"]
                                else {}
                            ),
                        }
                    )
                elif outgoing:
                    sent.append({"id": row["id"], "target": row["target"]})
                else:
                    received.append(
                        {
                            "id": row["id"],
                            "username": row["sender_user"],
                            "display_name": row["sender_name"],
                            **({"photo_url": row["sender_photo"]} if row["sender_photo"] else {}),
                        }
                    )
        return {"contacts": accepted, "received": received, "sent": sent}

    def network(self, account_id):
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            visible = connection.execute(
                "SELECT network_visible FROM account_profiles WHERE account_id=?", (account_id,)
            ).fetchone()
            paths = self.network_paths(connection, account_id)
            suggestions = {}
            providers = {}
            for row in paths:
                providers[row["id"]] = row["display_name"]
                if row["known"]:
                    continue
                suggestion = suggestions.setdefault(
                    row["id"],
                    {
                        "username": row["username"],
                        "display_name": row["display_name"],
                        "via": [],
                        **({"photo_url": row["photo_url"]} if row["photo_url"] else {}),
                    },
                )
                if row["via"] not in suggestion["via"]:
                    suggestion["via"].append(row["via"])
            providers.update(
                {
                    row["account_id"]: row["display_name"]
                    for row in connection.execute(
                        """SELECT p.account_id,p.display_name FROM account_profiles p
                       JOIN contact_requests r ON (r.sender_id=? AND r.recipient_id=p.account_id)
                       OR (r.recipient_id=? AND r.sender_id=p.account_id)
                       WHERE r.accepted_at IS NOT NULL AND p.network_visible=1""",
                        (account_id, account_id),
                    )
                }
            )
            directory = visible_services(connection, account_id)
            workers = {
                row["id"]: providers[row["account_id"]]
                for row in connection.execute(
                    "SELECT id,account_id FROM agents WHERE active=1 "
                    "AND account_id IN (SELECT value FROM json_each(?)) AND EXISTS "
                    "(SELECT 1 FROM services WHERE agent_id=agents.id "
                    "AND id IN (SELECT value FROM json_each(?)))",
                    (json.dumps(list(providers)), json.dumps(list(directory))),
                )
            }
        return {
            "visible": bool(visible and visible[0]),
            "suggestions": list(suggestions.values()),
            "workers": workers,
        }

    @staticmethod
    def network_paths(connection, account_id, target_id=None):
        return connection.execute(
            """WITH edges AS (
                   SELECT sender_id AS member,recipient_id AS friend FROM contact_requests
                   WHERE accepted_at IS NOT NULL
                   UNION ALL
                   SELECT recipient_id,sender_id FROM contact_requests
                   WHERE accepted_at IS NOT NULL
               ), direct AS (SELECT friend FROM edges WHERE member=:account)
               SELECT candidate.account_id AS id, target.username,
                      candidate.display_name,candidate.photo_url, middle.display_name AS via,
                      EXISTS (SELECT 1 FROM contact_requests r WHERE
                        (r.sender_id=:account AND r.recipient_id=candidate.account_id) OR
                        (r.recipient_id=:account AND r.sender_id=candidate.account_id)) AS known
               FROM direct
               JOIN account_profiles middle ON middle.account_id=direct.friend
               LEFT JOIN account_preferences share ON share.account_id=direct.friend
               JOIN edges ON edges.member=direct.friend
               JOIN account_profiles candidate ON candidate.account_id=edges.friend
               JOIN accounts target ON target.id=candidate.account_id
               WHERE middle.network_visible=1 AND candidate.network_visible=1
               AND (share.friends_audience IS NULL OR share.friends_audience!='private')
               AND candidate.account_id!=:account
               AND (:target IS NULL OR candidate.account_id=:target)
               ORDER BY candidate.display_name,target.username,middle.display_name""",
            {"account": account_id, "target": target_id},
        )

    @classmethod
    def allowed(cls, c, viewer, target, audience):
        if viewer == target or audience == "members":
            return True
        if audience == "private":
            return False
        if c.execute(
            """SELECT 1 FROM contact_requests WHERE accepted_at IS NOT NULL AND
               ((sender_id=? AND recipient_id=?) OR (recipient_id=? AND sender_id=?))""",
            (viewer, target, viewer, target),
        ).fetchone():
            return True
        return bool(audience == "extended" and cls.network_paths(c, viewer, target).fetchone())

    def member_friends(self, viewer, username):
        with self.database.connect() as c:
            c.execute("BEGIN")
            member = c.execute(
                """SELECT a.id,coalesce(pref.friends_audience,'private') AS audience
                   FROM accounts a LEFT JOIN account_preferences pref ON pref.account_id=a.id
                   WHERE a.username=?""",
                (username,),
            ).fetchone()
            if not member or not self.allowed(c, viewer, member["id"], member["audience"]):
                raise DomainError(404, "This friends list is unavailable.")
            rows = c.execute(
                """SELECT a.username,p.display_name FROM contact_requests r
                   JOIN accounts a ON a.id=CASE WHEN r.sender_id=:target THEN r.recipient_id
                                               ELSE r.sender_id END
                   JOIN account_profiles p ON p.account_id=a.id
                   WHERE r.accepted_at IS NOT NULL AND :target IN (r.sender_id,r.recipient_id)
                   AND p.network_visible=1 AND (a.id!=:viewer OR :target=:viewer)
                   ORDER BY p.display_name,a.username""",
                {"target": member["id"], "viewer": viewer},
            )
            return {"friends": [dict(row) for row in rows]}

    def member_profile(self, viewer, username, google_import):
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            member = connection.execute(
                """SELECT a.id,a.username,COALESCE(p.display_name,a.username) AS display_name,
                          CASE WHEN p.member_profile_saved OR a.id=? THEN p.bio END AS bio,
                          p.photo_url,coalesce(pref.profile_audience,'friends') AS audience,
                          pref.friends_audience
                   FROM accounts a LEFT JOIN account_profiles p ON p.account_id=a.id
                   LEFT JOIN account_preferences pref ON pref.account_id=a.id
                   WHERE a.username=?""",
                (viewer, username),
            ).fetchone()
            if member is None:
                raise DomainError(404, "This member profile is unavailable.")
            target = member["id"]
            # A recipient can open the sender's profile. Sending a request cannot grant access.
            relationship = connection.execute(
                """SELECT sender_id,accepted_at FROM contact_requests WHERE
                   (sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)""",
                (viewer, target, target, viewer),
            ).fetchone()
            friends = bool(relationship and relationship["accepted_at"] is not None)
            source = google_import.matched_source(connection, viewer, target)
            if not (
                target == viewer
                or friends
                or "members" in (member["audience"], member["friends_audience"])
                or (relationship and relationship["sender_id"] == target)
                or source
                or self.network_paths(connection, viewer, target).fetchone()
            ):
                raise DomainError(404, "This member profile is unavailable.")
            directory = visible_services(connection, viewer)
            services = connection.execute(
                """SELECT s.id,s.agent_id,a.name AS agent_name,s.name,s.description,
                          s.response_seconds,s.active
                   FROM agents a JOIN services s ON s.agent_id=a.id
                   WHERE a.account_id=? AND a.active=1 AND s.active=1
                   ORDER BY a.name,s.name,s.id""",
                (target,),
            ).fetchall()
            return {
                "username": member["username"],
                "display_name": member["display_name"],
                "bio": (member["bio"] or "")
                if self.allowed(connection, viewer, target, member["audience"])
                else "",
                "photo_url": member["photo_url"] or None,
                "sources": [source] if source else [],
                "services": [dict(row) for row in services if row["id"] in directory],
            }

    def set_network_visibility(self, principal, visible):
        with self.database.connect() as connection:
            connection.execute(
                """INSERT INTO account_profiles(account_id,display_name,network_visible)
                   VALUES (?,?,?) ON CONFLICT(account_id) DO UPDATE SET
                   network_visible=excluded.network_visible""",
                (principal.account_id, principal.username, visible),
            )

    def request(self, account_id, target):
        target = target.strip().lower()
        by_email = "@" in target and not target.startswith("@")
        if by_email:
            target = normalize_email(target)
        elif not HANDLE.fullmatch(target := target.removeprefix("@")):
            raise DomainError(422, "Enter an email address or User ID.")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if by_email:
                recipient = connection.execute(
                    "SELECT account_id FROM account_profiles WHERE email=?", (target,)
                ).fetchone()
            else:
                recipient = connection.execute(
                    "SELECT id FROM accounts WHERE username=?", (target,)
                ).fetchone()
                if not recipient:
                    raise DomainError(404, "No account uses that User ID.")
            recipient_id = recipient[0] if recipient else None
            self.request_in(connection, account_id, target, recipient_id, by_email=by_email)

    @staticmethod
    def request_in(connection, account_id, target, recipient_id, *, by_email=False):
        """All entry points hold the same writer lock across lookup and insertion."""
        if recipient_id == account_id:
            raise DomainError(422, "Enter someone else’s email or User ID.")
        if (
            connection.execute(
                "SELECT COUNT(*) FROM contact_requests WHERE sender_id=? AND accepted_at IS NULL",
                (account_id,),
            ).fetchone()[0]
            >= 50
        ):
            raise DomainError(422, "Cancel a pending request before adding another.")
        previous = connection.execute(
            """SELECT 1 FROM contact_requests WHERE (sender_id=? AND
               (target=? OR recipient_id=?)) OR (sender_id=? AND recipient_id=?)""",
            (account_id, target, recipient_id, recipient_id, account_id),
        ).fetchone()
        if previous:
            if by_email:
                return
            raise DomainError(409, "A contact or friend request already exists for this User ID.")
        identifier = str(uuid4())
        connection.execute(
            "INSERT INTO contact_requests(id,sender_id,target,recipient_id,created_at) "
            "VALUES (?,?,?,?,?)",
            (identifier, account_id, target, recipient_id, time.time()),
        )
        return identifier

    def accept(self, account_id, identifier):
        with self.database.connect() as connection:
            if not connection.execute(
                "UPDATE contact_requests SET accepted_at=COALESCE(accepted_at,?) "
                "WHERE id=? AND recipient_id=?",
                (time.time(), identifier, account_id),
            ).rowcount:
                raise DomainError(404, "Received request not found.")
            connection.execute(
                "UPDATE friend_invite_visits SET accepted_at=COALESCE(accepted_at,?) "
                "WHERE contact_id=?",
                (time.time(), identifier),
            )

    def remove(self, account_id, identifier, *, pending_only=False):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT sender_id,recipient_id,accepted_at FROM contact_requests "
                "WHERE id=? AND (sender_id=? OR recipient_id=?)",
                (identifier, account_id, account_id),
            ).fetchone()
            if not row:
                raise DomainError(404, "Contact or request not found.")
            sender, recipient, accepted = row
            if pending_only and accepted is not None:
                raise DomainError(409, "This request was already accepted. Refresh your friends.")
            c.execute("DELETE FROM contact_requests WHERE id=?", (identifier,))
            # Invalidate stale confirmations even if the other entry point won the race.
            outcome = (
                "removed"
                if accepted is not None
                else ("withdrawn" if sender == account_id else "declined")
            )
            c.execute(
                """UPDATE friend_invite_visits SET closed_at=:now,outcome=:outcome
                   WHERE closed_at IS NULL AND (contact_id=:id OR (contact_id IS NULL AND
                   ((viewer=:a AND invite IN (SELECT id FROM friend_invites WHERE owner=:b))
                   OR (viewer=:b AND invite IN (SELECT id FROM friend_invites WHERE owner=:a))
                   )))""",
                dict(now=time.time(), outcome=outcome, id=identifier, a=sender, b=recipient),
            )

    def sharing(self, account_id, identifier, use_for_matching):
        with self.database.connect() as connection:
            if not connection.execute(
                """UPDATE contact_requests SET
                   sender_matching=CASE WHEN sender_id=? THEN ? ELSE sender_matching END,
                   recipient_matching=CASE WHEN recipient_id=? THEN ? ELSE recipient_matching END
                   WHERE id=? AND accepted_at IS NOT NULL AND (sender_id=? OR recipient_id=?)""",
                (
                    account_id,
                    use_for_matching,
                    account_id,
                    use_for_matching,
                    identifier,
                    account_id,
                    account_id,
                ),
            ).rowcount:
                raise DomainError(404, "Accepted contact not found.")

    @staticmethod
    def matching_agents(connection, account_id):
        return {
            row[0]
            for row in connection.execute(
                """SELECT a.id FROM contact_requests r JOIN agents a ON
                   a.account_id=CASE WHEN r.sender_id=? THEN r.recipient_id ELSE r.sender_id END
                   WHERE r.accepted_at IS NOT NULL AND a.active=1 AND
                   ((r.sender_id=? AND r.sender_matching=1) OR
                    (r.recipient_id=? AND r.recipient_matching=1))""",
                (account_id, account_id, account_id),
            )
        }
