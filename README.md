# NanoAPI CLI

[![CI](https://github.com/dougwithseismic/nanoapi-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/dougwithseismic/nanoapi-cli/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/dougwithseismic/nanoapi-cli)](https://github.com/dougwithseismic/nanoapi-cli/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Plan an image or video, check the price, then download the originals to a local folder. If you close your terminal mid-render, `nanoapi resume` picks up the same task.

An independent command-line client for [NanoAPI](https://nanoapi.ai/docs). Python 3.10+ and the standard library. **Plans are offline by default. Only `--submit` creates a billable task.**

## Why use NanoAPI?

For a 32-second Kling 4.5 Preview text-to-video shot, NanoAPI saves **$3.18 per 1080p take** at the rates below. You can try two different camera angles for $6.24, slightly less than one take on fal.

| Resolution | fal | NanoAPI | Savings vs. fal |
| --- | ---: | ---: | ---: |
| 480p | $1.57 | $1.25 | 20% |
| 1080p | $6.30 | $3.12 | **51%** |

Each row compares one direct render in USD. On December 20, 2026, [fal](https://fal.ai/models/kling/v4.5-preview/text-to-video) listed $0.049/s at 480p and $0.197/s at 1080p. [NanoAPI](https://nanoapi.ai/docs/kling-4-5-preview#pricing) listed $0.039/s and $0.0975/s respectively. Savings use unrounded prices.

Check today’s NanoAPI estimate without submitting a job. This reads the live price catalog and requires an API key.

```sh
nanoapi video takes/benchmark --text "A runner rounds the bend" --seconds 32 --resolution 1080p --quote
```

## Try it without an account

Install the wheel with [uv](https://docs.astral.sh/uv/). You can also use `pipx install` with the same URL.

```sh
uv tool install https://github.com/dougwithseismic/nanoapi-cli/releases/download/v0.1.0/nanoapi_cli-0.1.0-py3-none-any.whl
nanoapi --version
nanoapi video takes/turn --text "A glass hare turns one ear toward the sunrise" --seconds 5
```

The plan uses bundled rates, writes no files and sends nothing. The price is in US dollars.

```json
{
  "model": "kling-4.5-preview",
  "mode": "text_to_video",
  "resolution": "480p",
  "duration": 5,
  "aspect_ratio": "16:9",
  "action": "plan",
  "estimate_usd": "0.195",
  "rates": "offline"
}
```

To run from a source checkout, use `python3 src/nanoapi_cli.py --help`. After installation, `python -m nanoapi_cli` works in the environment containing the package.

## Connect to NanoAPI

Create a key in the [NanoAPI console](https://nanoapi.ai/console/api-keys). Supply it via your secret manager or run the first line below, paste your key at the hidden prompt and press Return. Then run the remaining commands in the same Bash or Zsh session.

```sh
read -rs NANOAPI_API_KEY
printf '\n'
export NANOAPI_API_KEY
nanoapi balance
nanoapi models
nanoapi models nano-banana-3
```

The CLI checks `NANOAPI_API_KEY`, then `NANOAPI_KEY`, then an existing macOS Keychain generic password with service `ai.nanoapi.cli` and account `codex`. Keep keys out of task files, prompts and command arguments.

## Make a take

```sh
nanoapi image takes/hero --text "A cobalt glass hare, rim light, ochre backdrop" --aspect 16:9 --quote
```

`--quote` reads the live catalog without sending the prompt or media URLs. The next command **spends prepaid credit** if the request succeeds. It checks the current estimate again, stops above the given amount and creates one task.

```sh
nanoapi image takes/hero --text "A cobalt glass hare, rim light, ochre backdrop" --aspect 16:9 --max-usd 0.05 --submit
```

`--max-usd` is a local check on the estimate for one request. For an enforced spending limit, set a [key limit](https://nanoapi.ai/console/api-keys). A submitted task cannot be cancelled. Actual charges appear under `billing.charged` in the result.

| Command | Default | Useful options |
| --- | --- | --- |
| `image JOB` | Nano Banana 3, 1k PNG, one image | `--count 1..4`, `--format`, `--mask URL`, `--thinking` |
| `video JOB` | Kling 4.5 Preview, 480p, 5 seconds | `--seconds`, `--start URL`, `--end URL`, `--silent` for Seedance |
| `run JOB FILE` | Custom task JSON | Pass `-` to read standard input |
| `status [ID]` | Latest ten tasks | Supply a task ID for one result |
| `resume JOB` | Poll and download | `--id` to recover a missing task receipt |

Use `nanoapi image --help` or `nanoapi video --help` for model choices and flags. The shortcuts also support Nano Banana 2.1, Seedance 2.6 and Seedance 2.6 Flash. All examples below are plans or reads.

```sh
# Plan a portrait clip without generated audio.
nanoapi video takes/portrait --model seedance-2.6-flash --aspect 9:16 --silent --text "A shaft of light crosses the hare"

# Read a prompt from a file, or pipe one through stdin.
nanoapi video takes/closeup --prompt shots.txt --resolution 1080p --seconds 8
printf '%s\n' 'A glass sculpture on black velvet' | nanoapi image takes/study --prompt - --count 2
```

### Reference media

Use direct HTTP(S) URLs accessible to NanoAPI for the duration of the job. The CLI does not upload local files. Keep signed URLs out of shell history. Use a private JSON file or stdin for sensitive inputs.

- Repeat `--ref URL` in the order referenced in the prompt. Nano Banana and Seedance use `@Image1`. Kling uses `<<<image_1>>>`.
- To control video endpoints, supply `--start URL` and optionally `--end URL`. Kling takes the aspect ratio from the start frame. Reference mode and first/last frame mode are separate.
- For Nano Banana 3 inpainting, use `--ref URL --mask URL`. White marks the area to repaint.

### Other models

Pass the exact [NanoAPI task body](https://nanoapi.ai/docs/tasks/create) to `run`. It checks JSON structure and media URL syntax. Check the model schema, pricing and any webhook destination yourself before adding `--submit`. Custom bodies have no automatic pricing or `--max-usd` check.

```sh
nanoapi run takes/flower - <<'JSON'
{
  "model": "seedance-2.6-flash",
  "mode": "text_to_video",
  "prompt": "A poppy opens in the morning light",
  "resolution": "720p",
  "aspect_ratio": "16:9",
  "duration": 5
}
JSON
```

## Recover a job

Use a fresh directory per submission. Add `--wait 0` to return as soon as the task ID is saved. The default polling budget is 1,200 seconds, with 15 seconds between polls. If the task is still pending, the remote job continues.

```sh
nanoapi status
nanoapi resume takes/hero
```

If submission was interrupted before `request.json` was saved, find the ID in `nanoapi status` or [Requests](https://nanoapi.ai/console/tasks). Run `nanoapi resume takes/hero --id "$TASK_ID"` with that ID. Resume uses GET requests only. The client sends an idempotency key with each submission and never automatically repeats a POST.

A job folder contains the plan, prompt when provided, task ID, result receipt and numbered originals. Each downloaded file gets a SHA-256 checksum in `result.json`. Resume checks saved files and stops if one changed. Move the edited copy aside to fetch the original again. Download within [15 days of completion](https://nanoapi.ai/docs/tasks/get). Keep the entire folder private.

### Scripting

Commands write one JSON value to stdout on success. Progress and diagnostics go to stderr. A pending task can return successfully, so check `status` for `succeeded` before using `files`. A failed render during submit or resume returns a nonzero exit code. The read-only `status` command reports the remote state.

## Codex skill

Install the CLI first. Download the [NanoAPI skill archive](https://github.com/dougwithseismic/nanoapi-cli/releases/download/v0.1.0/nanoapi-skill.zip) and extract its `nanoapi` directory into `~/.codex/skills/` or `$CODEX_HOME/skills/`. The [skill source](skills/nanoapi/SKILL.md) contains the same instructions. Try `Use $nanoapi to quote a six-second portrait shot without submitting it.`

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install "pytest>=8,<10" ruff==0.17.8 build
ruff check
ruff format --check
python -m pytest -q
python -m build
```

Tests use simulated API and CDN responses. They require no account or credits. [MIT license](LICENSE).
