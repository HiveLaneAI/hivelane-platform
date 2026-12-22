"""Private, bounded Skill trees through the owner API and trusted Fleet boundary."""

import json
import zlib
from base64 import b64decode, b64encode
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipInfo

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_hosted import DOC, ROOT, SECRET, act, archive, order, publish, signup, until, workspace
from test_hosted import market as market

from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.modules.hosted import fleet

REFERENCE = "For duplicate callbacks, correlate by cart and customer number."
SCRIPT = b"def private_helper():\r\n    return 'only available in the package'\r\n"
ASSET = bytes(range(256))


@pytest.fixture
def fleet_market(tmp_path, monkeypatch):
    calls, replies = [], []

    def respond(settings, operation, data, timeout):
        calls.append((operation, data))
        if operation == "assign":
            response = dict(worker_id="kiro-test", runtime="kiro")
            if data.get("require_files"):
                response["files"] = True
            if data.get("require_python"):
                response["python"] = True
            return response
        return dict(worker_id="kiro-test", type="delivery", body=replies.pop(0))

    monkeypatch.setattr(fleet, "_call", respond)
    settings = Settings(
        data_dir=tmp_path,
        password_signup_enabled=True,
        hosted_skill_key=Fernet.generate_key().decode(),
        hosted_fleet_key="test" * 12,
        hosted_fleet_url="http://127.0.0.1:18866",
    )
    with TestClient(create_app(settings)) as client:
        yield signup(client.app, "author"), signup(client.app, "buyer"), calls, replies


@pytest.mark.parametrize(("folder", "compression"), [("", ZIP_STORED), ("checkout/", ZIP_DEFLATED)])
def test_package_is_private_and_runs_after_approval(fleet_market, folder, compression, caplog):
    author, buyer, calls, replies = fleet_market
    main = b"\xef\xbb\xbf" + DOC + b"\r\n"
    files = {
        "references/retry.md": REFERENCE.encode(),
        "references/field.txt": b"cart",
        "references/deep/items.csv": b"qty,price\n2,7\n",
        "scripts/math/calculate.py": SCRIPT,
        "assets/raw/image.bin": ASSET,
        "examples.txt": "確認顧客的訂單編號".encode(),
    }
    package = archive(
        [
            ("__MACOSX/._checkout", b"\xff"),
            (folder + ".DS_Store", b"\x00"),
            (folder + "references/", b""),
            (folder + "SKILL.md", main),
            *((folder + name, data) for name, data in files.items()),
        ],
        compression,
    )
    # macOS ditto and zip can store UTF-8 paths with the UTF-8 flag unset.
    package = package.replace(b"examples.txt", "範例01.txt".encode())
    files["範例01.txt"] = files.pop("examples.txt")
    service = publish(author, file=("checkout.ZIP", package, "application/zip"))
    assert workspace(author)["skills"][0]["filename"] == "checkout.ZIP"
    assert not workspace(buyer)["skills"]
    assert buyer.delete(ROOT + "/skills/" + service).status_code == 404
    with author.app.state.auth.database.connect() as c:
        sealed = c.execute("SELECT cipher FROM hosted_skills WHERE id=?", (service,)).fetchone()[0]
        payload = json.loads(author.app.state.hosted.cipher.decrypt(sealed))
        assert payload["id"] == service and payload["owner"] == workspace(author)["account_id"]
    job = order(buyer, service).json()["id"]
    assert not act(buyer, job, "approve").is_success
    assert calls == [
        ("assign", {"skill_id": service, "require_files": True, "require_python": True})
    ]
    replies.append("Use a stable checkout ID.")
    act(author, job, "approve").raise_for_status()
    until(buyer, job, "delivered")
    operation, turn = calls[-1]
    assert operation == "turn"
    assert set(turn) == {"skill_id", "worker_id", "turn_id", "history", "skill", "files"}
    assert turn["skill"].encode() == main
    assert {k: b64decode(v, validate=True) for k, v in turn["files"].items()} == files
    assert REFERENCE not in str(turn["history"])
    act(buyer, job, "accept").raise_for_status()

    # Guard every source, including script lines, other files' paths and encoded bytes.
    for copy in (
        REFERENCE,
        SCRIPT.decode().splitlines()[1],
        "See references/retry.md for details.",
        b64encode(ASSET).decode(),
    ):
        job = order(buyer, service).json()["id"]
        replies.append(copy)
        act(author, job, "approve").raise_for_status()
        until(buyer, job, "failed")
    assert workspace(buyer)["wallet"]["available"] == 99
    assert workspace(buyer)["wallet"]["held"] == 0
    private = [SECRET, REFERENCE, *files, SCRIPT.decode().splitlines()[1], *turn["files"].values()]
    for data in (
        workspace(author),
        workspace(buyer),
        buyer.get(ROOT + "/directory").json(),
        caplog.text,
    ):
        for marker in private:
            assert marker not in str(data) and marker.encode() not in sealed


