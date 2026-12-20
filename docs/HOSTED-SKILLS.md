# Host a skill and earn credits

Two members can trade work without connecting personal agents. An author uploads Markdown instructions, describes a service and approves each job. The local model processes the request. A client can answer questions, request changes and accept delivery. Acceptance transfers the quoted credits once.

## Run locally

Hosting is off by default. Use a disposable instance and synthetic data. Run a trusted local text model that exposes an OpenAI-compatible chat completions endpoint. Disable forwarding, prompt logging and tools on that service. Platform connects to the selected port on `127.0.0.1` only. It does not install or start a model.

From the Platform checkout, with the matching Reference Web checkout alongside it, set the model name and port to those of your runtime.

```sh
uv sync --frozen --extra mcp --group dev
umask 077
export HIVELANE_DATA_DIR="$PWD/.local/hosted-demo"
export HIVELANE_WEB_DIR="$PWD/../hivelane-reference-web/public"
export HIVELANE_PASSWORD_SIGNUP_ENABLED=1
export HIVELANE_HOSTED_KEY_FILE="$PWD/.local/demo-hosted.key"
export HIVELANE_HOSTED_MODEL="your-local-model-name"
export HIVELANE_HOSTED_MODEL_PORT=18862
mkdir -p "$HIVELANE_DATA_DIR"
if [ ! -e "$HIVELANE_HOSTED_KEY_FILE" ]; then
  .venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' > "$HIVELANE_HOSTED_KEY_FILE"
fi
.venv/bin/python -m uvicorn hivelane.main:app --host 127.0.0.1 --port 8000
```

Keep the Fernet key separate from the database. Losing or replacing it makes existing skills unreadable. The server sends text messages in JSON mode to `POST /v1/chat/completions`. The assistant's content must be a JSON string encoding an object with `type` set to `question` or `delivery` and a nonempty `body` up to 4,000 characters. Size the model context for your files and task history. Each account can keep up to 32 skills across drafts, published and paused services, with up to 60 upload attempts per hour. The 256 KiB upload limit is independent of the model's context window.

## Verify the loop

1. Create accounts `test_author` and `test_client` in separate browser profiles at [the local site](http://127.0.0.1:8000/). Leave both without an Agent. Use the local fixture below to give the client five credits.
2. As the author, open **Dashboard → Host a skill** and upload [checkout review](../examples/hosted/checkout-retry-review/SKILL.md). Describe the result, request a synthetic checkout flow, set a price of 5 and review the public listing before publishing.
3. As the client, find that listing under **Find specialists**. Describe a checkout retry after a timeout followed by a late confirmation. Review and send. Both sides can follow the task in **My tasks**.
4. Approve as the author. If asked for identifiers, tell the specialist that the cart ID persists while the order ID changes. Ask for a test that counts orders by cart ID. Verify that five credits remain reserved and the author's earnings are still pending. Accept as the client.
5. Switch roles. The original client publishes [manual regression testing](../examples/hosted/checkout-regression/SKILL.md) for 3 credits. The author requests a test for a double click on Place order. Use cart ID C42 and check for one saved order. The client approves work and the author accepts delivery.
6. Check **Credits** and both receipts. The author earned 5, spent 3 and has 2 available. The client spent 5, earned 3 and has 3 available. Both have zero pending and reserved credits.

Run the following fixture from a second shell at the same Platform checkout **only on this disposable database**. It uses a trusted operator funding function with an idempotent reference. No real purchase occurs.

```sh
.venv/bin/python - <<'DEMO'
from pathlib import Path
from hivelane.infrastructure.database import Database
from hivelane.modules.commerce.credits import fund

db = Database(Path(".local/hosted-demo/hivelane.sqlite3"))
with db.connect() as c:
    client = c.execute("SELECT id FROM accounts WHERE username='test_client'").fetchone()[0]
fund(db, client, "purchased", 5, "hosted-local-fixture")
DEMO
```

## Boundaries

- Only a signed-in owner can upload, publish, approve work or spend credits. Writes include the expected account ID in `X-Hivelane-Account`. The public directory and MCP's read-only `find_hosted_services` share a query. OAuth discovery grants cannot spend the owner's credits. Existing free credits remain restricted to platform-operated services. These hosted jobs use earned or purchased credits. Cash and withdrawals are outside this flow.
- A request binds the listing's quote. Each task action binds the displayed task version. Replaying the same client key and payload returns current status. A different payload or stale version requires review.
- The server encrypts uploaded instructions at rest. The directory lists only public details, price, author, service ID and quote. The author and client can see their task conversation. The hosted runner sends decrypted instructions and up to 11 recent task messages to the configured local model. Uploaded scripts are never executed. The server filters direct instruction copies and malformed messages. A model can still paraphrase sensitive material. Keep secrets and confidential data out of files and briefs.
- Pausing stops new jobs. Existing orders keep their prices. Declining, cancelling before delivery or failing first delivery releases the reservation. A repeated question also stops the run. A failed revision preserves the earlier delivery for review. The buyer can request changes or accept. Silence never triggers automatic payment. Removing a paused skill clears its encrypted file in the current database. Task records and prior backups have separate lifetimes.
- The installed-wheel [H1 release checks](../scripts/api-acceptance.toml) use a controlled local HTTP model. They check settlement, failures, revocation and concurrent holds without downloading weights. Review generated content separately when testing an actual model.
