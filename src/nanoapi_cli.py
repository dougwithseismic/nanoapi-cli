#!/usr/bin/env python3
"""Plan NanoAPI jobs locally. Only an explicit --submit can create a task."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

__version__ = "0.1.0"
SECRET = re.compile(r"nf_[a-zA-Z0-9_-]{20,}")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes unknown arguments in errors. Keep credentials and signed URLs private.
        message = re.sub(r"https?://\S+", "[URL]", SECRET.sub("[redacted]", message))
        super().error(message)


def amount(value):
    try:
        number = Decimal(value)
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite() or number < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative USD amount")
    return number


def read_text(path):
    if str(path) == "-":
        return sys.stdin.read()
    require(path.is_file(), "Input file missing. Check the path or use - for stdin.")
    return path.read_text(encoding="utf-8")


def parse_json(raw):
    def reject_constant(_):
        raise SystemExit("Expected finite numbers in JSON.")

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Duplicate keys in JSON.")
        return obj

    try:
        return json.loads(raw, parse_constant=reject_constant, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise SystemExit("Expected valid JSON. Check your input or the API response.") from None


# USD per image or output second. Offline estimates only. Refresh from /products.
IMAGES = {
    "nano-banana-3": {"1k": "0.0195", "2k": "0.02925", "4k": "0.078", "8k": "0.24375"},
    "nano-banana-2.1": {"1k": "0.04212", "2k": "0.05616", "4k": "0.08424"},
}
VIDEOS = {
    "kling-4.5-preview": {"480p": "0.039", "1080p": "0.0975"},
    "seedance-2.6-flash": {"720p": "0.045", "1080p": "0.09"},
    "seedance-2.6": {"720p": "0.21", "1080p": "0.48", "4k": "0.84"},
}
RATIOS = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def show(value):
    print(SECRET.sub("[redacted]", json.dumps(value, indent=2)), flush=True)


@lru_cache(maxsize=1)
def token():
    value = os.getenv("NANOAPI_API_KEY") or os.getenv("NANOAPI_KEY")
    if not value and sys.platform == "darwin":
        proc = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                "ai.nanoapi.cli",
                "-a",
                "codex",
                "-w",
            ],
            check=False,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode == 0:
            value = proc.stdout.decode().strip()
    require(
        value and re.fullmatch(r"nf_[a-zA-Z0-9_-]+", value),
        "NanoAPI key unavailable. Allow Keychain access or set NANOAPI_API_KEY.",
    )
    return value


def api(path, body=None, nonce=None):
    headers = {
        "Authorization": "Bearer " + token(),
        "Accept": "application/json",
        "User-Agent": f"nanoapi-cli/{__version__}",
    }
    payload = None
    if body is not None:
        require(path == "/tasks" and nonce, "A new task needs an idempotency key.")
        headers.update({"Content-Type": "application/json", "Idempotency-Key": nonce})
        payload = json.dumps(body, allow_nan=False).encode()
    client = http.client.HTTPSConnection("api.nanoapi.ai", timeout=60)
    try:
        client.request("POST" if payload else "GET", "/v1" + path, payload, headers)
        res = client.getresponse()
        raw = res.read()
        if res.status != 200:
            try:
                error = json.loads(raw).get("error") or {}
                detail = [error.get("type"), error.get("param"), res.getheader("X-Request-Id")]
                info = " ".join(str(v) for v in detail if v and re.fullmatch(r"[\w.-]+", str(v)))
            except (ValueError, AttributeError):
                info = ""
            hint = {
                401: "Check the configured API key.",
                402: "Check the balance and key spend limits.",
                429: "Wait for the rate limit to reset.",
            }.get(res.status, "")
            raise SystemExit(
                SECRET.sub(
                    "[redacted]",
                    f"NanoAPI HTTP {res.status} {info} {hint}".strip().replace(
                        token(), "[redacted]"
                    ),
                )
            )
        doc = parse_json(raw)
        require(
            isinstance(doc, dict) and doc.get("code") == 200 and isinstance(doc.get("data"), dict),
            "Unexpected NanoAPI response.",
        )
        return doc["data"]
    finally:
        client.close()


def product(model):
    items = api("/products")["items"]
    if not model:
        return [name for item in items for name in item["models"]]
    for item in items:
        if model in item["models"]:
            return item
    raise SystemExit("Unknown model. See nanoapi models.")


def estimate(body, live):
    model, size = body["model"], body["resolution"]
    units = body["num_outputs"] if model in IMAGES else body["duration"]
    rate = (IMAGES if model in IMAGES else VIDEOS)[model][size]
    if live:
        catalog = product(model)
        require(catalog.get("currency") == "USD", "Expected USD pricing from NanoAPI.")
        rows = [
            r
            for r in catalog["prices"]
            if r["resolution"] == size
            and r.get("model") in (None, model)
            and r.get("mode") in (None, body.get("mode"))
        ]
        require(
            len(rows) == 1 and rows[0].get("unit_price"),
            "Check current prices with nanoapi models MODEL.",
        )
        row = rows[0]
        require(
            row.get("billing_unit") == ("image" if model in IMAGES else "second"),
            "Billing units changed. Check nanoapi models MODEL.",
        )
        rate = row["unit_price"]
    price = Decimal(rate)
    require(price.is_finite() and price >= 0, "Invalid price in NanoAPI catalog.")
    return price * units


def check_url(value):
    note = "Reference media needs a direct public HTTP(S) URL. Local files are never uploaded."
    require(isinstance(value, str) and len(value) <= 4096 and not re.search(r"\s", value), note)
    try:
        u = urlsplit(value)
        require(u.port != 0 and "\\" not in value, note)
    except ValueError:
        raise SystemExit(note) from None
    host = (u.hostname or "").rstrip(".")
    require(u.scheme in ("https", "http") and host and u.username is None, note)
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        require(
            "." in host
            and not host.endswith((".localhost", ".local"))
            and not re.fullmatch(r"[0-9.]+", host),
            note,
        )
    else:
        require(addr.is_global and not addr.is_multicast, note)


def build(a):
    if a.cmd == "run":
        body = parse_json(read_text(a.file))
        require(
            isinstance(body, dict) and isinstance(body.get("model"), str) and body["model"],
            "Expected a JSON task object with a model.",
        )
        require("prompt" not in body or isinstance(body["prompt"], str), "Expected a text prompt.")
        require(re.fullmatch(r"[A-Za-z0-9._-]+", body["model"]), "Invalid model ID.")
        return body
    prompt = (read_text(a.prompt) if a.prompt else a.text).strip()
    require(1 <= len(prompt) <= 8000, "Provide a prompt of 1–8000 characters.")
    sizes = (IMAGES if a.cmd == "image" else VIDEOS)[a.model]
    size = a.resolution or next(iter(sizes))
    require(size in sizes, "Choose a resolution from " + ", ".join(sizes))
    body = {"model": a.model, "prompt": prompt, "resolution": size}
    if a.ref:
        body["image_urls"] = a.ref
    if a.cmd == "image":
        require(len(a.ref) <= 14, "At most 14 reference images.")
        body.update(aspect_ratio=a.aspect, num_outputs=a.count, thinking_level=a.thinking)
        if a.model == "nano-banana-3":
            body["output_format"] = a.format or "png"
            if a.mask is not None:
                require(a.ref, "Pass --ref with the image to mask.")
                body["mask_url"] = a.mask
        else:
            require(not (a.mask or a.format), "--mask and --format require Nano Banana 3.")
        return body
    kling = a.model == "kling-4.5-preview"
    low, high = (3, 45) if kling else (4, 30)
    require(low <= a.seconds <= high, f"Choose {low}–{high} seconds.")
    require(a.start != "" and a.end != "", "Expected a frame URL.")
    require(not a.end or a.start, "--end needs --start.")
    require(not (a.ref and a.start), "Choose reference images or start/end frames.")
    limit = 6 if kling else (10 if a.model.endswith("flash") else 30)
    require(len(a.ref) <= limit, f"At most {limit} reference images.")
    body["duration"] = a.seconds
    if a.start:
        body.update(mode="image_to_video", image_urls=[a.start] + ([a.end] if a.end else []))
        if kling:
            require(not a.aspect, "Kling follows the start frame. Omit --aspect.")
        else:
            body["aspect_ratio"] = a.aspect or "auto"
    else:
        require(a.ref or a.aspect != "auto", "Text to video needs a fixed aspect ratio.")
        body.update(
            mode="reference_to_video" if a.ref else "text_to_video", aspect_ratio=a.aspect or "16:9"
        )
    if a.silent:
        require(
            not kling, "Kling always returns sound. Remove audio after download or use Seedance."
        )
        body["generate_audio"] = False
    return body


def save(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    try:
        tmp.write_text(
            SECRET.sub("[redacted]", json.dumps(data, indent=2)) + "\n", encoding="utf-8"
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def task_id(value):
    require(
        isinstance(value, str) and re.fullmatch(r"tk_[a-zA-Z0-9_-]+", value),
        "Expected a NanoAPI task ID starting with tk_.",
    )
    return value


def summary(task):
    return {
        k: task.get(k) for k in ("id", "model", "status", "created_at", "num_outputs", "billing")
    } | {"error": (task.get("error") or {}).get("type")}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(root, number, item, hashes):
    u = urlsplit(item["url"])
    require(u.scheme == "https" and u.netloc == "cdn.nanoapi.ai", "Unexpected NanoAPI output host.")
    ext = Path(u.path).suffix.lower()
    require(
        ext in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".mp4", ".mov", ".webm"),
        "Unexpected media extension. Inspect the task in NanoAPI.",
    )
    out = root / f"output-{number:02d}{ext}"
    conflict = f"Existing file {out.name} cannot be verified. Move it aside and resume."
    require(not out.is_symlink(), conflict)
    if out.exists():
        require(out.is_file(), conflict)
        if out.name in hashes:
            require(digest(out) == hashes[out.name], conflict)
            return out.name
    tmp = root / (out.name + "." + uuid.uuid4().hex + ".part")
    client = http.client.HTTPSConnection("cdn.nanoapi.ai", timeout=180)
    try:
        # Separate connection, no auth headers or redirects.
        client.request("GET", u.path + ("?" + u.query if u.query else ""))
        res = client.getresponse()
        require(res.status == 200, f"Download HTTP {res.status}. Results expire after 15 days.")
        content_type = (res.getheader("Content-Type") or "").split(";")[0].strip().lower()
        require(
            content_type in ("", "application/octet-stream")
            or content_type.startswith(("image/", "video/")),
            "Unexpected content type. Check NanoAPI Requests.",
        )
        expected = res.getheader("Content-Length")
        with tmp.open("xb") as f:
            shutil.copyfileobj(res, f)
        size = tmp.stat().st_size
        require(
            size and (expected is None or size == int(expected)), "Incomplete download. Use resume."
        )
        fingerprint = digest(tmp)
        # A concurrent resume or a previous version may already have written the original.
        try:
            os.link(tmp, out)
        except FileExistsError:
            require(not out.is_symlink() and out.is_file() and digest(out) == fingerprint, conflict)
        hashes[out.name] = fingerprint
        return out.name
    finally:
        client.close()
        tmp.unlink(missing_ok=True)


def follow(root, ident, wait):
    ticket = root / "request.json"
    deadline = time.monotonic() + wait
    while True:
        task = api("/tasks/" + task_id(ident))
        require(task["id"] == ident, "Mismatched task ID.")
        if not ticket.exists():
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            save(ticket, {"id": ident})
        report = summary(task)
        state = task["status"]
        if state in ("failed", "succeeded"):
            result = root / "result.json"
            if state == "failed":
                save(result, report)
                show(report)
                raise SystemExit(
                    "Task failed. Check the reported error before requesting another take."
                )
            require(task.get("outputs"), "No outputs returned. Check NanoAPI Requests.")
            previous = parse_json(read_text(result)) if result.is_file() else {}
            require(previous.get("id", ident) == ident, "Results belong to a different task.")
            hashes = previous.get("sha256", {})
            report.update(files=[], sha256=hashes)
            for i, item in enumerate(task["outputs"], 1):
                name = download(root, i, item, hashes)
                report["files"].append(name)
                save(result, report)
            show(report)
            return
        require(state in ("queued", "running"), "Unrecognised task state. Check NanoAPI Requests.")
        if time.monotonic() + 15 > deadline:
            show(report)
            print("Still pending. Use nanoapi resume with this job directory.", file=sys.stderr)
            return
        time.sleep(15)


def start(a):
    if a.submit:
        require(
            not a.job.exists() and not a.job.is_symlink(),
            "Use a fresh job directory or nanoapi resume JOB.",
        )
    body = build(a)
    for name, value in body.items():
        require(re.fullmatch(r"[a-zA-Z0-9_]+", name), "Expected valid task field names.")
        require(
            name.lower() not in ("authorization", "api_key", "access_token", "token", "password"),
            "Remove credentials from the task body.",
        )
        if name == "webhook_url":
            require(
                isinstance(value, str) and value.startswith("https://") and len(value) <= 2048,
                "Expected an HTTPS webhook URL of at most 2048 characters.",
            )
        if name.endswith("_urls"):
            require(isinstance(value, list), f"{name} must be an array.")
            for url in value:
                check_url(url)
        elif name.endswith("_url"):
            check_url(value)
    require(
        not SECRET.search(json.dumps(body, allow_nan=False)),
        "Remove credentials from the task body.",
    )
    # Keep prompts and sensitive URLs out of plan output and receipts.
    plan = {
        k: body[k]
        for k in (
            "model",
            "mode",
            "resolution",
            "duration",
            "aspect_ratio",
            "output_format",
            "thinking_level",
            "num_outputs",
            "generate_audio",
        )
        if k in body
    }
    plan["action"] = "submit" if a.submit else "plan"
    if a.cmd == "run":
        plan = {"model": body["model"], "action": plan["action"], "fields": sorted(body)}
    elif a.cmd == "image" and a.mask:
        plan["inpaint"] = True
    if "image_urls" in body:
        plan["images_in"] = len(body["image_urls"])
    if a.cmd != "run":
        live = a.quote or a.submit
        cost = estimate(body, live)
        plan.update(estimate_usd=str(cost), rates="live" if live else "offline")
        if a.max_usd is not None:
            require(
                a.max_usd.is_finite() and cost <= a.max_usd,
                f"Estimate USD {cost} exceeds --max-usd.",
            )
    else:
        plan["estimate_usd"] = None
    if not a.submit:
        show(plan)
        return
    token()
    a.job.mkdir(mode=0o700, parents=True, exist_ok=False)
    nonce = str(uuid.uuid4())
    save(a.job / "plan.json", dict(plan, idempotency_key=nonce))
    if body.get("prompt"):
        (a.job / "prompt.txt").write_text(body["prompt"] + "\n", encoding="utf-8")
    try:
        task = api("/tasks", body, nonce)
        ident = task_id(task["id"])
        save(a.job / "request.json", {"id": ident})
    except (Exception, KeyboardInterrupt, SystemExit):
        print(
            "Check nanoapi status or https://nanoapi.ai/console/tasks before any new submission.",
            file=sys.stderr,
        )
        raise
    if not a.wait:
        show({"id": ident, "status": task["status"], "plan": plan})
        return
    print("Task", ident, file=sys.stderr, flush=True)
    follow(a.job, ident, a.wait)


def resume(a):
    ticket = a.job / "request.json"
    require(
        not a.job.is_symlink()
        and not ticket.is_symlink()
        and not (a.job / "result.json").is_symlink(),
        "Choose a regular job directory and receipt files.",
    )
    if ticket.exists():
        ident = task_id(parse_json(read_text(ticket))["id"])
        require(not a.id or ident == a.id, "This job already belongs to a different task.")
    else:
        require(
            a.id, "No request.json. Find the task with nanoapi status and resume JOB --id tk_..."
        )
        ident = task_id(a.id)
        require(
            not a.job.exists() or (a.job / "plan.json").is_file(),
            "Choose a fresh recovery directory.",
        )
    follow(a.job, ident, a.wait)


def run(argv):
    cli = Parser(
        prog="nanoapi",
        description=__doc__,
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples
  nanoapi image takes/hero --text "A cobalt glass hare" --aspect 16:9
  nanoapi video takes/shot --prompt shots.txt --seconds 6 --quote
  nanoapi resume takes/shot

Use NANOAPI_API_KEY for network requests. Plans work without an account.""",
    )
    cli.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    sub = cli.add_subparsers(dest="cmd", required=True)
    sub.add_parser("balance", help="Read available and frozen USD.")
    sub.add_parser("models", help="List models, or show prices and limits.").add_argument(
        "model", nargs="?"
    )
    sub.add_parser("status", help="Read one task or the latest ten.").add_argument("id", nargs="?")
    for cmd, desc in (
        ("image", "Nano Banana image"),
        ("video", "Kling or Seedance video"),
        ("run", "Custom JSON task, no price estimate"),
        ("resume", "Fetch an existing task"),
    ):
        p = sub.add_parser(cmd, help=desc, allow_abbrev=False)
        p.add_argument("job", type=Path, help="Local job directory")
        p.add_argument(
            "--wait", type=int, default=1200, help="Polling budget in seconds (0 for no waiting)"
        )
        if cmd == "resume":
            p.add_argument("--id", help="Recover a task by ID if request.json is missing")
            continue
        action = p.add_mutually_exclusive_group()
        action.add_argument(
            "--submit", action="store_true", help="Create one billable task. Default is offline."
        )
        if cmd == "run":
            p.add_argument("file", type=Path, help="JSON task body file or - for stdin")
            continue
        action.add_argument(
            "--quote", action="store_true", help="Read current prices without submitting"
        )
        p.add_argument(
            "--max-usd", type=amount, help="Stop if the estimated cost exceeds this amount"
        )
        source = p.add_mutually_exclusive_group(required=True)
        source.add_argument("--text", help="Prompt text")
        source.add_argument("--prompt", type=Path, help="UTF-8 prompt file or - for stdin")
        models = IMAGES if cmd == "image" else VIDEOS
        p.add_argument(
            "--model", choices=models, default=next(iter(models)), help="Default %(default)s"
        )
        p.add_argument(
            "--resolution", type=str.lower, help="Default lowest resolution for the selected model"
        )
        p.add_argument(
            "--ref",
            action="append",
            default=[],
            metavar="URL",
            help="Reference image URL, repeatable",
        )
        if cmd == "image":
            p.add_argument(
                "--aspect",
                default="auto",
                choices=RATIOS + ["auto", "3:2", "2:3", "4:5", "5:4", "4:1", "1:4", "8:1", "1:8"],
            )
            p.add_argument("--count", type=int, choices=range(1, 5), default=1)
            p.add_argument("--thinking", choices=("minimal", "medium", "high"), default="medium")
            p.add_argument("--format", choices=("png", "jpg", "webp", "svg"))
            p.add_argument("--mask", metavar="URL", help="Nano Banana 3 inpainting mask")
        else:
            p.add_argument("--aspect", choices=RATIOS + ["auto"])
            p.add_argument("--seconds", type=int, default=5, help="Default 5")
            p.add_argument("--start", metavar="URL")
            p.add_argument("--end", metavar="URL")
            p.add_argument("--silent", action="store_true", help="Disable Seedance audio")
    a = cli.parse_args(argv)
    if a.cmd == "balance":
        show(api("/balance"))
    elif a.cmd == "models":
        show(product(a.model))
    elif a.cmd == "status":
        show(
            summary(api("/tasks/" + task_id(a.id)))
            if a.id
            else [summary(t) for t in api("/tasks?limit=10")["items"]]
        )
    else:
        require(a.wait >= 0, "Use a nonnegative --wait.")
        (resume if a.cmd == "resume" else start)(a)


def main(argv=None):
    old_umask = os.umask(0o077)
    try:
        token.cache_clear()
        run(argv)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        subprocess.SubprocessError,
        http.client.HTTPException,
        AttributeError,
        IndexError,
    ) as exc:
        raise SystemExit(
            f"{type(exc).__name__}. Check input and connectivity. For existing jobs use nanoapi resume JOB."
        ) from None
    finally:
        os.umask(old_umask)


if __name__ == "__main__":
    main()
