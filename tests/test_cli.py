import contextlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import nanoapi_cli as n


# Minimal /products contract. Use independent rates to check quotes against fixture values.
def listing(model, unit, prices):
    return {
        "currency": "USD",
        "models": [model],
        "prices": [
            {"resolution": res, "billing_unit": unit, "unit_price": rate}
            for res, rate in prices.items()
        ],
    }


products = [
    listing(
        "nano-banana-3", "image", {"1k": "0.0195", "2k": "0.02925", "4k": "0.078", "8k": "0.24375"}
    ),
    listing("nano-banana-2.1", "image", {"1k": "0.04212", "2k": "0.05616", "4k": "0.08424"}),
    listing("kling-4.5-preview", "second", {"480p": "0.039", "1080p": "0.0975"}),
    listing("seedance-2.6-flash", "second", {"720p": "0.045", "1080p": "0.09"}),
    listing("seedance-2.6", "second", {"720p": "0.21", "1080p": "0.48", "4k": "0.84"}),
]
KEY = "nf_" + "Z" * 40
URL = "https://cdn.nanoapi.ai/dir/file.png?signature=private"
TK = "tk_fakeid"


def task(status, urls=None):
    return {
        "id": TK,
        "model": "nano-banana-3",
        "status": status,
        "outputs": [{"url": u} for u in urls or []],
        "error": {"type": "invalid_media"} if status == "failed" else None,
        "billing": {"charged": "0.0195" if status == "succeeded" else "0.00"},
        "num_outputs": 1,
    }


class Response(io.BytesIO):
    def __init__(self, body, status=200, extra=0):
        self.status = status
        self.length = str(len(body) + extra)
        super().__init__(body)

    def getheader(self, k):
        return self.length if k == "Content-Length" else None


class FakeConnection:
    def __init__(self, host, timeout):
        self.host = host

    def request(self, method, path, body=None, headers=None):
        headers = headers or {}
        self.call = (self.host, method, path, body, headers)
        calls.append(self.call)

    def getresponse(self):
        host, method, path, body, headers = self.call
        if host == "api.nanoapi.ai":
            assert headers["Authorization"] == "Bearer " + KEY
            if path == "/v1/balance":
                data = {"currency": "USD", "available": "1.00", "frozen": "0.00"}
            elif path == "/v1/products":
                data = {"items": products}
            elif path == "/v1/tasks" and method == "POST":
                assert headers["Idempotency-Key"] and len(headers["Idempotency-Key"]) == 36
                assert KEY.encode() not in body
                if replies and isinstance(replies[0], Response):
                    return replies.pop(0)
                data = task("queued")
            elif path == "/v1/tasks/" + TK and method == "GET":
                data = replies.pop(0)
            elif path == "/v1/tasks?limit=10":
                data = {"items": [task("running")]}
            else:
                raise AssertionError(self.call)
            return Response(json.dumps({"code": 200, "data": data}).encode())
        assert host == "cdn.nanoapi.ai" and not headers and method == "GET"
        return replies.pop(0)

    def close(self):
        pass


