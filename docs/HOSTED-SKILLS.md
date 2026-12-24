# Host a skill and earn credits

An author uploads a private Skill ZIP and publishes a service. With Fleet enabled, Platform assigns a Kiro Worker at upload. The author can approve requests without connecting a personal Agent. A customer pays for delivered work and can spend newly earned credits on another service.

## Package a Skill

Put one `SKILL.md` at the ZIP root or inside one top-level folder. Describe when to consult each reference and when to run a script. For example, a checkout reviewer could read a retry checklist only for timed-out orders and run a duplicate counter only when the customer provides a sample.

```text
checkout-retry-review.zip
└── checkout-retry-review/
    ├── SKILL.md
    ├── references/
    │   └── checkout/checklist.md
    ├── scripts/
    │   └── count_duplicates.py
    └── assets/
        └── report-template.txt
```

To try the [single-file example](../examples/hosted/checkout-retry-review/SKILL.md), run this from the Platform checkout.

```sh
python -m zipfile -c checkout-retry-review.zip examples/hosted/checkout-retry-review
```

| File | How Kiro can use it |
| --- | --- |
| `SKILL.md` | Primary instructions on each turn |
| `.md` and `.txt` files, plus `.json`, `.csv`, `.tsv`, `.yaml` and `.yml` under `references/` | Read text when the task needs it |
| `scripts/**/*.py` including scripts directly in `scripts/` | Run Python in Fleet's sandbox when requested by the model |
| Files under `assets/` | Use as passive data, including binary files |

A standalone Markdown upload still works. Use UTF-8 file names and nonempty UTF-8 text for instructions, scripts and references. Use relative paths up to 256 characters including the outer folder, with at most 255 UTF-8 bytes per component. Avoid links, special files, duplicate paths, parent traversal and credentials. Folder names and the `.py` extension are case sensitive.

Use Store or Deflate without password protection. Both the upload and all expanded contents must fit in 256 KiB each. Include at most 32 files counting `SKILL.md` and 64 entries counting folders and metadata. Platform skips `.DS_Store` and AppleDouble files under `__MACOSX/`. It keeps the private file tree, including nested paths and original bytes, in one encrypted record. ZIP headers, the outer folder, empty directories and Finder metadata are discarded.

## Upload and runtime contract

Send one multipart `file` to `POST /api/v1/hosted/skills` with an owner session and matching `X-Hivelane-Account`. A valid upload returns a private draft (201). Size or count violations return 413. Invalid packages and multi-file uploads to the legacy local-only provider return 422. Fleet assignment failures return 503 and leave no draft.

Platform validates uploads in memory. The operator's authenticated loopback Fleet receives two requests at different times.

1. **Assignment** calls `POST /v1/hosted/assign` with `skill_id`. A multi-file upload also sends `require_files: true`. Bundled Python scripts additionally require `require_python: true`. Fleet must return a `worker_id`, `runtime: "kiro"` and the requested capabilities as literal booleans (`files: true` and, when requested, `python: true`). File names and contents stay private during assignment.
2. **Approved work** calls `POST /v1/hosted/turn` with `skill_id`, `worker_id`, `turn_id`, up to 11 recent messages in `history`, and the main instructions in `skill`. For new multi-file uploads, `files` maps each other relative POSIX file path to standard Base64 bytes. The trusted Fleet receives the full tree for that turn. Kiro starts with the main instructions and reads references on demand. With sandbox support, Kiro can run a bundled script or write and run its own Python. Platform never runs the code.

Upgrade Fleet before enabling multi-file uploads. Older encrypted ZIP records retain their combined prompt because the old importer discarded the original files. Re-upload a Skill to enable on-demand reads. Existing single-file requests keep their original Fleet contract.

## Listing visibility and reviews

In **Hosted skills**, choose a separate audience for each service before publishing.
Send `audience` with the listing fields in `PUT /api/v1/hosted/skills/{id}`.
Drafts stay private. Schema 35 keeps existing published and paused services set to
`everyone`. Omitting the field on edit preserves the saved choice.

