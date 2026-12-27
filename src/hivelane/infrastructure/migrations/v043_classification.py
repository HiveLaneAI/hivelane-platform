"""Keep account segmentation as an append-only, versioned admin decision."""

STATEMENTS = (
    """CREATE TABLE classification (
        account_id TEXT NOT NULL REFERENCES accounts(id),
        version INTEGER NOT NULL CHECK(version>0),
        segment TEXT NOT NULL CHECK(segment IN ('pending','external','internal','test')),
        changed_at REAL NOT NULL CHECK(changed_at>0),
        admin_id TEXT NOT NULL REFERENCES accounts(id),
        batch_id TEXT NOT NULL CHECK(length(batch_id) BETWEEN 1 AND 100),
        reason_code TEXT NOT NULL CHECK(reason_code IN ('initial','verified','correction')),
        PRIMARY KEY(account_id,version), UNIQUE(batch_id,account_id)
    ) STRICT, WITHOUT ROWID""",
    # Guard both unique keys against INSERT OR REPLACE, even with recursive_triggers off.
    """CREATE TRIGGER classification_sequence BEFORE INSERT ON classification
       WHEN NEW.version <> 1+coalesce((SELECT max(version) FROM classification
                                     WHERE account_id=NEW.account_id),0)
         OR EXISTS(SELECT 1 FROM classification
                   WHERE batch_id=NEW.batch_id AND account_id=NEW.account_id)
       BEGIN SELECT RAISE(ABORT,'Invalid classification revision'); END""",
    """CREATE TRIGGER classification_update BEFORE UPDATE ON classification
       BEGIN SELECT RAISE(ABORT,'Append classification corrections'); END""",
    """CREATE TRIGGER classification_delete BEFORE DELETE ON classification
       BEGIN SELECT RAISE(ABORT,'Append classification corrections'); END""",
)
