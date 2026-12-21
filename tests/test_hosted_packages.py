"""Private, bounded text Skill imports through the owner API."""

import json
import zlib
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipInfo

import pytest
from test_hosted import DOC, ROOT, SECRET, act, archive, order, publish, until, workspace
from test_hosted import market as market

REFERENCE = "For duplicate callbacks, correlate by cart and customer number."


@pytest.mark.parametrize(("folder", "compression"), [("", ZIP_STORED), ("checkout/", ZIP_DEFLATED)])
def test_package_is_private_and_runs_after_approval(market, folder, compression):
    author, buyer, requests, replies = market
    package = archive(
        [
            ("__MACOSX/._checkout", b"\xff"),
            (folder + ".DS_Store", b"\x00"),
            (folder + "references/", b""),
            (folder + "references/retry.md", REFERENCE),
            (folder + "SKILL.md", b"\xef\xbb\xbf" + DOC),
            (folder + "examples.txt", "確認顧客的訂單編號"),
        ],
        compression,
    )
    # macOS ditto and zip can store UTF-8 paths with the UTF-8 flag unset.
    package = package.replace(b"examples.txt", "範例01.txt".encode())
    service = publish(author, file=("checkout.ZIP", package, "application/zip"))
    assert workspace(author)["skills"][0]["filename"] == "checkout.ZIP"
    assert not workspace(buyer)["skills"]
    with author.app.state.auth.database.connect() as c:
        sealed = c.execute("SELECT cipher FROM hosted_skills WHERE id=?", (service,)).fetchone()[0]
        assert SECRET.encode() not in sealed and REFERENCE.encode() not in sealed
    job = order(buyer, service).json()["id"]
    assert not requests
    replies.append(json.dumps(dict(type="delivery", body="Use a stable checkout ID.")))
    act(author, job, "approve").raise_for_status()
    until(buyer, job, "delivered")
    prompt = requests[0]["messages"][0]["content"]
    assert (
        prompt.index(DOC.decode()) < prompt.index("references/retry.md") < prompt.index(REFERENCE)
    )
    assert "範例01.txt" in prompt and "確認顧客的訂單編號" in prompt
    assert ".DS_Store" not in prompt and "__MACOSX" not in prompt
    act(buyer, job, "accept").raise_for_status()

    # The existing copy check must cover files beyond the main instructions.
    job = order(buyer, service).json()["id"]
    replies.append(json.dumps(dict(type="delivery", body=REFERENCE)))
    act(author, job, "approve").raise_for_status()
    until(buyer, job, "failed")
    for data in (workspace(author), workspace(buyer), buyer.get(ROOT + "/directory").json()):
        for marker in (SECRET, REFERENCE, "references/retry.md"):
            assert marker not in str(data)


def test_invalid_package_leaves_no_draft(market):
    author, _, requests, _ = market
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
    ]
    for path in (
        "../ref.md",
        "/abs.md",
        "C:/ref.txt",
        "ref\\ref.txt",
        "ref//ref.md",
        "ref/./ref.md",
        "ref\nname.txt",
        "scripts/run.py",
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
        archive([("SKILL.md", b"x" * 262140), ("ref.md", b"abc")]),
        archive([root] + [(f"{i}.md", DOC) for i in range(32)]),
        archive([root] + [(f"ref{i}/", b"") for i in range(64)]),
    ):
        assert (
            author.post(ROOT + "/skills", files={"file": ("private.zip", raw)}).status_code == 413
        )
    assert not workspace(author)["skills"] and not requests


def test_package_boundaries(market):
    author, *_ = market
    limit = 256 * 1024
    root = ("SKILL.md", DOC)
    exact = archive([("SKILL.md", b"x" * limit)])
    url = ROOT + "/skills"
    file = ("x" * 116 + ".zip", exact)
    assert author.post(url, files={"file": file}).status_code == 201
    assert author.post(url, files={"file": ("xx" + file[0], exact)}).status_code == 422
    nested = archive([root] + [(f"references/{i}.TXT", "A") for i in range(31)])
    assert author.post(url, files={"file": ("text.zip", nested)}).status_code == 201
