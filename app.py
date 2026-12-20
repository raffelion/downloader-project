import asyncio
import base64
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import imageio_ffmpeg
import yt_dlp
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DOWNLOADS_DIR = Path(os.environ.get("DOWNLOADS_DIR") or (Path(tempfile.gettempdir()) / "mediatoolkit_downloads"))
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

JOB_TTL_SECONDS = 1800  # 30 minutes

app = FastAPI(title="Media Toolkit — MP4 & MP3 Downloader", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


PLATFORM_PATTERNS: list[tuple[str, str, tuple[str, ...]]] = [
    ("youtube", "YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com", "music.youtube.com")),
    ("tiktok", "TikTok", ("tiktok.com", "vt.tiktok.com", "vm.tiktok.com")),
    ("instagram", "Instagram", ("instagram.com", "instagr.am")),
    ("twitter", "X (Twitter)", ("twitter.com", "x.com", "t.co")),
    ("facebook", "Facebook", ("facebook.com", "fb.watch", "fb.com")),
    ("soundcloud", "SoundCloud", ("soundcloud.com", "on.soundcloud.com")),
    ("vimeo", "Vimeo", ("vimeo.com", "player.vimeo.com")),
    ("twitch", "Twitch", ("twitch.tv", "clips.twitch.tv")),
    ("reddit", "Reddit", ("reddit.com", "redd.it")),
    ("bilibili", "Bilibili", ("bilibili.com", "b23.tv")),
    ("dailymotion", "Dailymotion", ("dailymotion.com", "dai.ly")),
    ("pinterest", "Pinterest", ("pinterest.com", "pin.it")),
]


def get_ffmpeg_path() -> str:
    """Return path to an available ffmpeg executable."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


_cookie_lock = threading.Lock()
_cookie_cache_value: str | None = None
_cookie_file_path = DOWNLOADS_DIR / "_ytdlp_cookies.txt"


def get_cookiefile_path() -> str | None:
    """Write YTDLP_COOKIES / YTDLP_COOKIES_B64 env var to a temporary cookie file if configured."""
    global _cookie_cache_value
    raw = os.environ.get("YTDLP_COOKIES", "").strip()
    if not raw:
        b64_val = os.environ.get("YTDLP_COOKIES_B64", "").strip()
        if b64_val:
            try:
                raw = base64.b64decode(b64_val).decode("utf-8", errors="replace").strip()
            except Exception:
                raw = ""
    if not raw:
        return None

    normalized = raw.replace("\\n", "\n")
    with _cookie_lock:
        if _cookie_cache_value != normalized or not _cookie_file_path.exists():
            _cookie_file_path.write_text(normalized + "\n", encoding="utf-8")
            _cookie_cache_value = normalized
    return str(_cookie_file_path)


def build_base_ydl_opts() -> dict[str, Any]:
    """Return shared yt-dlp options configured for both local and cloud container runtimes."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "remote_components": ["ejs:github"],
    }
    node_path = shutil.which("node")
    if node_path:
        opts["js_runtimes"] = {"node": {"path": node_path}}
    cookiefile = get_cookiefile_path()
    if cookiefile:
        opts["cookiefile"] = cookiefile
    return opts


def format_ydl_error(exc: Exception) -> str:
    """Format yt-dlp error with actionable context for cloud deployments."""
    raw = str(exc) or "Link tidak dapat diakses."
    last_line = raw.splitlines()[-1]
    lowered = raw.lower()
    if (
        ("sign in to confirm" in lowered or "not a bot" in lowered or "only works when logged-in" in lowered)
        and not get_cookiefile_path()
    ):
        return (
            f"{last_line} — Platform ini membatasi akses anonim dari IP server cloud. "
            "Admin dapat menambahkan variabel YTDLP_COOKIES (format Netscape cookies.txt) di Railway."
        )
    return last_line


def validate_public_url(raw_url: str) -> str:
    """Validate that the URL is http(s) and does not point to local/private networks."""
    url = raw_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL tidak boleh kosong.")

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL harus diawali dengan http:// atau https://")

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(status_code=400, detail="Host URL tidak valid.")

    lowered = hostname.lower()
    if lowered in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise HTTPException(status_code=400, detail="URL lokal tidak diizinkan.")

    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=400, detail="IP privat atau lokal tidak diizinkan.")
    except ValueError:
        try:
            resolved_ip = ipaddress.ip_address(socket.gethostbyname(hostname))
            if resolved_ip.is_private or resolved_ip.is_loopback or resolved_ip.is_link_local:
                raise HTTPException(status_code=400, detail="Domain mengarah ke alamat lokal.")
        except socket.gaierror:
            pass

    return url