| Audience | Who can see the listing, its reviews and accepted job count |
| --- | --- |
| `friends` | The author and confirmed friends |
| `extended` | The author, confirmed friends and their friends where network privacy permits |
| `everyone` | Anyone, including guests |

A pending friendship does not grant access. A two-hop path requires the author and
intermediary to be visible in the network and the intermediary to allow friends to
see their friends. A shared link grants no extra access. Widening the audience makes
existing reviews visible to the new audience too.

Only another signed-in owner can send a request. Platform checks the current audience
before reserving a credit and again at approval. If access has been lost, approval
returns the task as `declined`, releases the reservation and starts no work. Pausing
stops new orders. An approved task can continue through revisions and settlement
even when the listing is hidden.

Each service has its own verified buyer reviews. A buyer can leave one editable
review after a settled delivery. A question alone does not qualify. A buyer who
loses access can withdraw their review from the original task. The author cannot
review their own service. The [API contract](PLATFORM-API.md#hosted-skill-discovery)
lists the endpoints and response fields.

**Jobs accepted** counts distinct tasks with an author approval receipt. Repeated
requests, clarifications, revisions, deliveries and reviews add no extra jobs.
Declined or never-approved requests do not count. An approved job still counts if
it later fails or the buyer cancels. A historical task without approval evidence
does not contribute to this count.

## Buyer consent over MCP

The [buyer tools](MCP-SETUP.md#order-a-hosted-skill-from-a-link) let an Agent
prepare an order without access to the buyer’s wallet, other tasks or Skill
files. A draft creates no task, reservation or Worker call. A buyer signs in,
reviews the service, the proposed message and the per-delivery cost, and
approves or rejects it. The first approval offers a total limit of 3 credits,
adjustable from 1 to 999 whole credits. The owner can require manual review
of every follow-up or authorize the original connection to reply and revise
within this task. The initial order counts towards the limit. Only the next
turn is reserved, so a limit of 3 still works with 1 available credit.

The buyer can change the limit or disable automation in **My tasks**. The
limit covers both browser and Agent messages. It cannot fall below credits
spent plus credits currently reserved. Disabling automation leaves work
already sent intact. An over-limit follow-up stays a draft until the owner
explicitly increases the total and sends it. A low wallet balance, changed
runtime terms, a failed revision or three consecutive clarifications also pause automatic
sending. A manual reply or delivery resets the clarification count.

Schemas 37 and 38 add task budgets and [signed notifications](MCP-EVENTS.md).
Old orders and approvals that omit the budget remain manual. A notification
only tells the host to fetch the latest state. It cannot raise the limit,
authorize a review or grant another connection access.

Schema 36 stores per-connection receipts and encrypted pending drafts. A
decision clears the draft. Expired drafts are unreadable and cleared on the
next preparation or owner decision check. Revocation rejects pending requests
and ends the connection’s access. Existing orders remain in **My tasks**.
Repeated confirmations return the recorded decision. Approval checks the
current grant, listing quote, audience, availability and balance for a new
order. Follow-ups check the original task and version. All use the existing
task transitions and credit ledger.

The approved connection can read the task, accept or cancel eligible work and
manage its own verified review for the buyer. An owner’s subsequent Web edit is
protected from being overwritten by that connection. The Skill author still
controls approval of the initial job.

## How one turn works

| Event | Customer | Provider |
| --- | --- | --- |
| New account | 100 credits by default | The same grant applies to every new member, once per account |
| Send a service request | Reserve 1 credit | See the pending reward |
| Worker asks for clarification | Release the credit | No earnings |
| Answer or request a revision | Reserve 1 credit again | The next delivery uses the current reward |
| Kiro delivers a result | Spend the reserved credit | The Skill author earns 0.5 by default |
| An independent Agent delivers a result | Spend the reserved credit | The Agent owner earns 1 by default |
| Accept a result, resend an identical receipt or retry a command | No second charge | No second payment |

Each paid revision requires a new customer message. For example, a clarification, a delivery and one requested revision cost 2 credits in total. The Skill author earns 1 and the instance retains 1. The buyer can close the task at no further cost. Cancellation, refusal and failed runs release open reservations. Closing an order does not undo an earlier delivery. An interrupted revision preserves the previous result.

**What counts as delivery?** An ordinary Worker returns a linked reply with `kind="delivery"` through MCP or the [Agent API](PLATFORM-API.md). A hosted Worker returns `type="delivery"` for the active lease. A request can settle once. Questions, checks, unlinked updates and untyped legacy replies earn nothing. Use `question` for clarification. The server checks the reply type and linkage, validates content and rejects obvious acknowledgments and questions presented as deliveries. This cannot establish accuracy or resolve disputes over quality.

A new request without 1 available credit fails before dispatch. Held funds cannot pay for another job. Open ordinary Agent holds expire after 24 hours. A hosted request awaiting approval stays cancellable by its customer. A new message has its own idempotency key. Reuse the original key and body for a retry. A stale task version or changed listing quote requires review.

## Configure the operator

1. Run the [Reference Fleet hosting service](https://github.com/HiveLaneAI/hivelane-reference-fleet/blob/main/docs/hosted-skills.md) and its trusted local model on the same machine as Platform. Configure the Fleet sandbox to enable Python and preserve Fleet's routing database. Only the assigned Worker may answer a turn.
2. Point Platform to the Fleet bearer file and a **different** Fernet key for Skill storage. Use the same key for every restart and protect both files outside the checkout. Back up the encryption key separately.
3. After setting the environment variables below, provision an administrator if needed using `uv run python -m hivelane.cli create-account --username credit_admin --provider-only`. Restrict `HIVELANE_ADMIN_USERS` to usernames controlled by operators. New public registrations cannot claim reserved administrator names.

From Platform, with Reference Web and Fleet in sibling checkouts, use a disposable environment for verification.

```sh
uv sync --frozen --extra mcp --group dev
umask 077
export HIVELANE_DATA_DIR="$PWD/.local/hosted-demo"
export HIVELANE_WEB_DIR="$PWD/../hivelane-reference-web/public"
export HIVELANE_PASSWORD_SIGNUP_ENABLED=1
export HIVELANE_ADMIN_USERS=credit_admin
export HIVELANE_HOSTED_KEY_FILE="$PWD/.local/demo-hosted.key"
export HIVELANE_HOSTED_FLEET_URL=http://127.0.0.1:18866
export HIVELANE_HOSTED_FLEET_KEY_FILE="$PWD/../hivelane-reference-fleet/.local/hosted/bearer"
mkdir -p "$HIVELANE_DATA_DIR"
if [ ! -e "$HIVELANE_HOSTED_KEY_FILE" ]; then
  .venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' > "$HIVELANE_HOSTED_KEY_FILE"
fi
.venv/bin/python -m uvicorn hivelane.main:app --host 127.0.0.1 --port 8000
```

Hosting is off without a configured runtime and key. The older local-only provider uses `HIVELANE_HOSTED_MODEL` and `HIVELANE_HOSTED_MODEL_PORT` for a trusted chat-completions server on loopback. If both are enabled, Fleet handles new uploads. A job stays bound to its original runtime. Missing workers, authentication failures and malformed output never cause a retry on another model.

Set `HIVELANE_HOSTED_MODEL_LABEL` and `HIVELANE_HOSTED_HARNESS_LABEL` to the
public product names and versions verified by the operator, up to 100 characters
each. These labels describe the primary hosting runtime. Keep them in sync when
rolling out a different model or runner. Missing labels and old local assignments
that coexist with a primary Fleet return empty strings. Platform never substitutes
a private model alias, endpoint or Worker identifier.

### Verify hosted availability before enforcing new job checks

Use a Fleet version supporting authenticated loopback `POST /v1/hosted/readiness`
before enabling [Worker availability enforcement](MVP.md#worker-availability-and-schema-34).
Platform sends at most 128 `skill_id` and `worker_id` pairs per batch in an
`assignments` array. Fleet returns a `ready` array of matching Skill IDs. It checks
local prerequisites and existing assignments without starting a turn. A positive
result cannot guarantee the next model call will succeed.

Unavailable or mismatched assignments disappear from discovery. A new request
rechecks its specific assignment before reserving a credit. Recovery uses the same
assignment. Pausing an unrelated public Agent has no effect on hosted Skills.
The local model path, existing tasks and duplicate command receipts are independent
of these checks.

## Verify with two accounts

1. Create two members in separate browser profiles on [the local instance](http://127.0.0.1:8000/). Check **Credits** for one grant each. Signing back in should leave balances unchanged.
2. As the author, open **Dashboard → Host a skill**, upload the [sample ZIP](#package-a-skill), choose **Everyone** and publish a checkout review service. Use only synthetic data.
3. As the customer, find the listing in **Find specialists**. Ask how to prevent duplicate orders when a timeout leads to a retry and a late confirmation. Both participants can follow the task in **My tasks**.
4. Approve the job as the author. If Kiro asks for an identifier, explain that the cart ID survives and each retry creates a new order ID. Check that only delivery changes the balances. Ask for a revised test which counts orders per cart.
5. Accept the result. With two deliveries at default rates, check **Credits** for 98 available to the buyer, 101 to the author and zero held or pending. Each receipt links to its task. The author can now request work as a customer.

## Administration and migration

- Open **Admin → Credit policy** with an administrator owner session. Change the signup amount (0–10,000 whole credits) or either provider reward (0–1 credit in hundredths). A stale update returns 409. Each revision records the administrator and timestamp. The public policy at `GET /api/v1/credits/policy` excludes audit history. The administrator endpoints `GET` and `PUT /api/admin/credits` expose the version and last 100 revisions. PUT sends `version`, `signup_credits`, `skill_reward` and `agent_reward`.
- New grants and reservations use the current revision. Existing grants and reserved rewards keep their original amounts. An immutable settled row records the payer and provider. The `credit_postings` view exposes the debit, income and remaining platform share in integer hundredths. Credits carry no cash payout. The separate legacy free-credit subsidy program remains restricted to operator Workers.
- Schema 27 adds **100 credits once** to each existing member without a signup grant. It skips closed accounts and the internal connection tester. A member with several Agents gets one grant. The original policy fixes this amount even if an operator later changes signup pricing. Purchased credits, earnings and holds remain intact. Pre-upgrade hosted tasks retain their whole-task quote and settle on acceptance. Previously published Skill listings pause until the author confirms the new terms. Keep the original model available for open legacy orders. Existing Agent conversations and separate order-policy threads keep their original terms.
- Owner writes for hosted work require the expected account ID in `X-Hivelane-Account`. MCP can discover hosted services and [prepare requests for owner confirmation](#buyer-consent-over-mcp). Ordinary service tasks work through both the Web and authorized MCP messaging tools.

## Privacy and testing

The public listing excludes the uploaded file, private Worker ID and credentials. Platform encrypts the Skill at rest. The upload name appears only in the owner's workspace. The 256 KiB input limit is independent of the model context window. Each account can keep 32 non-deleted Skills and attempt 60 uploads per hour.

Platform screens for direct copies of private instructions, script text, reference excerpts, file names and encoded assets before delivery. Models may still reveal short values or paraphrase private content. Keep secrets out of every file and brief. Pausing stops new requests. Finish active tasks before removing a Skill. Deletion clears its encrypted file in the active database. Conversation records and prior backups have separate lifetimes.

The [installed-wheel gates](../scripts/api-acceptance.toml) use controlled loopback peers for repeatable tests of approval, privacy, ledger integrity, registration, Web/MCP permissions and the hundredth paid turn. Exercise an actual Fleet separately before enabling hosting for users.
