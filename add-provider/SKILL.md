---
name: add-provider
description: Register a new OpenAI-compatible provider (custom endpoint) in OpenCode through a local web form (with a chat fallback) — fetches the model list from GET <baseURL>/models, lets the user pick models, and safely merges a valid `@ai-sdk/openai-compatible` block into opencode.json. Use whenever the user wants to add/connect a custom endpoint, base URL, proxy, gateway or local server to OpenCode (LiteLLM, OpenRouter, vLLM, Ollama, LM Studio, llama.cpp, Together, Groq, DeepInfra, a company gateway, etc.), add models from such an endpoint, or says things like "add an openai compatible provider", "add a custom endpoint", "register new models in opencode", "use my own API in opencode", "why doesn't my model show up in /models" (also in Indonesian, e.g. "tambahkan provider openai compatible", "tambah custom endpoint", "daftar model baru ke opencode").
---

# add-provider — Add an OpenAI-Compatible Provider to OpenCode

OpenCode has no UI for registering an `@ai-sdk/openai-compatible` endpoint. Users have to edit `opencode.json` by hand, and the usual mistakes are:
- a wrong `/v1` suffix
- missing `limit`
- overwriting other config
- leaking an API key

This skill walks the user through the process in chat. The error-prone parts go to `scripts/add_provider.py`, which uses only the Python standard library.

Script path: `<this skill's base directory>/scripts/add_provider.py`. Run it with `python` (or `python3` if `python` is unavailable). Every subcommand prints JSON with an `ok` field. Read that output instead of guessing.

Reply in the user's language.

## Default flow — open the web form

Typing URLs, keys and model numbers into chat is clumsy, so start by opening a local web form. It covers the whole flow on one page:
- connection presets
- API key as an env var, a pasted key, or none
- picking the config file, with a warning when the provider already exists
- fetching models, then selecting them with checkboxes, a filter and editable limits
- saving

```bash
python <skill>/scripts/add_provider.py ui --detach --cwd "<current project dir>" \
  [--base-url "<URL>"] [--name "<Provider Name>"] [--api-key "{env:VAR}"] [--config "<path>"]
```

- Pass whatever the user already mentioned as flags so the form is pre-filled. All flags are optional.
- `--detach` starts the form server in the background and returns right away with `url`. The browser opens automatically. The server listens on 127.0.0.1 only, uses a random token, and exits after Save/Cancel or 30 idle minutes.
- Tell the user, briefly: the form is open in the browser (give the `url` in case no tab appeared), fill it in, click **Save**, then come back and say done.
- When they say done, run `show` (Step 5) on the config they saved to, normally the global one, and confirm what was added. If nothing new is there, they probably cancelled or saved somewhere else; ask.

Use the **chat flow** below instead when:
- the user asks for it,
- there is no browser (SSH/remote/headless session),
- the `ui` command fails, or
- the user only wants a quick change you can do directly (e.g. add one model ID to an existing provider).

If your environment has a structured question tool (multiple-choice prompts), use it for the chat-flow questions.

---

# Chat flow (fallback)

Keep questions short and offer sensible defaults, so the user can just answer "ok" to accept them.

## Step 1 — Gather parameters

Take whatever the user has already provided, and ask for the rest in **one** message:

| Parameter | Notes & defaults |
|---|---|
| **Base URL** | Usually ends in `/v1` (e.g. `https://openrouter.ai/api/v1`, `http://localhost:11434/v1` for Ollama, `http://localhost:1234/v1` for LM Studio, `http://localhost:4000/v1` for LiteLLM). It should not include `/chat/completions` or `/models`; strip them if the user pastes them. |
| **API key** | Recommend `{env:VAR_NAME}` (e.g. `{env:OPENROUTER_API_KEY}`) so the key is not stored in plain text. Local servers often need no key, so it may be left empty. |
| **Provider name** | Display name, e.g. "My LiteLLM". The provider ID is derived as a lowercase slug (`my-litellm`). Show it to the user, because it is used as `provider-id/model-id`. |
| **Target config** | Default is global: `~/.config/opencode/opencode.json`. Alternative: `opencode.json` in the project root (applies to that project only). Run `locate` to see which files already exist. If an `opencode.jsonc` exists instead, use that file. |

```bash
python <skill>/scripts/add_provider.py locate
```

If the user gives a raw key (not `{env:...}`), it can still be used. Warn them once that it will be stored in plain text in the config. Offer the env-var alternative and explain how to set it: `setx VAR_NAME "..."` on Windows, or `export` in the shell rc file on macOS/Linux. OpenCode must be restarted afterwards. Never echo a raw key back in full in the chat.