def detect_platform(url: str, extractor_key: str | None = None) -> dict[str, str]:
    """Detect platform id and display name from URL and/or yt-dlp extractor."""
    if extractor_key:
        ext_lower = extractor_key.lower()
        for pid, pname, _ in PLATFORM_PATTERNS:
            if pid in ext_lower:
                return {"id": pid, "name": pname}
        if ext_lower not in ("generic",):
            clean_name = re.sub(r"(?i)(tab|ie|watch|video|clip)$", "", extractor_key).strip()
            if clean_name:
                return {"id": ext_lower, "name": clean_name}

    hostname = (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")
    for pid, pname, domains in PLATFORM_PATTERNS:
        if any(hostname == d or hostname.endswith(f".{d}") for d in domains):
            return {"id": pid, "name": pname}

    return {"id": "web", "name": hostname or "Web Video"}


def format_duration(seconds: float | int | None) -> str:
    """Format seconds into MM:SS or HH:MM:SS."""
    if not seconds or seconds <= 0:
        return "Live / Unknown"
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_bytes(size: float | int | None) -> str | None:
    """Format byte count into human-readable string."""
    if not size or size <= 0:
        return None
    units = ["B", "KB", "MB", "GB"]
    val = float(size)
    for unit in units:
        if val < 1024.0:
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.2f} TB"


def resolution_label(width: int | None, height: int | None) -> str:
    """Label landscape formats using their actual dimensions, including cinema crops."""
    if not width or not height:
        return f"{width or '?'}×{height or '?'}" if width or height else "Resolusi otomatis"

    dimensions = f"{width}×{height}"
    # A cinema crop can be shorter than the standard frame. Require a plausible
    # landscape aspect ratio so portrait and unusually wide formats stay explicit.
    ratio = width / height
    if 1.74 <= ratio <= 2.5:
        for min_width, min_height, label in (
            (7680, 3072, "8K UHD" if ratio <= 1.85 else "8K"),
            (3840, 1536, "4K UHD" if ratio <= 1.85 else "4K"),
            (2560, 1024, "QHD"),
            (1920, 768, "Full HD"),
            (1280, 512, "HD"),
        ):
            if width >= min_width:
                return f"{label} ({dimensions})" if height >= min_height else dimensions
    return dimensions


def build_mp4_options(formats: list[dict[str, Any]], duration: float | None) -> list[dict[str, Any]]:
    """Extract unique MP4 resolution options sorted from highest to lowest."""
    best_audio_size = 0
    for fmt in formats:
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none"):
            size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
            if size > best_audio_size:
                best_audio_size = size

    by_resolution: dict[str, dict[str, Any]] = {}
    for fmt in formats:
        vcodec = fmt.get("vcodec")
        width = fmt.get("width")
        height = fmt.get("height")
        width = width if isinstance(width, int) and width > 0 else None
        height = height if isinstance(height, int) and height > 0 else None
        if not vcodec or vcodec == "none" or not (width or height):
            continue

        has_audio = fmt.get("acodec") not in (None, "none")
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if not size and fmt.get("tbr") and duration:
            size = int((fmt["tbr"] * 1000 / 8) * duration)
        if size and not has_audio and best_audio_size:
            size += best_audio_size

        fps = fmt.get("fps")
        fps = round(float(fps), 3) if isinstance(fps, (int, float)) and fps > 0 else None
        quality = f"{width or 0}x{height or 0}" + (f"@{fps:g}" if fps else "")
        tbr = fmt.get("tbr") or 0
        is_mp4_native = fmt.get("ext") == "mp4"

        candidate = {
            "quality": quality,
            "width": width,
            "height": height,
            "label": resolution_label(width, height),
            "fps": fps,
            "ext": "mp4",
            "estimated_size": format_bytes(size),
            "_score": (1 if is_mp4_native else 0, 1 if has_audio else 0, tbr),
        }

        existing = by_resolution.get(quality)
        if not existing or candidate["_score"] > existing["_score"]:
            by_resolution[quality] = candidate

    options = sorted(by_resolution.values(), key=lambda item: (
        (item["width"] or 0) * (item["height"] or 0), item["height"] or 0,
        item["width"] or 0, item["fps"] or 0,
    ), reverse=True)
    for opt in options:
        opt.pop("_score", None)

    if not options and any(f.get("vcodec") not in (None, "none") for f in formats):
        options.append(
            {
                "quality": "best",
                "height": 0,
                "label": "Best Available (MP4)",
                "fps": None,
                "ext": "mp4",
                "estimated_size": None,
            }
        )
    return options


