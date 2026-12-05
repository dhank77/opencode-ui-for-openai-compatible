---
name: add-provider
description: Register a new OpenAI-compatible provider (custom endpoint) in OpenCode interactively — fetches the model list from GET <baseURL>/models, lets the user pick models, and safely merges a valid `@ai-sdk/openai-compatible` block into opencode.json. Use whenever the user wants to add/connect a custom endpoint, base URL, proxy, gateway or local server to OpenCode (LiteLLM, OpenRouter, vLLM, Ollama, LM Studio, llama.cpp, Together, Groq, DeepInfra, a company gateway, etc.), add models from such an endpoint, or says things like "tambahkan provider openai compatible", "tambah custom endpoint", "daftar model baru ke opencode", "pakai API saya di opencode", "kenapa model saya tidak muncul di /models".
---

# add-provider — Tambah Provider OpenAI-Compatible ke OpenCode

OpenCode belum punya UI untuk mendaftarkan endpoint `@ai-sdk/openai-compatible`; user harus menulis `opencode.json` manual dan sering salah (salah `/v1`, lupa `limit`, menimpa config lain, API key bocor). Skill ini memandu lewat chat dan menyerahkan bagian yang rawan salah ke skrip `scripts/add_provider.py` (Python stdlib saja, tanpa dependensi).

Path skrip: `<base directory skill ini>/scripts/add_provider.py`. Jalankan dengan `python` (atau `python3` jika `python` tidak ada). Semua subcommand mencetak JSON dengan field `ok`; baca hasilnya, jangan menebak.

Ikuti bahasa user (Indonesia/Inggris). Ajukan pertanyaan secara ringkas dan sertakan default yang wajar, supaya user cukup menjawab "ok" bila setuju.

## Langkah 1 — Kumpulkan parameter

Ambil dari pesan user apa yang sudah ada, tanyakan sisanya dalam **satu** pesan:

| Parameter | Catatan & default |
|---|---|
| **Base URL** | Biasanya berakhiran `/v1` (mis. `https://openrouter.ai/api/v1`, `http://localhost:11434/v1` untuk Ollama, `http://localhost:1234/v1` untuk LM Studio, `http://localhost:4000/v1` untuk LiteLLM). Jangan sertakan `/chat/completions` atau `/models`; buang jika user menempelkannya. |
| **API key** | Sarankan `{env:NAMA_VAR}` (mis. `{env:OPENROUTER_API_KEY}`) agar key tidak tersimpan plain-text. Server lokal sering tidak perlu key, jadi boleh dikosongkan. |
| **Nama provider** | Nama tampilan, mis. "My LiteLLM". Provider ID diturunkan otomatis jadi slug huruf kecil (`my-litellm`); tampilkan ke user karena ID ini dipakai di `provider-id/model-id`. |
| **Target config** | Default global: `~/.config/opencode/opencode.json`. Opsi: `opencode.json` di root proyek (hanya berlaku untuk proyek itu). Jalankan `locate` untuk melihat file mana yang sudah ada; bila yang ada justru `opencode.jsonc`, pakai file itu. |

```bash
python <skill>/scripts/add_provider.py locate
```

Jika user memberi key mentah (bukan `{env:...}`), tetap boleh dipakai, tetapi ingatkan sekali bahwa key akan tersimpan plain-text di config dan tawarkan alternatif env var (beserta cara set-nya: `setx NAMA_VAR "..."` di Windows, `export` di shell rc di macOS/Linux; OpenCode perlu di-restart setelahnya). Jangan pernah menampilkan ulang key mentah secara utuh di chat.

## Langkah 2 — Ambil daftar model

```bash
python <skill>/scripts/add_provider.py fetch --base-url "<URL>" --api-key "<KEY atau {env:VAR}>"
```

Skrip membaca `{env:VAR}` dari environment hanya untuk request, lalu mengembalikan `models` berisi `id` beserta `context` dan `output` bila endpoint melaporkannya (OpenRouter, vLLM, dll.).

Jika gagal (`ok: false`), baca `error`/`hint` lalu bantu user memperbaiki:
- **401/403**: key salah, atau env var belum ter-set di shell ini (cek `warning`).
- **404**: coba tambah atau hapus `/v1` di base URL, lalu ulangi satu kali.
- **Connection refused/timeout**: server lokal belum jalan, atau port salah.
- Jika endpoint memang tidak punya `/models`, minta user mengetik ID model secara manual (dipisah koma). Ini fallback normal, bukan kegagalan.