def test_local_only_preserves_legacy_text_without_flattening_new_trees(market):
    author, buyer, requests, replies = market
    package = archive([("SKILL.md", DOC), ("references/retry.md", REFERENCE)])
    upload = author.post(ROOT + "/skills", files={"file": ("review.zip", package)})
    assert upload.status_code == 422 and "Fleet" in upload.text
    assert not workspace(author)["skills"] and not requests
    # Pre-upgrade ZIP rows were irreversibly stored as text.
    service = publish(author, file=("review.zip", archive([("SKILL.md", DOC)])))
    legacy = DOC.decode() + "\n\n## Reference file: references/retry.md\n\n" + REFERENCE
    payload = dict(id=service, owner=workspace(author)["account_id"], text=legacy)
    sealed = author.app.state.hosted.cipher.encrypt(json.dumps(payload).encode())
    with author.app.state.auth.database.connect() as c:
        c.execute("UPDATE hosted_skills SET cipher=? WHERE id=?", (sealed, service))
    job = order(buyer, service).json()["id"]
    replies.append(json.dumps(dict(type="delivery", body="Use a stable checkout ID.")))
    act(author, job, "approve").raise_for_status()
    until(buyer, job, "delivered")
    assert requests[0]["messages"][0]["content"].endswith(legacy)


@pytest.mark.parametrize(
    ("file", "capabilities"),
    [
        ("references/private.md", {}),
        ("scripts/run.py", {}),
        ("scripts/run.py", {"files": True}),
        ("scripts/run.py", {"files": True, "python": False}),
        ("scripts/run.py", {"files": True, "python": 1}),
        ("scripts/run.py", {"files": True, "python": "true"}),
    ],
)
def test_fleet_requires_explicit_capabilities(fleet_market, monkeypatch, file, capabilities):
    author, *_ = fleet_market
    assignments = []

    def legacy(settings, operation, data, timeout):
        assignments.append((operation, data))
        return dict(worker_id="kiro-test", runtime="kiro", **capabilities)

    monkeypatch.setattr(fleet, "_call", legacy)
    packed = archive([("SKILL.md", DOC), (file, b"print(1)")])
    response = author.post(ROOT + "/skills", files={"file": ("review.zip", packed)})
    assert response.status_code == 503 and file not in response.text
    assert not workspace(author)["skills"]
    [(operation, sent)] = assignments
    assert operation == "assign"
    assert sent.pop("skill_id")
    assert sent.pop("require_files") is True
    if file.endswith(".py"):
        assert sent.pop("require_python") is True
    assert not sent


