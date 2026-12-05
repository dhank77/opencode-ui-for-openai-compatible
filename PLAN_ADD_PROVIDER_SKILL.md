# Implementation Plan: `add-provider` Skill (OpenAI-Compatible)

## 1. Background & Goal
OpenCode does not provide a built-in GUI or TUI for automatically adding an `@ai-sdk/openai-compatible` *custom endpoint* together with its model list. Users have to edit `opencode.json` by hand.

**Skill goal:**
Build an OpenCode **Agent Skill** that lets users register a new OpenAI-compatible provider interactively through chat. The skill fetches the model list automatically via `GET /models`, lets the user pick models, and writes a valid configuration to `opencode.json`.

---

## 2. Structure & File Location
The skill is a `SKILL.md` plus a bundled stdlib-only Python helper (`scripts/add_provider.py`), so it installs without extra external dependencies.

- **Global location:** `~/.config/opencode/skills/add-provider/`
- **Project location (optional):** `.opencode/skills/add-provider/`
- **Triggers:**
  - Explicit invocation: `@add-provider`
  - Natural language: *"add an openai compatible provider"*, *"add a custom endpoint"*, *"register new models in opencode"*

---

## 3. Workflow (User & Agent Flow)

```text
[User invokes @add-provider]
       │
       ▼
[1. Basic parameters]      ──► Base URL, API key / {env:VAR}, provider name, target config
       │
       ▼
[2. Fetch model list]      ──► GET <baseURL>/models via the Python helper
       │                       (fall back to manual input if the endpoint fails)
       ▼
[3. Model selection (chat)]──► Agent shows a numbered list -> user picks numbers/names
       │
       ▼
[4. Merge into opencode.json]► Read existing JSON -> add provider block -> save without overwriting other config
       │
       ▼
[5. Done & verify]         ──► Confirm success & tell the user to open the model picker (/models)
```

---

## 4. Technical Specification & Output Schema

### A. API Key & Environment Variable Handling
- **Fetch stage (`/models`):** if the input is `{env:VAR_NAME}`, the script reads the real value from `os.environ` to authenticate the HTTP request.
- **Save stage (`opencode.json`):** the script stores the `{env:VAR_NAME}` string verbatim, so credentials are never written to the config file in plain text.

### B. Target Output in `opencode.json`
```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "<provider-id-slug>": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "<Provider Name>",
      "options": {
        "baseURL": "<https://api-endpoint/v1>",
        "apiKey": "<{env:API_KEY} or a literal key>"
      },
      "models": {
        "<model-id-1>": {
          "name": "<model-id-1>",
          "limit": {
            "context": 128000,
            "output": 8192
          }
        }
      }
    }
  }
}
```

---

## 5. Edge Cases & Risk Mitigation
1. **`opencode.json` does not exist yet:** the script creates the parent directory and initializes the file with the standard OpenCode `$schema` property.
2. **`opencode.jsonc` (JSON with Comments):** Python's standard `json` parser does not support `//` comments. The helper strips comments and trailing commas before parsing, but comments are lost on rewrite; a timestamped backup preserves the original.
3. **Local endpoints without `/models` or without auth:** `apiKey` is optional (no `Authorization` header is sent when empty). If `GET /models` fails or returns 404, the agent asks the user for model IDs manually.
4. **Overwriting existing config:** a *read-modify-write* approach (`setdefault("provider", {})`) keeps other providers, MCP servers, themes, etc. in `opencode.json` intact.

---

## 6. Implementation Checklist
- [x] Create the `~/.config/opencode/skills/add-provider/` directory.
- [x] Write `SKILL.md` with frontmatter (`name` & `description`) and execution instructions, plus `scripts/add_provider.py`.
- [ ] Test invoking the skill in OpenCode with a local endpoint (e.g. Ollama/LM Studio) and a cloud endpoint (e.g. OpenRouter/LiteLLM).
- [ ] Verify the resulting `opencode.json` structure and confirm the models appear in the `/models` menu.
- [ ] *(Optional)* Create a custom slash command at `~/.config/opencode/commands/add-provider.md` as a shortcut.
