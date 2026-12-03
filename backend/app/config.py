"""Application configuration.

All paths can be overridden with environment variables so tests and other
machines can run the app without touching the real research data.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SUPPORTED_EXTENSIONS = {".heic", ".heif", ".jpg", ".jpeg", ".png"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    default_photo_dir: Path
    frontend_dist: Path
    default_collection_dir: Path = Path(".")
    annotator: str = "annotator"
    legacy_file: Path = PROJECT_ROOT / "arabic gravestones ground truth.txt"
    thumb_size: int = 360
    preview_size: int = 2560
    jpeg_quality: int = 90
    warm_cache_on_import: bool = True
    # Local vision-language model (scripts/install-qwen.ps1 puts files under models_root).
    models_root: Path = PROJECT_ROOT
    vlm_server_cmd: tuple[str, ...] | None = None  # override the engine command (tests)
    vlm_threads: int = 0  # 0 = number of logical CPUs minus 2
    vlm_ctx: int = 8192
    vlm_max_side: int = 1280  # long side (px) of the image sent to the model
    vlm_min_free_ram_gb: float = 2.5  # refuse to load the model below this much free RAM
    vlm_idle_unload_s: int = 900  # unload the model after this many idle seconds (0 = never)
    # --- multi-user security (Phase 3) ---
    session_idle_minutes: int = 120  # a session ends after this long without a request
    session_max_hours: int = 12  # ... and at the latest this long after login
    cookie_secure: bool = False  # True behind HTTPS (deployment): cookies are never sent over HTTP
    login_window_minutes: int = 15
    login_max_failures_user: int = 5  # failed logins per user name per window, then locked out
    login_max_failures_ip: int = 30  # failed logins per client address per window
    password_hash_n: int = 2**15  # scrypt cost (N); r=8, p=1 -> 32 MiB per hash
    bootstrap_admin: bool = True  # create 'admin' with a one-time password when there are no users
    lock_ttl_seconds: int = 120  # an editing lock expires unless renewed (heartbeat)
    api_docs: bool = False  # /docs and /openapi.json (off by default: they describe every endpoint)
    allowed_hosts: tuple[str, ...] = ()  # Host header allow-list for deployment ('' = any)
    backup_interval_hours: float = 24.0  # automatic database backup (0 = off)
    backup_keep: int = 14  # automatic backups kept (manual and migration backups are never pruned)
    trust_proxy_headers: bool = False  # take the client address from X-Forwarded-For (reverse proxy)
    # --- bulk AI transcription ---
    bulk_worker: bool = True  # run the background worker thread (tests drive it step by step instead)
    bulk_autoresume: bool = True  # continue an interrupted job after a restart (False = wait for Resume)
    gemini_max_side: int = 2048  # long side (px) of the photo sent to Gemini (re-encoded, no metadata)
    gemini_timeout_s: int = 120  # per request
    # Local .env files searched for GEMINI_API_KEY / GOOGLE_API_KEY (read in place, never copied). Empty in
    # tests so they can never pick up a real key.
    env_files: tuple[Path, ...] = ()

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def gemini_key_file(self) -> Path:
        return self.secrets_dir / "gemini_api_key.txt"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tombstone_studio.db"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def export_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def initial_password_file(self) -> Path:
        return self.data_dir / "initial-admin-password.txt"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.cache_dir, self.export_dir, self.log_dir, self.backup_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    return Settings(
        data_dir=Path(os.environ.get("TOMBSTONE_DATA_DIR", PROJECT_ROOT / "data")).resolve(),
        default_photo_dir=Path(
            os.environ.get("TOMBSTONE_PHOTO_DIR", r"C:\TombstoneAI\photos final")
        ),
        frontend_dist=Path(
            os.environ.get("TOMBSTONE_FRONTEND_DIST", PROJECT_ROOT / "frontend" / "dist")
        ),
        default_collection_dir=Path(
            os.path.expandvars(
                os.environ.get(
                    "TOMBSTONE_COLLECTION_DIR",
                    str(Path("%USERPROFILE%", "Downloads", "arabic gravestones", "arabic gravestones")),
                )
            )
        ),
        annotator=os.environ.get("TOMBSTONE_ANNOTATOR", "annotator"),
        legacy_file=Path(
            os.environ.get("TOMBSTONE_LEGACY_FILE", PROJECT_ROOT / "arabic gravestones ground truth.txt")
        ),
        warm_cache_on_import=os.environ.get("TOMBSTONE_WARM_CACHE", "1") != "0",
        models_root=Path(os.environ.get("TOMBSTONE_MODELS_ROOT", PROJECT_ROOT)).resolve(),
        vlm_threads=int(os.environ.get("TOMBSTONE_VLM_THREADS", "0")),
        vlm_ctx=int(os.environ.get("TOMBSTONE_VLM_CTX", "8192")),
        vlm_max_side=int(os.environ.get("TOMBSTONE_VLM_MAX_SIDE", "1280")),
        vlm_min_free_ram_gb=float(os.environ.get("TOMBSTONE_VLM_MIN_FREE_RAM_GB", "2.5")),
        vlm_idle_unload_s=int(os.environ.get("TOMBSTONE_VLM_IDLE_UNLOAD_S", "900")),
        session_idle_minutes=int(os.environ.get("TOMBSTONE_SESSION_IDLE_MINUTES", "120")),
        session_max_hours=int(os.environ.get("TOMBSTONE_SESSION_MAX_HOURS", "12")),
        cookie_secure=_flag("TOMBSTONE_COOKIE_SECURE", False),
        login_max_failures_user=int(os.environ.get("TOMBSTONE_LOGIN_MAX_FAILURES", "5")),
        bootstrap_admin=_flag("TOMBSTONE_BOOTSTRAP_ADMIN", True),
        api_docs=_flag("TOMBSTONE_API_DOCS", False),
        allowed_hosts=tuple(
            h.strip() for h in os.environ.get("TOMBSTONE_ALLOWED_HOSTS", "").split(",") if h.strip()
        ),
        backup_interval_hours=float(os.environ.get("TOMBSTONE_BACKUP_INTERVAL_HOURS", "24")),
        backup_keep=int(os.environ.get("TOMBSTONE_BACKUP_KEEP", "14")),
        trust_proxy_headers=_flag("TOMBSTONE_TRUST_PROXY", False),
        bulk_autoresume=_flag("TOMBSTONE_BULK_AUTORESUME", True),
        gemini_max_side=int(os.environ.get("TOMBSTONE_GEMINI_MAX_SIDE", "2048")),
        gemini_timeout_s=int(os.environ.get("TOMBSTONE_GEMINI_TIMEOUT_S", "120")),
        env_files=tuple(
            Path(p) for p in (
                [x for x in os.environ.get("TOMBSTONE_ENV_FILES", "").split(os.pathsep) if x.strip()]
                or [str(PROJECT_ROOT / ".env"), r"C:\TombstoneAI\.env"]  # this app, then the earlier project
            )
        ),
    )


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")