def build_mp3_options(duration: float | None) -> list[dict[str, Any]]:
    """Build standard MP3 audio quality options with estimated sizes."""
    bitrates = [
        ("320", "320 kbps (Studio / Terbaik)"),
        ("256", "256 kbps (Tinggi)"),
        ("192", "192 kbps (Standar / Seimbang)"),
        ("128", "128 kbps (Hemat Ukuran)"),
    ]
    options: list[dict[str, Any]] = []
    for kbps, label in bitrates:
        est_size = None
        if duration and duration > 0:
            est_size = format_bytes((int(kbps) * 1000 / 8) * duration)
        options.append(
            {
                "quality": kbps,
                "bitrate": int(kbps),
                "label": label,
                "ext": "mp3",
                "estimated_size": est_size,
            }
        )
    return options


class InspectRequest(BaseModel):
    url: str


class DownloadRequest(BaseModel):
    url: str
    format_type: Literal["mp4", "mp3"]
    quality: str = Field(default="720", min_length=1, max_length=32)


@dataclass
class JobState:
    job_id: str
    status: str = "queued"  # queued | downloading | converting | completed | error
    percent: float = 0.0
    stage_label: str = "Menyiapkan antrian..."
    speed: str | None = None
    eta: str | None = None
    downloaded: str | None = None
    total: str | None = None
    filename: str | None = None
    file_path: str | None = None
    file_size: str | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    stream_index: int = 0


jobs_lock = threading.Lock()
jobs: dict[str, JobState] = {}


def cleanup_old_jobs() -> None:
    """Remove expired temporary directories and job entries."""
    now = time.time()
    expired_ids: list[str] = []
    with jobs_lock:
        for jid, state in jobs.items():
            if now - state.created_at > JOB_TTL_SECONDS:
                expired_ids.append(jid)
        for jid in expired_ids:
            jobs.pop(jid, None)

    for jid in expired_ids:
        shutil.rmtree(DOWNLOADS_DIR / jid, ignore_errors=True)

    # Also clean orphaned folders on disk
    for path in DOWNLOADS_DIR.iterdir():
        if path.is_dir():
            try:
                if now - path.stat().st_mtime > JOB_TTL_SECONDS:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass


def update_job(job_id: str, **kwargs: Any) -> None:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return
        for key, value in kwargs.items():
            setattr(job, key, value)


def get_job_snapshot(job_id: str) -> dict[str, Any] | None:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return None
        data = asdict(job)
        data.pop("file_path", None)
        data.pop("created_at", None)
        return data


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:160] or "media"


