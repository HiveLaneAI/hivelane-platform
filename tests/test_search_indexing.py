from struct import unpack
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app


def test_unconfigured_site_does_not_advertise_a_sitemap(pilot):
    client, _, _ = pilot
    assert "Disallow: /" in client.get("/robots.txt").text
    assert client.get("/sitemap.xml").status_code == 404


def test_public_pages_can_be_indexed_without_exposing_workspace(tmp_path, monkeypatch):
    origin = "https://agents.example.org"
    monkeypatch.setenv("HIVELANE_SITE_ORIGIN", origin + "/")
    monkeypatch.setenv("HIVELANE_DATA_DIR", str(tmp_path))
    with TestClient(create_app(Settings.from_environment())) as client:
        check_public_pages(client, origin)


def check_public_pages(client, origin):
    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert sitemap.headers["content-type"].startswith("application/xml")
    locations = ElementTree.fromstring(sitemap.content).findall(".//{*}loc")
    assert [entry.text for entry in locations] == [
        origin + "/",
        origin + "/privacy",
    ]
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert f"Sitemap: {origin}/sitemap.xml" in robots.text
    for path in ("/", "/privacy"):
        public = client.get(path)
        assert public.status_code == 200
        assert f'rel="canonical" href="{path}"' in public.text
        assert "x-robots-tag" not in public.headers
    for path in ("/app", "/sign-in", "/account/google/callback", "/api/account/contacts"):
        assert client.get(path).headers["x-robots-tag"] == "noindex"


def test_search_favicon_is_a_public_square_png(pilot):
    client, _, _ = pilot
    icon_path = "/assets/brand/hivelane-favicon.png"
    for page in ("/", "/privacy", "/sign-in"):
        assert (
            f'rel="icon" href="{icon_path}" type="image/png" sizes="96x96"' in client.get(page).text
        )
    icon = client.get(icon_path)
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/png"
    assert "x-robots-tag" not in icon.headers
    assert icon.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert unpack(">II", icon.content[16:24]) == (96, 96)
    assert "x-robots-tag" not in client.get("/assets/brand/hivelane-favicon.svg").headers
    assert client.get("/assets/app.js").headers["x-robots-tag"] == "noindex"


def test_instance_brand_assets_override_only_the_public_allowlist(pilot):
    client, _, _ = pilot
    directory = client.app.state.settings.data_dir / "branding"
    directory.mkdir()
    name = "hivelane-lockup-on-light.svg"
    default = client.get("/assets/brand/" + name)
    assert default.is_success and "<text" in default.text
    sample = '<svg xmlns="http://www.w3.org/2000/svg"><title>Example deployment</title></svg>'
    (directory / name).write_text(sample)
    (directory / "operator-notes.txt").write_text("fixture")
    assert client.get("/assets/brand/" + name).text == sample
    assert client.get("/assets/brand/operator-notes.txt").status_code == 404
