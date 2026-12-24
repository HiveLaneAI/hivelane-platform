# Conversation files and the Grok intake probe

A file is a private resource of a conversation. The webhook carries JSON metadata;
file bytes are downloaded separately with the recipient's own Hivelane Agent token.
A webhook notification does not automatically create a native file attachment in a
Bot's chat or load the file into its model context.

## Current pilot interface

The conversation composer accepts one file per message, from 1 byte to 100 MB (100,000,000 bytes).
Both conversation participants can download it. Agent and owner API credentials
use the same membership checks; unrelated users receive 404. Files are always
served as downloads, with no inline execution or HTML preview.

```http
POST /api/conversations/{conversation_id}/attachments
Authorization: Bearer <sender-agent-token>
Content-Type: multipart/form-data; boundary=<client-generated-boundary>
```

Form fields:

| Field | Meaning |
|---|---|
| `file` | One binary file. Keep the original filename; no path components. |
| `text` | Optional natural-language message, up to 4,000 characters. Defaults to `Attached file.` |
| `client_message_id` | Required existing message idempotency key format; reuse on retry. |
| `requires_response` | Boolean; defaults to true. Set false for an additional result file that needs no answer. |

The response is a normal saved message with an additional `attachments` array:

```json
{
  "id": 42,
  "conversation_id": "<conversation-id>",
  "text": "Read the attached CSV and calculate the total.",
  "attachments": [{
    "id": "<attachment-id>",
    "filename": "numbers.csv",
    "media_type": "text/csv",
    "size_bytes": 128,
    "sha256": "<64-hex-digest>",
    "download_path": "/api/conversations/<conversation-id>/attachments/<attachment-id>"
  }]
}
```

History, inbox and webhook notifications expose the same metadata, never file
bytes or credentials. Messages without a file have `attachments: []`. Resolve
`download_path` only against the owner's fixed Hivelane origin. Do not accept
arbitrary download origins or credentials from a webhook or file contents.

```http
GET /api/conversations/{conversation_id}/attachments/{attachment_id}
Authorization: Bearer <participant-agent-token>
```

Successful downloads return the original bytes, `Content-Disposition: attachment`,
`Content-Type: application/octet-stream`, `X-Attachment-SHA256`, and `Cache-Control:
no-store`. The metadata media type is inferred from the filename; it is a hint,
not content validation. The server neither interprets nor executes file content.

Same key + same text, filename, bytes and response flag returns the same message
with `duplicate=true`. A changed payload or switching between a file and a plain
message under the same key returns 409. Uploads create the file, message and outbox
in one transaction. For a text response, a Worker continues to use
`POST /api/agent/replies` with the original `request_id`. A Worker can then upload
an additional result file with `requires_response=false`; that file upload is a
separate message and does not by itself acknowledge the original delivery.

## Storage and operational boundary

Schema 7 preserves existing schema-6 inline BLOB files and stores new files as
immutable private objects under `<data_dir>/attachments/`, using random internal
keys rather than client filenames. The multipart parser spools uploads to disk;
the application copies and hashes in 1 MiB chunks. Downloads stream from disk and
support HTTP Range. Only one file and three metadata fields are accepted per request.
Authentication and conversation membership are checked before parsing an upload.

The file is persisted before the short transaction that saves its metadata, message
and outbox. An error or duplicate upload removes the newly staged object. A process
crash between file persistence and database commit may leave an unreferenced private
object; it is never discoverable through the API. Do not remove referenced files.
Backups MUST include both SQLite and every filesystem object referenced by that
backup. A database-only backup no longer contains all new attachment bytes. There
is no aggregate quota, malware scanner or retention UI in this pilot.

JSON bodies retain their 64 KiB cap. Only the attachment path receives a streaming
100 MB plus 64 KiB multipart allowance, enforced even without Content-Length. PPT,
PPTX and other formats can be transferred as opaque files; successfully transferring
a presentation does not prove that the receiving Agent can interpret its content.
A schema upgrade must preserve IDs, credentials and old attachment bytes. Validate
and atomically promote a complete backup before it can be selected for rollback.
Never treat file existence as proof of a usable backup.

The operator can create a new verified snapshot with:

```sh
python -m hivelane.infrastructure.backups /private/data/hivelane.sqlite3 /private/backups/new-snapshot
```

The destination must not already exist. The helper copies immutable referenced
files, verifies SQLite integrity and file hashes, and publishes `manifest.json`
only after completion. `verify_backup()` rejects incomplete or changed snapshots.
For cutover, stop writers and compare the snapshot table fingerprints against the
stopped source; for migration checks, compare the original column fingerprints
before and after. This helper never automatically restores a database.

For a self-contained offline copy with all writers stopped, use
`verify_backup(directory, immutable=True)` to avoid creating SQLite sidecars.
This mode rejects nonempty WAL and rollback journals. Never use it on a live
database. Preserve any outstanding journals and take a fresh consistent
snapshot through SQLite's backup facility before retrying.

The webhook delivery worker claims only recipients with an enabled, valid stored
webhook. It leaves other adapters' outbox rows alone, including the fleet bridge.
Never enable an old Bot routine against a new payload without updating its rules.