def run_download_job(job_id: str, url: str, format_type: Literal["mp4", "mp3"], quality: str) -> None:
    """Execute yt-dlp download and optional FFmpeg conversion in a worker thread."""
    job_dir = DOWNLOADS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_path = get_ffmpeg_path()

    seen_files: set[str] = set()

    def progress_hook(d: dict[str, Any]) -> None:
        status = d.get("status")
        filename = d.get("filename", "")
        if filename and filename not in seen_files:
            seen_files.add(filename)
            update_job(job_id, stream_index=len(seen_files))

        if status == "downloading":
            total_bytes = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded_bytes = d.get("downloaded_bytes") or 0
            raw_pct = (downloaded_bytes / total_bytes * 100.0) if total_bytes > 0 else 0.0
            # Keep room up to 94% for post-processing/FFmpeg merge
            capped_pct = min(round(raw_pct * 0.94, 1), 94.0)

            speed_val = d.get("speed")
            eta_val = d.get("eta")

            with jobs_lock:
                stream_no = jobs[job_id].stream_index if job_id in jobs else 1

            if format_type == "mp4":
                stage = "Mengunduh video..." if stream_no <= 1 else "Mengunduh audio..."
            else:
                stage = "Mengunduh stream audio..."

            update_job(
                job_id,
                status="downloading",
                percent=capped_pct,
                stage_label=stage,
                speed=f"{format_bytes(speed_val)}/s" if speed_val else None,
                eta=f"{int(eta_val)} dtk" if eta_val is not None else None,
                downloaded=format_bytes(downloaded_bytes),
                total=format_bytes(total_bytes),
            )
        elif status == "finished":
            update_job(
                job_id,
                status="converting",
                percent=95.0,
                stage_label="Memproses & menggabungkan dengan FFmpeg..."
                if format_type == "mp4"
                else "Mengonversi audio ke MP3 dengan FFmpeg...",
                speed=None,
                eta=None,
            )

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if d.get("status") == "started":
            update_job(
                job_id,
                status="converting",
                percent=97.0,
                stage_label="FFmpeg sedang memfinalisasi file...",
            )

    ydl_opts: dict[str, Any] = {
        **build_base_ydl_opts(),
        "outtmpl": str(job_dir / "%(title).120B.%(ext)s"),
        "ffmpeg_location": ffmpeg_path,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "restrictfilenames": False,
        "windowsfilenames": True,
    }

    if format_type == "mp4":
        dimensions = re.fullmatch(r"(\d+)x(\d+)(?:@(\d+(?:\.\d+)?))?", quality)
        if dimensions:
            width, height = int(dimensions[1]), int(dimensions[2])
            filters = (f"[width={width}]" if width else "") + (f"[height={height}]" if height else "")
            if dimensions[3]:
                fps = float(dimensions[3])
                filters += f"[fps>={max(0, fps - 0.001):.3f}][fps<={fps + 0.001:.3f}]"
            # Match the selected dimensions and frame rate before merging audio.
            ydl_opts["format"] = (
                f"bestvideo{filters}[ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo{filters}+bestaudio/"
                f"best{filters}[ext=mp4]/best{filters}"
            )
        elif quality.isdigit():
            h = int(quality)
            # Prefer H.264/AAC mp4 for maximum compatibility across players, fallback to any format merged into mp4
            ydl_opts["format"] = (
                f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio/"
                f"best[height<={h}][ext=mp4]/"
                f"best[height<={h}]/best"
            )
        else:
            ydl_opts["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        ydl_opts["merge_output_format"] = "mp4"
        ydl_opts["postprocessors"] = [
            {"key": "FFmpegVideoConvertor", "preferedformat": "mp4"},
        ]
    else:
        bitrate = quality if quality in ("320", "256", "192", "128") else "192"
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": bitrate,
            }
        ]

    try:
        update_job(job_id, status="downloading", percent=2.0, stage_label="Menghubungi sumber media...")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        # Locate resulting file inside job_dir
        target_ext = f".{format_type}"
        candidates = [
            p for p in job_dir.iterdir()
            if p.is_file() and not p.name.endswith(".part") and not p.name.endswith(".ytdl")
        ]
        exact_matches = [p for p in candidates if p.suffix.lower() == target_ext]
        output_file = exact_matches[0] if exact_matches else (candidates[0] if candidates else None)

        if not output_file or not output_file.exists():
            raise RuntimeError("File hasil unduhan tidak ditemukan setelah proses selesai.")

        title = sanitize_filename(info.get("title") or output_file.stem)
        final_name = f"{title}.{format_type}"
        file_size_bytes = output_file.stat().st_size

        update_job(
            job_id,
            status="completed",
            percent=100.0,
            stage_label="Selesai! File siap diunduh.",
            filename=final_name,
            file_path=str(output_file),
            file_size=format_bytes(file_size_bytes),
            speed=None,
            eta=None,
        )
    except yt_dlp.utils.DownloadError as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        update_job(
            job_id,
            status="error",
            stage_label="Gagal mengunduh media",
            error=f"Gagal mengunduh: {format_ydl_error(exc)}",
        )
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        update_job(
            job_id,
            status="error",
            stage_label="Terjadi kesalahan",
            error=str(exc),
        )


