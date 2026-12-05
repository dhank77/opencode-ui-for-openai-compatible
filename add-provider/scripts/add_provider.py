#!/usr/bin/env python3
"""Helper for the OpenCode `add-provider` skill (stdlib only).

Subcommands:
  ui     [--base-url URL] [--name NAME] [--api-key KEY] [--config PATH] [--detach]
                              Open a local web form (browser) to add a provider.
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
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCHEMA_URL = "https://opencode.ai/config.json"
ENV_RE = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")
DEFAULT_CONTEXT = 128000
DEFAULT_OUTPUT = 8192
FORM_HTML = Path(__file__).resolve().parent.parent / "assets" / "form.html"


class Fail(Exception):
    def __init__(self, msg, **extra):
        super().__init__(msg)
        self.payload = {"ok": False, "error": msg, **extra}


def out(obj):
    # ASCII-safe output: Windows consoles often use cp1252 and choke on non-ASCII.
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=True) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- api key ---
def resolve_key(raw):
    """Return (actual_key_for_http, warning)."""
    if not raw or not raw.strip():
        return None, None
    m = ENV_RE.match(raw.strip())
    if m:
        val = os.environ.get(m.group(1))
        if not val:
            return None, (f"Environment variable {m.group(1)} is not set in this process; "
                          "request sent without auth.")
        return val, None
    return raw.strip(), None


def mask(v):
    if not isinstance(v, str) or ENV_RE.match(v) or len(v) < 9:
        return v
    return v[:4] + "..." + v[-4:]


def slugify(name):
    s = re.sub(r"[^a-z0-9._-]+", "-", (name or "").lower()).strip("-._")
    return s or "custom-provider"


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
    return re.sub(r",(\s*[}\]])", r"\1", "".join(res))


def load_config(path):
    """Return (dict|None, was_jsonc). None means the file doesn't exist."""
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
            raise Fail(f"Cannot parse {p}: {e}. Fix the file manually before retrying.")


# ------------------------------------------------------------------ locate ---
def locate(cwd=None):
    home = Path.home()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    gdir = Path(xdg) / "opencode" if xdg else home / ".config" / "opencode"
    cands = []
    custom = os.environ.get("OPENCODE_CONFIG")
    if custom:
        cands.append({"scope": "OPENCODE_CONFIG", "path": custom, "exists": Path(custom).exists()})
    for label, d in (("global", gdir), ("project", Path(cwd or Path.cwd()))):
        for name in ("opencode.json", "opencode.jsonc"):
            f = d / name
            cands.append({"scope": label, "path": str(f), "exists": f.exists()})
    return cands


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
    if not isinstance(m, dict):
        return None
    mid = m.get("id") or m.get("name") or m.get("model")
    if not mid:
        return None
    info = {"id": mid}
    if m.get("name") and m.get("name") != mid:
        info["display_name"] = m["name"]
    top = m.get("top_provider") or {}
    ctx = (_int(m.get("context_length")) or _int(m.get("context_window"))
           or _int(m.get("max_context_length")) or _int(m.get("max_model_len"))
           or _int(top.get("context_length")))
    outp = (_int(top.get("max_completion_tokens"))
            or _int(m.get("max_output_tokens")) or _int(m.get("max_completion_tokens")))
    if ctx:
        info["context"] = ctx
    if outp:
        info["output"] = outp
    return info


