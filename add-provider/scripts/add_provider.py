#!/usr/bin/env python3
"""Helper for the OpenCode `add-provider` skill (stdlib only).

Subcommands:
  locate                      Show candidate opencode config paths (global & project).
  fetch  --base-url URL [--api-key KEY]
                              GET <baseURL>/models and print a JSON summary of models.
  write  --config PATH --provider-id ID --name NAME --base-url URL
         [--api-key KEY] --models-json JSON|@file [--replace]
                              Merge a provider block into opencode.json(c).
  show   --config PATH [--provider-id ID]
                              Print the provider section (API keys masked).

API keys of the form {env:VAR} are resolved from the environment only for the HTTP
request; they are written to the config verbatim so secrets don't land in the file.
"""
import argparse
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

SCHEMA_URL = "https://opencode.ai/config.json"
ENV_RE = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")
DEFAULT_CONTEXT = 128000
DEFAULT_OUTPUT = 8192


def out(obj):
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def fail(msg, **extra):
    out({"ok": False, "error": msg, **extra})
    sys.exit(1)


# ---------------------------------------------------------------- api key ---
def resolve_key(raw):
    """Return (actual_key_for_http, warning)."""
    if not raw:
        return None, None
    m = ENV_RE.match(raw.strip())
    if m:
        val = os.environ.get(m.group(1))
        if not val:
            return None, f"Environment variable {m.group(1)} is not set in this shell; request sent without auth."
        return val, None
    return raw.strip(), None


def mask(v):
    if not isinstance(v, str) or ENV_RE.match(v) or len(v) < 9:
        return v
    return v[:4] + "..." + v[-4:]


# ------------------------------------------------------------------- jsonc ---
def strip_jsonc(text):
    """Remove // and /* */ comments and trailing commas, respecting strings."""
    res, i, n = [], 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            res.append(c)
            if c == "\\" and i + 1 < n:
                res.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            res.append(c)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            res.append(c)
            i += 1
    cleaned = "".join(res)
    # trailing commas (outside strings is guaranteed enough after comment strip for config files)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_config(path):
    p = Path(path)
    if not p.exists():
        return None, False
    raw = p.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return {}, False
    try:
        return json.loads(raw), False
    except json.JSONDecodeError:
        try:
            return json.loads(strip_jsonc(raw)), True
        except json.JSONDecodeError as e:
            fail(f"Cannot parse {p}: {e}. Fix the file manually before retrying.")


# ------------------------------------------------------------------ locate ---
def cmd_locate(_args):
    home = Path.home()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    gdir = Path(xdg) / "opencode" if xdg else home / ".config" / "opencode"
    cands = []
    for label, d in (("global", gdir), ("project", Path.cwd())):
        for name in ("opencode.json", "opencode.jsonc"):
            f = d / name
            cands.append({"scope": label, "path": str(f), "exists": f.exists()})
    custom = os.environ.get("OPENCODE_CONFIG")
    if custom:
        cands.insert(0, {"scope": "OPENCODE_CONFIG", "path": custom, "exists": Path(custom).exists()})
    out({"ok": True, "candidates": cands})


# ------------------------------------------------------------------- fetch ---
def _int(v):
    try:
        v = int(v)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def summarize_model(m):
    if isinstance(m, str):
        return {"id": m}
    mid = m.get("id") or m.get("name") or m.get("model")
    if not mid:
        return None
    info = {"id": mid}
    if m.get("name") and m.get("name") != mid:
        info["display_name"] = m["name"]
    ctx = (_int(m.get("context_length")) or _int(m.get("context_window"))
           or _int(m.get("max_context_length")) or _int(m.get("max_model_len"))
           or _int((m.get("top_provider") or {}).get("context_length")))
    outp = (_int((m.get("top_provider") or {}).get("max_completion_tokens"))
            or _int(m.get("max_output_tokens")) or _int(m.get("max_completion_tokens")))
    if ctx:
        info["context"] = ctx
    if outp:
        info["output"] = outp
    return info