## Step 2 — Fetch the model list

```bash
python <skill>/scripts/add_provider.py fetch --base-url "<URL>" --api-key "<KEY or {env:VAR}>"
```

The script resolves `{env:VAR}` from the environment for the request only. It returns `models` with each `id`, plus `context` and `output` when the endpoint reports them (OpenRouter, vLLM, etc.).

On failure (`ok: false`), read `error`/`hint` and help the user fix it:
- **401/403**: wrong key, or the env var is not set in this shell (check `warning`).
- **404**: try adding or removing `/v1` from the base URL, then retry once.
- **Connection refused/timeout**: the local server is not running, or the port is wrong.
- If the endpoint genuinely has no `/models`, ask the user to type model IDs manually (comma-separated). This is a normal fallback, not a failure.

## Step 3 — Select models

Show a short numbered list:

```
Found 42 models on My LiteLLM:
 1. gpt-4o-mini          (ctx 128k)
 2. llama-3.1-70b        (ctx 131k)
 ...
Pick numbers/names (e.g. "1,3,5-7", "all", or type a name).
```

- With more than ~40 models, don't dump them all. Ask for a filter (e.g. "claude", "llama"), or show the top 40 plus a search option.
- Accept ranges (`5-7`), lists (`1,3`), partial names, or "all". Confirm if the selection is ambiguous.
- For models without `context`/`output` info, the script defaults to **128000 / 8192**. Mention this and let the user override with the real limits if they know them. Limits that are too high can make requests fail. Limits that are too low make OpenCode compact the context too early.

## Step 4 — Write the config

Build a JSON array of the selected models. Include `context`/`output` from the fetch result or from the user's overrides:

```bash
python <skill>/scripts/add_provider.py write \
  --config "<config path>" \
  --provider-id "<slug>" \
  --name "<Provider Name>" \
  --base-url "<URL>" \
  --api-key "<{env:VAR} or key; omit this flag when there is no auth>" \
  --models-json '[{"id":"gpt-4o-mini","context":128000,"output":16384},{"id":"llama-3.1-70b"}]'
```

For long JSON, or when quoting is awkward (PowerShell/cmd), write the array to a temporary file and pass `--models-json @path/to/models.json`.

What the script guarantees:
- **Read-modify-write**: other providers, `mcp`, `theme`, `model`, etc. are left untouched. A timestamped backup `opencode.json.bak-<timestamp>` is made before writing.
- If the provider ID already exists, new models are **merged** into the existing ones and `baseURL`/`apiKey` are updated. Ask the user first. To replace the block entirely, add `--replace`.
- If the file does not exist, its directory is created and `$schema` is set.
- `.jsonc`: comments and trailing commas are parsed correctly, but **comments are lost** when the file is rewritten (`jsonc_comments_dropped: true`). Tell the user before writing. The backup keeps the original.
- `{env:VAR}` is stored verbatim.

## Step 5 — Confirm & verify (both flows)

Show the result with `show` (the API key is masked):

```bash
python <skill>/scripts/add_provider.py show --config "<path>" --provider-id "<slug>"
```

Then tell the user:
1. Which file was changed, and where the backup is.
2. Which models were added, in `provider-id/model-id` form.
3. **Restart OpenCode** (config is read at startup), then open `/models` to pick a new model. To make one the default, set `"model": "<provider-id>/<model-id>"` in the config. Offer this, but don't do it automatically.
4. If `{env:VAR}` is used, make sure the variable is set in the environment OpenCode runs in.

## Example result in opencode.json

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "my-litellm": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "My LiteLLM",
      "options": {
        "baseURL": "http://localhost:4000/v1",
        "apiKey": "{env:LITELLM_API_KEY}"
      },
      "models": {
        "gpt-4o-mini": { "name": "gpt-4o-mini", "limit": { "context": 128000, "output": 16384 } }
      }
    }
  }
}
```

## Special cases

- **User only wants to add models to an existing provider**: skip Step 1 except for the target config. Read the provider with `show` to get its `baseURL`/`apiKey`, then continue with fetch and write (merge mode).
- **Python is not available**: edit the config manually following the example structure above. Do a careful read-modify-write and make a backup copy first.
- **Provider is natively supported by OpenCode** (OpenAI, Anthropic, OpenRouter, Groq, etc. via `/connect`): mention that `/connect` may be simpler, but continue if the user really wants a custom endpoint.
