---
title: MediaToolkit
emoji: 🎬
colorFrom: green
colorTo: gray
sdk: docker
app_port: 8000
---

# Media Toolkit (mediatoolkit) — Website Downloader MP4 & MP3

Aplikasi web untuk mengunduh video (**MP4**) dan mengekstrak audio (**MP3**) dari berbagai platform (YouTube, TikTok, Instagram, X/Twitter, Facebook, SoundCloud, dan lainnya) dengan deteksi platform otomatis, preview metadata, pilihan resolusi/bitrate, serta progress bar real-time.

## Fitur Utama

- **Deteksi Platform Otomatis**: Mengenali sumber platform saat link ditempelkan (YouTube, TikTok, Instagram, X, Facebook, SoundCloud, Vimeo, Twitch, Reddit, Bilibili, dll.).
- **Preview Media**: Menampilkan thumbnail, judul, nama channel/uploader, dan durasi video sebelum mengunduh.
- **Pilihan Format & Kualitas**:
  - **MP4 (Video)**: Opsi resolusi dinamis sesuai sumber (hingga 4K/1080p/720p/480p/360p) dengan penggabungan video & audio otomatis via FFmpeg.
  - **MP3 (Audio)**: Konversi audio ke MP3 dengan pilihan bitrate `320 kbps`, `256 kbps`, `192 kbps`, atau `128 kbps`.
- **Progress Bar Real-Time**: Streaming progres unduhan, kecepatan, ukuran terunduh, sisa waktu (ETA), dan status konversi FFmpeg menggunakan Server-Sent Events (SSE).

## Cara Menjalankan

### 1. Cara Cepat (Windows)
Klik dua kali file `start.bat`, atau jalankan di terminal:
```powershell
.\start.bat
```

### 2. Manual via Terminal
```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```
Lalu buka [http://127.0.0.1:8000](http://127.0.0.1:8000) di browser.
