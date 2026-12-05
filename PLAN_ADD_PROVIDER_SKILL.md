# Rencana Implementasi Skill: `add-provider` (OpenAI-Compatible)

## 1. Latar Belakang & Tujuan
OpenCode belum menyediakan antarmuka grafis (UI) maupun TUI bawaan untuk menambahkan *custom endpoint* berjenis `@ai-sdk/openai-compatible` beserta daftar modelnya secara otomatis. Pengguna harus mengedit file `opencode.json` secara manual.

**Tujuan Skill:**
Membuat **Agent Skill** di OpenCode yang memungkinkan pengguna mendaftarkan provider OpenAI-compatible baru secara interaktif lewat chat—mulai dari mengambil daftar model otomatis via `GET /models`, memilih model yang diinginkan, hingga menulis konfigurasi valid ke `opencode.json`.

---

## 2. Struktur & Lokasi File
Skill dirancang dalam format *single-file* (`SKILL.md`) dengan *inline script* agar mudah dipasang tanpa dependensi eksternal tambahan.

- **Lokasi Global:** `~/.config/opencode/skills/add-provider/SKILL.md`
- **Lokasi Proyek (Opsional):** `.opencode/skills/add-provider/SKILL.md`
- **Pemicu (Trigger):**
  - Pemanggilan eksplisit: `@add-provider`
  - Pemanggilan natural: *"tambahkan provider openai compatible"*, *"tambah custom endpoint"*, *"daftar model baru ke opencode"*

---

## 3. Alur Kerja (User & Agent Flow)

```text
[User memanggil @add-provider]
       │
       ▼
[1. Input Parameter Dasar] ──► Base URL, API Key / {env:VAR}, Nama Provider, Target Config
       │
       ▼
[2. Fetch Daftar Model]    ──► Eksekusi GET <baseURL>/models via Python inline
       │                       (Fallback ke input manual jika endpoint gagal)
       ▼
[3. Seleksi Model (UI Chat)]─► Agent menampilkan daftar bernomor -> User memilih nomor/nama
       │
       ▼
[4. Merge ke opencode.json]──► Baca JSON existing -> Tambah blok provider -> Simpan tanpa menimpa config lama
       │
       ▼
[5. Selesai & Verifikasi]  ──► Konfirmasi sukses & instruksi membuka pemilih model (/models)
```

---

## 4. Spesifikasi Teknis & Skema Output

### A. Penanganan API Key & Environment Variable
- Saat tahap **Fetch (`/models`)**: Jika input berupa `{env:NAMA_VAR}`, skrip akan membaca nilai asli dari `os.environ` untuk otentikasi HTTP request.
- Saat tahap **Simpan (`opencode.json`)**: Skrip tetap menyimpan string `{env:NAMA_VAR}` apa adanya agar kredensial tidak bocor dalam bentuk *plain-text* di file konfigurasi.

### B. Target Output di `opencode.json`
```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "<provider-id-slug>": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "<Nama Provider>",
      "options": {
        "baseURL": "<https://endpoint-api/v1>",
        "apiKey": "<{env:API_KEY} atau key langsung>"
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

## 5. Edge Cases & Mitigasi Risiko
1. **File `opencode.json` belum ada:** Skrip otomatis membuat direktori induk dan menginisialisasi file dengan properti `$schema` standar OpenCode.
2. **File `opencode.jsonc` (JSON with Comments):** Perlu diperhatikan bahwa parser `json` standar Python tidak mendukung komentar `//`. Jika target menggunakan `.jsonc`, agen perlu menghapus komentar sementara atau menggunakan parser yang sesuai.
3. **Endpoint lokal tanpa `/models` atau tanpa auth:** Parameter `apiKey` bersifat opsional (tidak menyertakan header `Authorization` jika kosong). Jika `GET /models` gagal/404, agen beralih meminta daftar ID model secara manual dari pengguna.
4. **Konfigurasi lama tertimpa:** Menggunakan metode *read-modify-write* (`setdefault("provider", {})`) agar pengaturan provider lain, MCP, atau tema di `opencode.json` tetap aman.

---

## 6. Checklist Implementasi
- [ ] Buat direktori `~/.config/opencode/skills/add-provider/`.
- [ ] Tulis file `SKILL.md` lengkap dengan frontmatter (`name` & `description`) dan instruksi eksekusi Python.
- [ ] Uji coba pemanggilan skill di OpenCode dengan endpoint lokal (misal Ollama/LM Studio) maupun endpoint cloud (misal OpenRouter/LiteLLM).
- [ ] Verifikasi hasil struktur `opencode.json` dan pastikan model muncul di menu `/models`.
- [ ] *(Opsional)* Buat *custom slash command* di `~/.config/opencode/commands/add-provider.md` sebagai pintasan cepat.
