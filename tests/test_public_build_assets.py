from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.workbench.backend.app import BuildAssets


def test_only_versioned_public_scripts_and_styles_are_immutable(tmp_path):
    app = FastAPI()
    app.mount("/assets", BuildAssets(directory=tmp_path))
    client = TestClient(app)
    for name in ("index-f5LFQokc.js", "My.App-D_3-x0fR.css", "index.html", "app.js",
                 "index-f5LFQokc.js.map", "file-f5LFQokc.pdf"):
        (tmp_path / name).write_text("contents")
        url = "/assets/" + name
        response = client.get(url)
        assert response.status_code == 200
        if name in ("index-f5LFQokc.js", "My.App-D_3-x0fR.css"):
            policy = "public, max-age=31536000, immutable"
            assert response.headers["cache-control"] == policy
            again = client.get(url, headers={"If-None-Match": response.headers["etag"]})
            assert again.status_code == 304 and again.headers["cache-control"] == policy
            assert "immutable" not in client.get(url, headers={"Range":"bytes=1000-"}).headers.get("cache-control","")
        else:
            assert "immutable" not in response.headers.get("cache-control", "")
    missing = client.get("/assets/missing-f5LFQokc.js")
    assert missing.status_code == 404 and "immutable" not in missing.headers.get("cache-control", "")