## Langkah 3 — Pilih model

Tampilkan daftar bernomor, ringkas:

```
Ditemukan 42 model di My LiteLLM:
 1. gpt-4o-mini          (ctx 128k)
 2. llama-3.1-70b        (ctx 131k)
 ...
Pilih nomor/nama (mis. "1,3,5-7", "semua", atau ketik nama).
```

- Jika model lebih dari ~40, jangan tumpahkan semuanya. Tanyakan filter (mis. "claude", "llama"), atau tampilkan 40 teratas plus opsi cari.
- Terima rentang (`5-7`), daftar (`1,3`), nama parsial, atau "semua". Konfirmasi ulang jika pilihan ambigu.
- Untuk model tanpa info `context`/`output`, skrip memakai default **128000 / 8192**. Sebutkan ini, dan biarkan user mengganti angka bila tahu limit sebenarnya. Limit yang terlalu besar bisa membuat request gagal, sedangkan yang terlalu kecil membuat OpenCode memadatkan konteks terlalu dini.

## Langkah 4 — Tulis ke config

Susun array JSON model terpilih. Sertakan `context`/`output` dari hasil fetch atau dari override user:

```bash
python <skill>/scripts/add_provider.py write \
  --config "<path config>" \
  --provider-id "<slug>" \
  --name "<Nama Provider>" \
  --base-url "<URL>" \
  --api-key "<{env:VAR} atau key, atau hilangkan flag ini bila tanpa auth>" \
  --models-json '[{"id":"gpt-4o-mini","context":128000,"output":16384},{"id":"llama-3.1-70b"}]'
```

Untuk JSON panjang, atau quoting yang merepotkan (PowerShell/cmd), tulis array ke file sementara lalu pakai `--models-json @path/to/models.json`.

Yang dijamin skrip:
- **Read-modify-write**: provider lain, `mcp`, `theme`, `model`, dan seterusnya tidak tersentuh. Backup otomatis `opencode.json.bak-<timestamp>` dibuat sebelum menulis.
- Jika provider ID sudah ada, model baru **digabung** ke model lama dan `baseURL`/`apiKey` diperbarui. Tanyakan dulu ke user. Jika user ingin mengganti total, tambahkan `--replace`.
- File belum ada: direktori dibuat dan `$schema` diisi.
- `.jsonc`: komentar dan trailing comma di-parse dengan benar, tetapi **komentar akan hilang** saat ditulis ulang (`jsonc_comments_dropped: true`). Beri tahu user sebelum menulis; backup menyimpan versi aslinya.
- `{env:VAR}` disimpan apa adanya.

## Langkah 5 — Konfirmasi & verifikasi

Tampilkan hasil dengan `show` (API key ditampilkan ter-mask):

```bash
python <skill>/scripts/add_provider.py show --config "<path>" --provider-id "<slug>"
```

Lalu sampaikan kepada user:
1. File yang diubah dan lokasi backup-nya.
2. Model yang ditambahkan, dalam format `provider-id/model-id`.
3. **Restart OpenCode** (config dibaca saat start), lalu buka `/models` untuk memilih model baru. Untuk menjadikannya default, set `"model": "<provider-id>/<model-id>"` di config; tawarkan, jangan dilakukan otomatis.
4. Jika memakai `{env:VAR}`, pastikan variabel itu ter-set di environment tempat OpenCode dijalankan.

## Contoh hasil di opencode.json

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

## Kasus khusus

- **User hanya ingin menambah model ke provider yang sudah ada**: lewati Langkah 1, kecuali target config. Baca provider-nya dengan `show` untuk mengambil `baseURL`/`apiKey`, lalu lanjut ke fetch dan write (mode merge).
- **Python tidak tersedia**: edit config secara manual mengikuti struktur contoh di atas. Lakukan read-modify-write dengan hati-hati dan buat salinan backup dulu.
- **Provider sudah didukung native oleh OpenCode** (OpenAI, Anthropic, OpenRouter, Groq, dll. lewat `/connect`): sebutkan bahwa `/connect` mungkin lebih sederhana, tetapi tetap lanjutkan bila user memang ingin endpoint custom.