@pytest.fixture(autouse=True)
def mock(tmp_path, monkeypatch):
    global calls, replies
    calls, replies = [], []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NANOAPI_API_KEY", KEY)
    monkeypatch.setattr(n.http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(n.time, "sleep", lambda s: None)
    n.token.cache_clear()


def cli(*args, error=False):
    stdout, stderr = io.StringIO(), io.StringIO()
    with (
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
        patch.object(sys, "argv", ["nanoapi", *args]),
    ):
        if error:
            with pytest.raises(SystemExit) as exc:
                n.main()
            assert exc.value.code
            assert KEY not in str(exc.value)
        else:
            n.main()
    s = stdout.getvalue() + stderr.getvalue()
    assert KEY not in s and "signature=private" not in s
    return stdout.getvalue()


def posts():
    return [c for c in calls if c[1] == "POST"]


@pytest.mark.parametrize(
    "spec",
    [
        "image j --text A --sub",
        "image j --text A --s",
        "image j --text A --submit --quote",
        "video j --text A --seconds 46",
        "video j --text A --end https://example.com/1.png",
        "video j --text A --start /tmp/frame.png",
        "video j --text A --start https://127.0.0.1/p.png",
        "image j --text A --mask https://example.com/m.png",
        "image j --text A --count 0",
        "image j --text A --ref data:image/png;base64,hi",
        "image j --text A --ref http://localhost/test",
        "video j --text A --start https://test.com/a --ref https://test.com/b",
        "video j --text A --silent",
        "image j --text A --model nano-banana-2.1 --resolution 8k",
        "resume j --id tk_x/../../balance",
        "video j --text A --aspect auto",
        "image j --text " + KEY,
        "image j --text A --max-usd NaN",
    ],
)
def test_bad(spec):
    cli(*spec.split(), error=True)
    assert not calls and not Path("j").exists()


def test_offline():
    Path("p.txt").write_text("Prompt")
    result = json.loads(
        cli("image", "j", "--prompt", "p.txt", "--count", "4", "--resolution", "2K", "--ref", URL)
    )
    assert result["estimate_usd"] == "0.11700"
    assert not n.token.cache_info().currsize and not calls and not Path("j").exists()


def test_catalog_estimates():
    for model, rates in (n.IMAGES | n.VIDEOS).items():
        for size in rates:
            spec = [
                "image" if model in n.IMAGES else "video",
                "j",
                "--text",
                "hello",
                "--model",
                model,
                "--resolution",
                size,
            ]
            assert (
                json.loads(cli(*spec))["estimate_usd"]
                == json.loads(cli(*spec, "--quote"))["estimate_usd"]
            )
    assert not posts() and all(c[2] == "/v1/products" for c in calls)


def test_guard():
    cli("video", "j", "--text", "a", "--max-usd", "0.05", "--submit", error=True)
    assert len(calls) == 1 and not posts() and not Path("j").exists()


def test_roundtrip():
    args = [
        "image",
        "j",
        "--text",
        "take",
        "--ref",
        URL,
        "--format",
        "webp",
        "--count",
        "2",
        "--submit",
        "--wait",
        "0",
    ]
    cli(*args)
    assert len(posts()) == 1
    assert json.loads(posts()[0][3]) == {
        "image_urls": [URL],
        "model": "nano-banana-3",
        "prompt": "take",
        "output_format": "webp",
        "resolution": "1k",
        "aspect_ratio": "auto",
        "num_outputs": 2,
        "thinking_level": "medium",
    }
    cli(*args, error=True)
    for f in Path("j").glob("*"):
        assert KEY not in f.read_text() and "signature=private" not in f.read_text()
    urls = [URL.replace(".png", ".webp"), URL.replace("file.png", "file2.webp")]
    replies.extend(
        [task("running"), task("succeeded", urls), Response(b"ok"), Response(b"short", extra=2)]
    )
    cli("resume", "j", error=True)
    assert Path("j/output-01.webp").read_bytes() == b"ok"
    assert not Path("j/output-02.webp").exists() and not list(Path("j").glob("*.part"))
    replies.extend([task("succeeded", urls), Response(b"done")])
    cli("resume", "j")
    assert len(posts()) == 1 and not replies
    assert Path("j/output-02.webp").read_bytes() == b"done"
    assert json.loads(Path("j/result.json").read_text())["billing"]["charged"] == "0.0195"


def test_failure():
    replies.append(task("failed"))
    assert "invalid_media" in cli("resume", "j", "--id", TK, error=True)
    assert not posts()


def test_failed_post():
    replies.append(
        Response(
            json.dumps({"error": {"type": "insufficient_balance"}, "message": KEY}).encode(), 402
        )
    )
    cli("video", "j", "--text", "x", "--submit", error=True)
    assert len(posts()) == 1 and not Path("j/request.json").exists()
    assert TK in cli("status")
    replies.append(task("queued"))
    cli("resume", "j", "--id", TK, "--wait", "0")
    assert len(posts()) == 1


def test_other_host():
    replies.append(task("succeeded", ["https://cdn.nanoapi.ai.example.com/a.png"]))
    cli("resume", "j", "--id", TK, error=True)
    assert len(calls) == 1


def test_custom():
    body = {
        "model": "genjutsu-1.0",
        "mode": "motion_control",
        "image_urls": [URL],
        "video_url": "https://example.com/v.mp4",
        "resolution": "720p",
    }
    Path("task.json").write_text(json.dumps(body))
    cli("run", "j", "task.json")
    assert not calls
    cli("run", "j", "task.json", "--submit", "--wait", "0")
    assert json.loads(posts()[0][3]) == body


def test_videos():
    for i, opts in enumerate(
        [
            [],
            ["--ref", URL],
            ["--start", URL, "--end", URL],
            ["--model", "seedance-2.6-flash", "--silent", "--start", URL],
        ]
    ):
        cli("video", str(i), "--text", "fly", "--submit", "--wait", "0", *opts)
    t, r, k, s = [json.loads(c[3]) for c in posts()]
    assert t["mode"] == "text_to_video" and t["aspect_ratio"] == "16:9" and t["duration"] == 5
    assert r["mode"] == "reference_to_video" and r["image_urls"] == [URL]
    assert (
        k["mode"] == "image_to_video" and "aspect_ratio" not in k and k["image_urls"] == [URL, URL]
    )
    assert s["aspect_ratio"] == "auto" and s["generate_audio"] is False


def test_bad_recovery_id_does_not_lock_job():
    replies.append(task("running"))
    with patch.object(n, "api", side_effect=SystemExit("Not found")):
        cli("resume", "j", "--id", "tk_typo", error=True)
    assert not Path("j").exists()
    cli("resume", "j", "--id", TK, "--wait", "0")
    assert json.loads(Path("j/request.json").read_text())["id"] == TK
    assert not posts()


def test_commands_are_read_only():
    assert json.loads(cli("balance"))["available"] == "1.00"
    assert json.loads(cli("models")) == list(n.IMAGES) + list(n.VIDEOS)
    assert json.loads(cli("models", "nano-banana-3")) == products[0]
    cli("models", "missing-model", error=True)
    replies.append(task("running"))
    assert json.loads(cli("status", TK))["status"] == "running"
    assert not posts()


def test_keychain_fallback(monkeypatch):
    monkeypatch.delenv("NANOAPI_API_KEY")
    monkeypatch.delenv("NANOAPI_KEY", raising=False)
    with patch.object(sys, "platform", "darwin"), patch.object(n.subprocess, "run") as query:
        query.return_value.returncode = 0
        query.return_value.stdout = (KEY + "\n").encode()
        cli("balance")
        query.assert_called_once()
        query.return_value.returncode = 44
        cli("balance", error=True)
    assert len(calls) == 1


def test_stdin_does_not_read_credentials(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("A glass hare."))
    with patch.object(n, "token", wraps=n.token) as key:
        result = json.loads(cli("image", "take", "--prompt", "-", "--ref", URL, "--mask", URL))
        key.assert_not_called()
        assert result["inpaint"] and not calls and not Path("take").exists()


@pytest.mark.parametrize(
    "spec",
    [
        "image j --text A --max-usd zero",
        "video j --text A --max-usd -1",
        "image j --text A --max-usd infinity",
        "video j --prompt absent.txt",
        "image j --text A --ref https://example.com:bad/a",
        "image j --text A --ref https://someone:password@example.com/r.png",
        "image j --text A --ref https://example.com/x --ref http://[::1]/x",
        "image j --text A --ref https://example.local/x",
        "image j --text A --resolution 3K",
        "image j --text A --api-key " + KEY,
        "image j --text A --image " + URL,
        "video j --text A --start https://example.com/x --aspect 16:9",
        "video j --text A --seconds 0",
        "video j --text A --model seedance-2.6 --seconds 31",
        "image j --text A --wait -2",
        "run j missing.json",
    ],
)
def test_bad_submit_stays_local(spec):
    cli(*spec.split(), "--submit", error=True)
    assert not calls and not Path("j").exists()


@pytest.mark.parametrize(
    "value",
    [
        "{}",
        '{"model":"m","model":"typo"}',
        '{"model":"m","num_outputs":NaN}',
        '{"model":"m","image_urls":"https://example.com/image.jpg"}',
        "not json",
        '{"model":"m","webhook_url":"http://example.com/hook"}',
        '{"model":"m","api_key":"secret"}',
        '{"model":"m","prompt":42}',
    ],
)
def test_bad_custom_body(value, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(value))
    cli("run", "take", "-", "--submit", error=True)
    assert not calls and not Path("take").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"unit_price": "2.00"},
        {"unit_price": "-1"},
        {"unit_price": "NaN"},
        {"billing_unit": "second"},
        {"unit_price": None},
        {"resolution": "unknown"},
    ],
)
def test_unexpected_or_expensive_price_aborts_before_post(change, monkeypatch):
    for k, v in change.items():
        monkeypatch.setitem(products[0]["prices"][0], k, v)
    cli("image", "j", "--text", "x", "--submit", "--max-usd", "0.20", error=True)
    assert not posts() and not Path("j").exists()