@app.post("/api/inspect")
async def inspect_media(payload: InspectRequest) -> dict[str, Any]:
    """Fetch video/audio metadata, detect platform, and return MP4/MP3 options."""
    cleanup_old_jobs()
    url = validate_public_url(payload.url)

    def _extract() -> dict[str, Any]:
        ydl_opts = {
            **build_base_ydl_opts(),
            "skip_download": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        info = await asyncio.to_thread(_extract)
    except yt_dlp.utils.DownloadError as exc:
        raise HTTPException(status_code=400, detail=f"Tidak bisa membaca link: {format_ydl_error(exc)}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Terjadi kesalahan: {exc}") from exc

    if not info:
        raise HTTPException(status_code=404, detail="Informasi media tidak ditemukan.")

    # Handle playlist-like wrapper if any
    if info.get("_type") == "playlist" and info.get("entries"):
        info = next((e for e in info["entries"] if e), info)

    formats = info.get("formats") or []
    duration = info.get("duration")
    platform = detect_platform(url, info.get("extractor_key") or info.get("extractor"))
    mp4_options = build_mp4_options(formats, duration)
    mp3_options = build_mp3_options(duration)

    raw_thumb = info.get("thumbnail") or ""
    if not raw_thumb and info.get("thumbnails"):
        raw_thumb = info["thumbnails"][-1].get("url", "")

    return {
        "url": url,
        "title": info.get("title") or "Untitled Media",
        "uploader": info.get("uploader") or info.get("channel") or platform["name"],
        "duration": duration,
        "duration_formatted": format_duration(duration),
        "thumbnail": f"/api/thumbnail?url={urllib.parse.quote(raw_thumb, safe='')}" if raw_thumb else None,
        "platform": platform,
        "has_video": len(mp4_options) > 0,
        "mp4_options": mp4_options,
        "mp3_options": mp3_options,
    }


@app.get("/api/thumbnail")
async def proxy_thumbnail(url: str = Query(...)) -> Response:
    """Proxy thumbnail image so cross-origin hotlink protections do not break previews."""
    validated_url = validate_public_url(url)

    def _fetch() -> tuple[bytes, str]:
        req = urllib.request.Request(
            validated_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            ctype = resp.headers.get("Content-Type", "image/jpeg")
            if not ctype.startswith("image/"):
                raise ValueError("URL bukan gambar.")
            data = resp.read(5 * 1024 * 1024)  # max 5 MB
            return data, ctype

    try:
        data, content_type = await asyncio.to_thread(_fetch)
        return Response(content=data, media_type=content_type, headers={"Cache-Control": "public, max-age=3600"})
    except Exception as exc:
        raise HTTPException(status_code=404, detail="Thumbnail tidak tersedia.") from exc


@app.post("/api/download")
async def start_download(payload: DownloadRequest) -> dict[str, str]:
    """Start background download/conversion job and return job_id."""
    cleanup_old_jobs()
    url = validate_public_url(payload.url)
    job_id = uuid.uuid4().hex

    with jobs_lock:
        jobs[job_id] = JobState(job_id=job_id)

    thread = threading.Thread(
        target=run_download_job,
        args=(job_id, url, payload.format_type, payload.quality),
        daemon=True,
    )
    thread.start()
    return {"job_id": job_id}


@app.get("/api/progress/{job_id}")
async def stream_progress(job_id: str) -> StreamingResponse:
    """Stream real-time download/conversion progress via Server-Sent Events (SSE)."""
    if get_job_snapshot(job_id) is None:
        raise HTTPException(status_code=404, detail="Job tidak ditemukan.")

    async def event_generator():
        last_payload = ""
        while True:
            snapshot = get_job_snapshot(job_id)
            if snapshot is None:
                yield f"data: {json.dumps({'status': 'error', 'error': 'Job kedaluwarsa'})}\n\n"
                break

            serialized = json.dumps(snapshot)
            if serialized != last_payload:
                yield f"data: {serialized}\n\n"
                last_payload = serialized

            if snapshot["status"] in ("completed", "error"):
                break

            await asyncio.sleep(0.35)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _cleanup_job_after_download(job_id: str) -> None:
    time.sleep(120)
    with jobs_lock:
        jobs.pop(job_id, None)
    shutil.rmtree(DOWNLOADS_DIR / job_id, ignore_errors=True)


@app.get("/api/file/{job_id}")
async def download_file(job_id: str, background_tasks: BackgroundTasks) -> FileResponse:
    """Serve the finished MP4 or MP3 file and schedule temporary file cleanup."""
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="File tidak ditemukan atau sudah kedaluwarsa.")
        if job.status != "completed" or not job.file_path:
            raise HTTPException(status_code=400, detail="File belum selesai diproses.")
        file_path = Path(job.file_path)
        filename = job.filename or file_path.name

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File sudah dihapus dari server.")

    media_type = "video/mp4" if file_path.suffix.lower() == ".mp4" else "audio/mpeg"
    background_tasks.add_task(_cleanup_job_after_download, job_id)
    return FileResponse(
        path=file_path,
        filename=filename,
        media_type=media_type,
    )


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    node_path = shutil.which("node")
    node_version = None
    if node_path:
        try:
            result = subprocess.run(
                [node_path, "--version"],
                capture_output=True,
                check=True,
                text=True,
                timeout=2,
            )
            node_version = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass

    return {
        "status": "ok",
        "ffmpeg": Path(get_ffmpeg_path()).name,
        "yt_dlp": yt_dlp.version.__version__,
        "node": bool(node_path),
        "node_version": node_version,
        "cookies_configured": bool(get_cookiefile_path()),
    }


STATIC_DIR.mkdir(exist_ok=True)
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
