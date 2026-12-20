---
name: nanoapi
description: Use NanoAPI (nanoapi.ai) when the user asks to call Nano for image or video work, use Nano Banana, Kling or Seedance through NanoAPI, check its balance or prices, or recover an existing NanoAPI task.
---

# NanoAPI

Use the installed `nanoapi` command. If it is unavailable, look for a local `scripts/nanoapi.py` next to this file or see the [installation instructions](https://github.com/dougwithseismic/nanoapi-cli#try-it-without-an-account). The command needs Python 3.10+.

## Plan a take

```bash
nanoapi image takes/hero --text "A cobalt glass hare on a sunlit plinth, low camera, warm edge light" --aspect 16:9
nanoapi video takes/shot --prompt shots.txt --seconds 6 --aspect 16:9
nanoapi video takes/detail --model seedance-2.6-flash --text "A slow push toward the glass ear as sunlight crosses it" --silent
```

These commands run offline and create no files. The image default is one Nano Banana 3 PNG at 1k. Video defaults to Kling 4.5 Preview at 480p for five seconds. Use `--resolution` to change the tier. A dry run shows the settings and an estimate from stored rates. For a live estimate add `--quote`. It only reads prices. Check `nanoapi balance` and `nanoapi models MODEL` for current funds, limits and pricing. A zero balance needs funding before generation. Never top up on the user's behalf without explicit authorization.

- Use `--text` for short prompts or `--prompt FILE` for private or timed direction. Read stdin with `--prompt -`. Give each shot a visible change and specify the ending. Set the delivery ratio before generating a first frame.
- For references, pass direct public or signed HTTP(S) URLs that remain valid for the whole task. NanoAPI has no file upload endpoint. Use approved hosting or an existing URL. Keep local assets private unless sharing is authorized. Avoid putting signed URLs in shell history or reports.
- Repeat `--ref URL` in reference order. For Nano Banana and Seedance use `@Image1` in the prompt. Kling reference mode uses `<<<image_1>>>`. For Nano Banana 3 inpainting pair `--ref URL` with `--mask URL`. White is the area to repaint.
- For video, choose references or `--start URL` with an optional `--end URL`. Omit `--aspect` for Kling frame inputs. Kling includes audio. For silence remove it in the edit or use Seedance with `--silent`.

## Submit and recover

Only add `--submit` for an authorized paid take. Prompts, estimates and setup need no generation. Use a fresh directory per take. Image and video submissions recheck live rates. `--max-usd 0.30` stops a take estimated above that amount. This checks an estimate locally. Track the user's overall budget separately and respect any server-side [key limits](https://nanoapi.ai/console/api-keys). Submitted tasks cannot be cancelled.

```bash
nanoapi status
nanoapi resume takes/shot
```

- Submission saves the plan, prompt when present, and task ID, then polls every 15 seconds for up to 20 minutes. Use `--wait 0` to return immediately after submission. Resume only reads the existing task. It can finish downloads without starting a new take.
- If the ID wasn't saved, check `nanoapi status` or [Requests](https://nanoapi.ai/console/tasks) before any new submission. Match the task and use `nanoapi resume takes/shot --id TASK_ID`. A failed task is final. Resolve the cause and budget before another paid attempt.
- Check `result.json` for actual billing and returned files. Resume checks saved SHA-256 digests. Preserve any edited copy before moving it aside to recover the original. Images may be fewer than requested. Download within 15 days. Inspect the saved originals at delivery size, check timing and audio on videos, then report local paths and the actual charge. Keep job folders out of public builds and version control.

## Other models

Use `nanoapi models` and the [model documentation](https://nanoapi.ai/docs) to prepare an exact task body in a private JSON file. `nanoapi run takes/custom task.json` checks basic structure and lists fields offline. This path has no built-in price estimate or model-specific validation. Verify inputs, any webhook destination and the cost with `nanoapi models MODEL` before using `--submit`.

Live calls use `NANOAPI_API_KEY`, then `NANOAPI_KEY`, then macOS Keychain service `ai.nanoapi.cli`, account `codex`. Use the intended account. Never print keys or save them in prompts or requests. When sandbox restrictions block Keychain or networking, request access for the specific CLI command.