def test_complete_task_returns_one_json_document_and_checks_existing_files():
    replies.extend([task("succeeded", [URL]), Response(b"data")])
    report = json.loads(cli("image", "j", "--text", "x", "--submit", "--max-usd", "0.0195"))
    output = Path("j/output-01.png")
    assert report["id"] == TK and report["files"] == [output.name]
    assert report["sha256"][output.name] == n.digest(output)
    assert report == json.loads(Path("j/result.json").read_text())
    output.write_bytes(b"edited")
    replies.append(task("succeeded", [URL]))
    cli("resume", "j", error=True)
    assert output.read_bytes() == b"edited" and len(posts()) == 1


def test_resume_never_replaces_unrecognized_output():
    posted = json.loads(cli("image", "take", "--text", "x", "--submit", "--wait", "0"))
    assert posted["id"] == TK and posted["status"] == "queued"
    path = Path("take/output-01.png")
    path.write_bytes(b"other")
    replies.extend([task("succeeded", [URL]), Response(b"fresh")])
    cli("resume", "take", error=True)
    assert path.read_bytes() == b"other" and not list(path.parent.glob("*.part"))
    assert len(posts()) == 1


def test_api_redirect_does_not_forward_token():
    replies.append(Response(b"redirect", 302))
    cli("image", "take", "--text", "test", "--submit", error=True)
    assert len(posts()) == 1 and len(calls) == 2
    assert not Path("take/request.json").exists()


