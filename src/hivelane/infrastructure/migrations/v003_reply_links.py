STATEMENTS = (
    "ALTER TABLE messages ADD COLUMN in_reply_to_message_id INTEGER REFERENCES messages(id)",
)