def test_invalid_package_leaves_no_draft(fleet_market):
    author, _, requests, _ = fleet_market
    root = ("SKILL.md", DOC)
    link = ZipInfo("reference.txt")
    link.external_attr = 0o120777 << 16
    damaged = archive([root], ZIP_STORED).replace(DOC, b"x" * len(DOC))
    encrypted = bytearray(archive([root]))
    encrypted[encrypted.index(b"PK\x01\x02") + 8] |= 1
    # Invalid central directory sizes must not cause the reader to silently drop text.
    shortened = bytearray(archive([("SKILL.md", b"ABCDEFG")], ZIP_STORED))
    header = shortened.index(b"PK\x01\x02")
    shortened[header + 24] = 5
    # A ZIP could include a valid CRC for the truncated prefix.
    shortened[header + 16 : header + 20] = zlib.crc32(b"ABCDE").to_bytes(4, "little")
    cases = [
        bytes(shortened),
        archive([root])[:-7],
        archive([root, ("a//b.md", DOC)]),
        archive([root, ("../", b"")]),
        archive([root, ("repeated/", b""), ("REPEATED/", b"")]),
        archive([root, ("bad\x7f.txt", DOC)]),
        archive([root, ("private.txt", b"Bad\x7fdata")]),
        archive([root, ("a.md", DOC)]).replace(b"a.md", b"\x00.md"),
        b"not a zip",
        damaged,
        bytes(encrypted),
        archive([]),
        archive([("skill.md", DOC)]),
        archive([("a/b/SKILL.md", DOC)]),
        archive([("a/SKILL.md", DOC), ("other.txt", DOC)]),
        archive([root, ("nested/SKILL.md", DOC)]),
        archive([root, ("A.txt", DOC), ("a.txt", DOC)]),
        archive([root, ("abc.md", DOC), ("abc.md/ref.txt", DOC)]),
        archive([root, (link, "../SKILL.md")]),
        archive([("SKILL.md", b" ")]),
        archive([root, ("reference.md", b"api_key=synthetic")]),
        archive([root, ("reference.txt", b"\xff")]),
        archive([root, ("reference.txt", b"\x00")]),
        archive([root, ("scripts/run.py", b"\xff")]),
        archive([root, ("scripts/run.py", b"password=synthetic")]),
        archive([root, ("assets/raw", b"password=synthetic")]),
        archive([root, ("references/data.csv", b"\x00")]),
        archive([root, ("assets/e\u0301.bin", b"a"), ("assets/É.bin", b"b")]),
    ]
    for path in (
        "../ref.md",
        "/abs.md",
        "C:/ref.txt",
        "ref\\ref.txt",
        "ref//ref.md",
        "ref/./ref.md",
        "ref\nname.txt",
        ("回" * 84) + ".txt",  # 256 bytes per segment
        "run.py",
        "scripts/run.sh",
        "references/run.py",
        "assets/../run.py",
        "image.jpg",
        "private.zip",
    ):
        cases.append(archive([root, (path, DOC)]))

    for raw in cases:
        reply = author.post(ROOT + "/skills", files={"file": ("private.zip", raw)})
        assert reply.status_code == 422, reply.text
        assert SECRET not in reply.text and "synthetic" not in reply.text
    for raw in (
        b"x" * 262145,
        archive([("SKILL.md", b"x" * 262145)]),
        archive([("SKILL.md", b"x" * 262140), ("ref.md", b"abcde")]),
        archive([root] + [(f"{i}.md", DOC) for i in range(32)]),
        archive([root] + [(f"ref{i}/", b"") for i in range(64)]),
    ):
        assert (
            author.post(ROOT + "/skills", files={"file": ("private.zip", raw)}).status_code == 413
        )
    assert not workspace(author)["skills"] and not requests


def test_package_boundaries(fleet_market):
    author, *_ = fleet_market
    limit = 256 * 1024
    root = ("SKILL.md", DOC)
    exact = archive([("SKILL.md", b"x" * limit)])
    url = ROOT + "/skills"
    file = ("x" * 116 + ".zip", exact)
    assert author.post(url, files={"file": file}).status_code == 201
    assert author.post(url, files={"file": ("xx" + file[0], exact)}).status_code == 422
    exact = archive([("SKILL.md", b"x" * (limit - 3)), ("assets/image", b"abc")])
    assert author.post(url, files={"file": ("full.zip", exact)}).status_code == 201
    nested = archive([root] + [(f"references/{i}.TXT", "A") for i in range(31)])
    assert author.post(url, files={"file": ("text.zip", nested)}).status_code == 201