def test_drop_during_submission_no_retry():
    def disconnect():
        if calls[-1][1] == "POST":
            raise TimeoutError
        return Response(json.dumps({"code": 200, "data": {"items": products}}).encode())

    with patch.object(FakeConnection, "getresponse", side_effect=disconnect):
        cli("video", "j", "--text", "fly", "--submit", error=True)
    assert (
        json.loads(Path("j/plan.json").read_text())["idempotency_key"]
        == posts()[0][4]["Idempotency-Key"]
    )
    cli("resume", "j", error=True)
    assert len(posts()) == 1


def test_wrong_ticket_does_not_contact_nanoapi():
    Path("j").mkdir()
    Path("j/request.json").write_text(json.dumps({"id": TK}))
    cli("resume", "j", "--id", "tk_other", error=True)
    assert not calls


def test_download_declines_html():
    res = Response(b"<html>Error</html>")
    res.getheader = lambda name: "text/html" if name == "Content-Type" else None
    replies.extend([task("succeeded", [URL]), res])
    cli("resume", "j", "--id", TK, error=True)
    assert not Path("j/output-01.png").exists() and not posts()


def test_interrupt_has_standard_exit_status():
    with patch.object(n, "run", side_effect=KeyboardInterrupt), pytest.raises(SystemExit) as exc:
        n.main(["balance"])
    assert exc.value.code == 130


def test_module_entry_point():
    import runpy

    with patch.object(sys, "argv", ["nanoapi", "--version"]), pytest.raises(SystemExit) as exc:
        runpy.run_path(n.__file__, run_name="__main__")
    assert exc.value.code == 0
