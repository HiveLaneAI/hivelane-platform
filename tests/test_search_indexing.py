from xml.etree import ElementTree

from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app


def test_unconfigured_site_does_not_advertise_a_sitemap(pilot):
    client, _, _ = pilot
    assert "Disallow: /" in client.get("/robots.txt").text
    assert client.get("/sitemap.xml").status_code == 404


def test_public_pages_can_be_indexed_without_exposing_workspace(tmp_path, monkeypatch, web_dir):
    origin = "https://agents.example.org"
    monkeypatch.setenv("HIVELANE_SITE_ORIGIN", origin + "/")
    monkeypatch.setenv("HIVELANE_WEB_DIR", str(web_dir))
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
        assert "frame-ancestors 'none'" in public.headers["content-security-policy"]
        assert public.headers["cache-control"] == "no-store"
        assert "x-robots-tag" not in public.headers
    for path in ("/app", "/sign-in", "/account/google/callback", "/api/account/contacts"):
        assert client.get(path).headers["x-robots-tag"] == "noindex"


def test_api_without_web_assets(pilot):
    client, _, _ = pilot
    assert client.get("/").json()["health"] == "/health"
    assert client.get("/health").status_code == 200
    assert client.get("/assets/app.js").status_code == 404
    assert client.get("/sign-in").status_code == 404


def test_supplied_browser_pages_and_private_branding(tmp_path, web_dir):
    with TestClient(create_app(Settings(data_dir=tmp_path / "data", web_dir=web_dir))) as client:
        for route, page in {
            "/": "landing",
            "/app": "index",
            "/sign-in": "index",
            "/privacy": "privacy",
            "/account/google/callback": "google-callback",
            "/account/facebook/callback": "facebook-callback",
        }.items():
            assert client.get(route).text == f"<title>{page}</title>"
        assert client.get("/assets/app.js").headers["x-robots-tag"] == "noindex"
        assert client.get("/assets/style.css").status_code == 200
        check_brand_assets(client)


def check_brand_assets(client):
    directory = client.app.state.settings.data_dir / "branding"
    directory.mkdir()
    name = "hivelane-lockup-on-light.svg"
    default = client.get("/assets/brand/" + name)
    assert default.is_success and "<svg" in default.text
    sample = '<svg xmlns="http://www.w3.org/2000/svg"><title>Example deployment</title></svg>'
    (directory / name).write_text(sample)
    (directory / "operator-notes.txt").write_text("fixture")
    assert client.get("/assets/brand/" + name).text == sample
    assert client.get("/assets/brand/operator-notes.txt").status_code == 404


def test_compress_static_pages_and_assets_only_when_accepted(tmp_path, web_dir):
    script = b"// Example text for the guest workspace.\n" * 200
    style = b".test { display: block; }\n" * 150
    html = b"<title>Home</title>" + b"<p>Welcome to the workspace</p>" * 80
    (web_dir / "landing.html").write_bytes(html)
    (web_dir / "app.js").write_bytes(script)
    (web_dir / "style.css").write_bytes(style)
    gzip = {"Accept-Encoding": "gzip, deflate, br"}
    with TestClient(create_app(Settings(data_dir=tmp_path / "data", web_dir=web_dir))) as client:
        for path, content in (
            ("/", html),
            ("/assets/app.js", script),
            ("/assets/style.css", style),
        ):
            response = client.get(path, headers=gzip)
            assert response.headers["content-encoding"] == "gzip"
            assert "Accept-Encoding" in response.headers["vary"]
            assert int(response.headers["content-length"]) < len(content)
            assert response.content == content
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["cache-control"] == "no-store"
            for encoding in ("identity", "br, gzip;q=0"):
                plain = client.get(path, headers={"Accept-Encoding": encoding})
                assert "content-encoding" not in plain.headers
                assert plain.content == content

        partial = client.get("/assets/app.js", headers={**gzip, "Range": "bytes=0-799"})
        assert partial.status_code == 206
        assert "content-encoding" not in partial.headers
        assert partial.content == script[:800]
        for path in ("/openapi.json", "/api/auth/session", "/assets/unknown.js"):
            response = client.get(path, headers=gzip)
            assert "content-encoding" not in response.headers
            assert response.headers["cache-control"] == "no-store"