def fetch_models(base_url, api_key=None, timeout=20, test_key=None):
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise Fail("Base URL is empty.")
    for suffix in ("/chat/completions", "/models"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    url = base + "/models"
    key, warn = (test_key.strip(), None) if test_key and test_key.strip() else resolve_key(api_key)
    headers = {"Accept": "application/json", "User-Agent": "opencode-add-provider/1.0"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise Fail(f"HTTP {e.code} from {url}", detail=detail, warning=warn,
                   hint="401/403 -> check the API key; 404 -> baseURL may need/omit '/v1', "
                        "or the server has no /models (add model IDs manually).")
    except Exception as e:  # network, DNS, timeout, TLS
        raise Fail(f"Request to {url} failed: {e}", warning=warn,
                   hint="Is the server running and reachable? Local servers: "
                        "Ollama :11434/v1, LM Studio :1234/v1, LiteLLM :4000/v1.")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise Fail(f"{url} did not return JSON", detail=body[:300])
    if isinstance(data, dict):
        items = data.get("data") or data.get("models") or []
    else:
        items = data if isinstance(data, list) else []
    models = [s for s in (summarize_model(m) for m in items) if s]
    models.sort(key=lambda m: m["id"].lower())
    return {"ok": True, "url": url, "base_url": base, "count": len(models),
            "models": models, "warning": warn}


# ------------------------------------------------------------------- write ---
def build_models(spec, existing_models):
    """spec: list of str or {id, name?, context?, output?}."""
    result = {}
    existing_models = existing_models if isinstance(existing_models, dict) else {}
    for item in spec:
        if isinstance(item, str):
            item = {"id": item}
        mid = (item.get("id") or "").strip()
        if not mid:
            continue
        prev = existing_models.get(mid) if isinstance(existing_models.get(mid), dict) else {}
        prev_limit = prev.get("limit", {}) if isinstance(prev.get("limit"), dict) else {}
        entry = dict(prev)
        entry["name"] = item.get("name") or entry.get("name") or mid
        entry["limit"] = {
            "context": _int(item.get("context")) or prev_limit.get("context") or DEFAULT_CONTEXT,
            "output": _int(item.get("output")) or prev_limit.get("output") or DEFAULT_OUTPUT,
        }
        result[mid] = entry
    return result


def write_provider(config, provider_id, name, base_url, api_key, spec, replace=False):
    if not SLUG_RE.fullmatch(provider_id or ""):
        raise Fail("provider-id must be a lowercase slug (a-z, 0-9, '-', '_', '.'), e.g. 'my-litellm'.")
    if not (base_url or "").strip():
        raise Fail("Base URL is empty.")
    if not isinstance(spec, list) or not spec:
        raise Fail("Select at least one model.")

    path = Path(os.path.expanduser(config))
    cfg, was_jsonc = load_config(path)
    created = cfg is None
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        cfg = {"$schema": SCHEMA_URL}
    if not isinstance(cfg, dict):
        raise Fail(f"{path} does not contain a JSON object at top level.")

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
    existed = provider_id in providers
    prov = {} if replace else dict(providers.get(provider_id) or {})
    prov["npm"] = "@ai-sdk/openai-compatible"
    prov["name"] = name or provider_id
    opts = prov.setdefault("options", {})
    opts["baseURL"] = base_url.strip().rstrip("/")
    if api_key and api_key.strip():
        opts["apiKey"] = api_key.strip()
    old_models = {} if replace else (prov.get("models") or {})
    new_models = build_models(spec, old_models)
    if not new_models:
        raise Fail("No valid model IDs given.")
    merged = dict(old_models)
    merged.update(new_models)
    prov["models"] = merged
    providers[provider_id] = prov

    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))  # sanity check
    os.replace(tmp, path)

    return {
        "ok": True,
        "config": str(path),
        "created_file": created,
        "backup": str(backup) if backup else None,
        "provider_id": provider_id,
        "provider_existed": existed,
        "replaced": bool(replace),
        "models_written": list(new_models.keys()),
        "total_models": len(merged),
        "jsonc_comments_dropped": was_jsonc,
        "apiKey_is_plaintext": bool(api_key and api_key.strip() and not ENV_RE.match(api_key.strip())),
        "use_in_opencode": [f"{provider_id}/{m}" for m in new_models],
    }


def provider_summary(config):
    """Existing providers in a config file, keys masked."""
    cfg, was_jsonc = load_config(Path(os.path.expanduser(config)))
    if cfg is None:
        return {"ok": True, "exists": False, "jsonc": False, "providers": {}}
    provs = json.loads(json.dumps(cfg.get("provider") or {}))
    for p in provs.values():
        if isinstance(p, dict) and isinstance(p.get("options"), dict) and "apiKey" in p["options"]:
            p["options"]["apiKey"] = mask(p["options"]["apiKey"])
    return {"ok": True, "exists": True, "jsonc": was_jsonc, "providers": provs}