def cmd_fetch(args):
    base = args.base_url.rstrip("/")
    url = base + "/models"
    key, warn = resolve_key(args.api_key)
    headers = {"Accept": "application/json", "User-Agent": "opencode-add-provider/1.0"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        fail(f"HTTP {e.code} from {url}", detail=detail, warning=warn,
             hint="401/403 -> check the API key; 404 -> baseURL may need/omit '/v1', or the server has no /models.")
    except Exception as e:  # network, DNS, timeout, TLS
        fail(f"Request to {url} failed: {e}", warning=warn,
             hint="Is the server running and reachable? Local servers: Ollama :11434/v1, LM Studio :1234/v1.")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        fail(f"{url} did not return JSON", detail=body[:300])
    if isinstance(data, dict):
        items = data.get("data") or data.get("models") or []
    else:
        items = data if isinstance(data, list) else []
    models = [s for s in (summarize_model(m) for m in items or []) if s]
    models.sort(key=lambda m: m["id"].lower())
    out({"ok": True, "url": url, "count": len(models), "models": models, "warning": warn})


# ------------------------------------------------------------------- write ---
def build_models(spec, existing_models):
    """spec: list of str or {id, name?, context?, output?}."""
    result = {}
    for item in spec:
        if isinstance(item, str):
            item = {"id": item}
        mid = item.get("id")
        if not mid:
            continue
        prev = existing_models.get(mid, {}) if isinstance(existing_models, dict) else {}
        prev_limit = prev.get("limit", {}) if isinstance(prev, dict) else {}
        entry = dict(prev) if isinstance(prev, dict) else {}
        entry["name"] = item.get("name") or entry.get("name") or mid
        entry["limit"] = {
            "context": _int(item.get("context")) or prev_limit.get("context") or DEFAULT_CONTEXT,
            "output": _int(item.get("output")) or prev_limit.get("output") or DEFAULT_OUTPUT,
        }
        result[mid] = entry
    return result


def cmd_write(args):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", args.provider_id):
        fail("provider-id must be a lowercase slug (a-z, 0-9, '-', '_', '.'), e.g. 'my-litellm'.")
    raw = args.models_json
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    try:
        spec = json.loads(raw)
    except json.JSONDecodeError as e:
        fail(f"--models-json is not valid JSON: {e}")
    if not isinstance(spec, list) or not spec:
        fail("--models-json must be a non-empty JSON array.")

    path = Path(os.path.expanduser(args.config))
    cfg, was_jsonc = load_config(path)
    created = cfg is None
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        cfg = {"$schema": SCHEMA_URL}
    if not isinstance(cfg, dict):
        fail(f"{path} does not contain a JSON object at top level.")

    backup = None
    if not created:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        k = 1
        while backup.exists():
            backup = path.with_name(f"{path.name}.bak-{stamp}-{k}")
            k += 1
        shutil.copy2(path, backup)

    providers = cfg.setdefault("provider", {})
    existed = args.provider_id in providers
    prov = providers.get(args.provider_id, {}) if not args.replace else {}
    prov["npm"] = "@ai-sdk/openai-compatible"
    prov["name"] = args.name
    opts = prov.setdefault("options", {})
    opts["baseURL"] = args.base_url.rstrip("/")
    if args.api_key:
        opts["apiKey"] = args.api_key.strip()
    old_models = prov.get("models", {}) if not args.replace else {}
    new_models = build_models(spec, old_models)
    merged = dict(old_models)
    merged.update(new_models)
    prov["models"] = merged
    providers[args.provider_id] = prov

    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))  # sanity check
    os.replace(tmp, path)

    out({
        "ok": True,
        "config": str(path),
        "created_file": created,
        "backup": str(backup) if backup else None,
        "provider_existed": existed,
        "replaced": bool(args.replace),
        "models_written": list(new_models.keys()),
        "total_models": len(merged),
        "jsonc_comments_dropped": was_jsonc,
        "apiKey_is_plaintext": bool(args.api_key and not ENV_RE.match(args.api_key.strip())),
        "use_in_opencode": [f"{args.provider_id}/{m}" for m in new_models],
    })


def cmd_show(args):
    cfg, _ = load_config(Path(os.path.expanduser(args.config)))
    if cfg is None:
        fail(f"{args.config} does not exist.")
    provs = cfg.get("provider", {})
    if args.provider_id:
        provs = {args.provider_id: provs.get(args.provider_id)}
    provs = json.loads(json.dumps(provs))
    for p in provs.values():
        if isinstance(p, dict) and isinstance(p.get("options"), dict) and "apiKey" in p["options"]:
            p["options"]["apiKey"] = mask(p["options"]["apiKey"])
    out({"ok": True, "provider": provs})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("locate")
    f = sub.add_parser("fetch")
    f.add_argument("--base-url", required=True)
    f.add_argument("--api-key")
    f.add_argument("--timeout", type=float, default=20)
    w = sub.add_parser("write")
    w.add_argument("--config", required=True)
    w.add_argument("--provider-id", required=True)
    w.add_argument("--name", required=True)
    w.add_argument("--base-url", required=True)
    w.add_argument("--api-key")
    w.add_argument("--models-json", required=True)
    w.add_argument("--replace", action="store_true", help="Overwrite the provider block instead of merging models.")
    s = sub.add_parser("show")
    s.add_argument("--config", required=True)
    s.add_argument("--provider-id")
    args = ap.parse_args()
    {"locate": cmd_locate, "fetch": cmd_fetch, "write": cmd_write, "show": cmd_show}[args.cmd](args)


if __name__ == "__main__":
    main()