# ---------------------------------------------------------------------- ui ---
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_ui(args):
    if not FORM_HTML.exists():
        raise Fail(f"Form template missing: {FORM_HTML}")
    port = args.port or free_port()
    token = args.token or secrets.token_urlsafe(16)
    url = f"http://127.0.0.1:{port}/?t={token}"

    if args.detach:
        child = [sys.executable, str(Path(__file__).resolve()), "ui",
                 "--port", str(port), "--token", token, "--idle-minutes", str(args.idle_minutes)]
        for flag, val in (("--base-url", args.base_url), ("--name", args.name),
                          ("--api-key", args.api_key), ("--config", args.config),
                          ("--cwd", args.cwd or os.getcwd())):
            if val:
                child += [flag, val]
        if args.no_open:
            child.append("--no-open")
        kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        subprocess.Popen(child, **kw)
        for _ in range(50):  # wait until the server accepts connections
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        out({"ok": True, "mode": "detached", "url": url,
             "note": "Form is open in the browser. Ask the user to fill it in and click Save, "
                     "then run `show` to confirm. The server exits after saving or "
                     f"{args.idle_minutes} idle minutes."})
        return

    state = {"result": None, "last": time.time()}
    html = FORM_HTML.read_text(encoding="utf-8")
    defaults = {
        "base_url": args.base_url or "",
        "name": args.name or "",
        "api_key": args.api_key or "",
        "config": args.config or "",
        "candidates": locate(args.cwd),
        "default_context": DEFAULT_CONTEXT,
        "default_output": DEFAULT_OUTPUT,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            state["last"] = time.time()
            if self.path.split("?")[0] == "/" and f"t={token}" in self.path:
                self._send(200, html.replace("__TOKEN__", token), "text/html")
            else:
                self._send(404, "Not found", "text/plain")

        def do_POST(self):
            state["last"] = time.time()
            if self.headers.get("X-Token") != token:
                return self._send(403, json.dumps({"ok": False, "error": "bad token"}))
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                route = self.path
                if route == "/api/init":
                    res = {"ok": True, **defaults}
                elif route == "/api/providers":
                    res = provider_summary(body.get("config", ""))
                elif route == "/api/fetch":
                    res = fetch_models(body.get("base_url"), body.get("api_key"),
                                       test_key=body.get("test_key"))
                elif route == "/api/save":
                    res = write_provider(body.get("config", ""), body.get("provider_id", ""),
                                         body.get("name", ""), body.get("base_url", ""),
                                         body.get("api_key"), body.get("models"),
                                         bool(body.get("replace")))
                    state["result"] = res
                elif route == "/api/cancel":
                    res = {"ok": True, "cancelled": True}
                    state["result"] = {"ok": False, "cancelled": True,
                                       "error": "User closed the form without saving."}
                else:
                    return self._send(404, json.dumps({"ok": False, "error": "unknown route"}))
            except Fail as e:
                res = e.payload
            except Exception as e:  # keep the form alive on unexpected errors
                res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self._send(200, json.dumps(res, ensure_ascii=False))

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sys.stderr.write(f"add-provider form: {url}\n")
    sys.stderr.flush()
    if not args.no_open:
        webbrowser.open(url)

    idle = args.idle_minutes * 60
    while state["result"] is None and time.time() - state["last"] < idle:
        time.sleep(0.3)
    time.sleep(0.5)  # let the final response flush
    srv.shutdown()
    res = state["result"] or {"ok": False, "timeout": True,
                              "error": f"No submission within {args.idle_minutes} idle minutes."}
    res["url"] = url
    out(res)


# --------------------------------------------------------------------- cli ---
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("ui")
    u.add_argument("--base-url")
    u.add_argument("--name")
    u.add_argument("--api-key")
    u.add_argument("--config")
    u.add_argument("--cwd", help="Project directory used for the 'project' config candidate.")
    u.add_argument("--detach", action="store_true", help="Run the form server in the background and return immediately.")
    u.add_argument("--no-open", action="store_true", help="Don't open the browser automatically.")
    u.add_argument("--idle-minutes", type=int, default=30)
    u.add_argument("--port", type=int, help=argparse.SUPPRESS)
    u.add_argument("--token", help=argparse.SUPPRESS)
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

    try:
        if args.cmd == "ui":
            run_ui(args)
        elif args.cmd == "locate":
            out({"ok": True, "candidates": locate()})
        elif args.cmd == "fetch":
            out(fetch_models(args.base_url, args.api_key, args.timeout))
        elif args.cmd == "write":
            raw = args.models_json
            if raw.startswith("@"):
                raw = Path(raw[1:]).read_text(encoding="utf-8")
            try:
                spec = json.loads(raw)
            except json.JSONDecodeError as e:
                raise Fail(f"--models-json is not valid JSON: {e}")
            out(write_provider(args.config, args.provider_id, args.name, args.base_url,
                               args.api_key, spec, args.replace))
        elif args.cmd == "show":
            res = provider_summary(args.config)
            if not res["exists"]:
                raise Fail(f"{args.config} does not exist.")
            provs = res["providers"]
            if args.provider_id:
                provs = {args.provider_id: provs.get(args.provider_id)}
            out({"ok": True, "provider": provs})
    except Fail as e:
        out(e.payload)
        sys.exit(1)


if __name__ == "__main__":
    main()
