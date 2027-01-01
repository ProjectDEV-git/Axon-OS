"""AI Model Marketplace — model catalog, download management, disk monitoring.

Provides a D-Bus interface (org.axonos.ModelMarketplace) for browsing
available models, managing downloads, and monitoring disk usage. Talks
to Ollama for actual model operations and maintains a local catalog
of recommended models with metadata.
"""

import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import dbus
import dbus.mainloop.glib
import dbus.service
from _log_helper import resolve_logger as configure_app_logger
from brain_ollama import _PULL_READ_TIMEOUT, _ollama_error_message
from gi.repository import GLib

_this = str(Path(__file__).resolve().parent)
if _this not in sys.path:
    sys.path.insert(0, _this)
from constants import AXON_DIR, OLLAMA_BASE_URL
from service_base import ServiceBase
from service_utils import rate_limited

log = configure_app_logger("axon-marketplace", level=__import__("logging").INFO)

import urllib.error
import urllib.request

CATALOG_FILE = AXON_DIR / "model_catalog.json"

_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*\Z")
_MAX_MODEL_NAME_LEN = 256


def _validate_model_name(name: str) -> bool:
    """True if name is a safe Ollama model tag."""
    if not isinstance(name, str) or not name:
        return False
    if len(name) > _MAX_MODEL_NAME_LEN or ".." in name:
        return False
    return bool(_MODEL_NAME_RE.match(name))


# Curated catalog. Tags, sizes and licences checked on the Ollama registry, 2026-12-31.
DEFAULT_CATALOG = [
    {
        "name": "qwen3.5:0.8b",
        "family": "qwen",
        "size_category": "tiny",
        "description": "Fastest option, for short commands and very small machines",
        "use_case": "speed",
        "parameters": "752M",
        "quantization": "Q8_0",
        "license": "Apache 2.0",
        "tags": ["fast", "minimal", "classification"],
    },
    {
        "name": "qwen3.5:2b",
        "family": "qwen",
        "size_category": "small",
        "description": "Light everyday chat on modest hardware",
        "use_case": "speed",
        "parameters": "1.9B",
        "quantization": "Q8_0",
        "license": "Apache 2.0",
        "tags": ["fast", "lightweight", "vision"],
    },
    {
        "name": "qwen3.5:4b",
        "family": "qwen",
        "size_category": "small",
        "description": "Everyday chat, summaries and desktop context",
        "use_case": "general",
        "parameters": "4.2B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["general", "balanced", "vision"],
    },
    {
        "name": "qwen3.5:9b",
        "family": "qwen",
        "size_category": "medium",
        "description": "Stronger reasoning, writing and code for 8 GB graphics cards",
        "use_case": "general",
        "parameters": "9.0B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["general", "reasoning", "code", "vision"],
    },
    {
        "name": "gemma4:e4b",
        "family": "gemma",
        "size_category": "medium",
        "description": "Google model that also understands images and audio",
        "use_case": "general",
        "parameters": "7.5B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["general", "vision", "audio", "google"],
    },
    {
        "name": "gemma4:12b",
        "family": "gemma",
        "size_category": "large",
        "description": "Deep reasoning for 12 GB graphics cards",
        "use_case": "general",
        "parameters": "11.9B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["reasoning", "vision", "google"],
    },
    {
        "name": "granite4.2:8b",
        "family": "granite",
        "size_category": "medium",
        "description": "IBM model for documents and tool use",
        "use_case": "general",
        "parameters": "8.8B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["general", "tools", "ibm"],
    },
    {
        "name": "ministral-3:8b",
        "family": "mistral",
        "size_category": "medium",
        "description": "Mistral model with image understanding and tool use",
        "use_case": "general",
        "parameters": "8.9B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["general", "tools", "vision"],
    },
    {
        "name": "gpt-oss:20b",
        "family": "gpt-oss",
        "size_category": "large",
        "description": "OpenAI open-weight reasoning model for 16 GB graphics cards",
        "use_case": "general",
        "parameters": "20.9B",
        "quantization": "MXFP4",
        "license": "Apache 2.0",
        "tags": ["reasoning", "tools", "openai"],
    },
    {
        "name": "qwen3.8:27b",
        "family": "qwen",
        "size_category": "large",
        "description": "Code and the hardest problems, for 24 GB graphics cards",
        "use_case": "code",
        "parameters": "27.3B",
        "quantization": "Q4_K_M",
        "license": "Apache 2.0",
        "tags": ["code", "reasoning", "vision"],
    },
    {
        "name": "nomic-embed-text",
        "family": "nomic",
        "size_category": "tiny",
        "description": "Text embedding model for semantic search (used by Axon Search)",
        "use_case": "embedding",
        "parameters": "137M",
        "quantization": "f16",
        "license": "Apache 2.0",
        "tags": ["embedding", "search", "vector"],
    },
]

# Entries Axon used to write to CATALOG_FILE itself; anything else there is the user's own.
_RETIRED_MODELS = {
    "llama3.2:3b",
    "llama3.2:1b",
    "mistral:7b",
    "qwen2.5:7b",
    "codellama:7b",
    "deepseek-coder:6.7b",
    "phi3:mini",
    "gemma2:9b",
    "neural-chat:7b",
}


def _is_http_url(url):
    """urllib also opens file:// and custom schemes; only HTTP(S) is expected."""
    if url.startswith(("http://", "https://")):
        return True
    log.warning("Refusing non-HTTP URL: %s", url)
    return False


def _http_get(url, timeout=5.0):
    if not _is_http_url(url):
        return None
    req = urllib.request.Request(url)
    try:
        return urllib.request.urlopen(req, timeout=timeout)  # nosec B310 - http(s) only
    except Exception as exc:
        log.debug("HTTP GET %s failed: %s", url, exc)
        return None


def _open_post(url, payload, timeout):
    """POST JSON and return the open response. Raises on failure."""
    if not _is_http_url(url):
        raise ValueError("only http and https addresses are allowed")
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)  # nosec B310 - http(s) only


def _http_post(url, payload, timeout=10.0):
    try:
        return _open_post(url, payload, timeout)
    except Exception as exc:
        log.debug("HTTP POST %s failed: %s", url, exc)
        return None


class ModelMarketplaceService(ServiceBase):
    BUS_NAME = "org.axonos.ModelMarketplace"
    OBJECT_PATH = "/org/axonos/ModelMarketplace"
    SERVICE_NAME = "axon-marketplace"

    def _setup(self):
        self._catalog = self._load_catalog()
        self._downloads: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # D-Bus API
    # ------------------------------------------------------------------

    @dbus.service.method("org.axonos.ModelMarketplace", out_signature="s")
    def ListCatalog(self):
        """Return the full model catalog as JSON."""
        return json.dumps(self._catalog)

    @rate_limited(rate=200, window_seconds=60)
    @dbus.service.method("org.axonos.ModelMarketplace", in_signature="s", out_signature="s")
    def SearchCatalog(self, query):
        """Search catalog by name, description, or tags."""
        if not query:
            return json.dumps(self._catalog)
        q = query.lower()
        results = [
            m
            for m in self._catalog
            if q in m["name"].lower()
            or q in m.get("description", "").lower()
            or any(q in tag for tag in m.get("tags", []))
        ]
        return json.dumps(results)

    @dbus.service.method("org.axonos.ModelMarketplace", out_signature="s")
    def ListInstalled(self):
        """Return models currently pulled into Ollama."""
        try:
            resp = _http_get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3.0)
            if resp is None:
                return "[]"
            try:
                if resp.status == 200:
                    data = json.loads(resp.read().decode())
                    models = data.get("models", [])
                    enriched = []
                    for m in models:
                        info = self._find_in_catalog(m["name"])
                        enriched.append(
                            {
                                "name": m["name"],
                                "size": m.get("size", 0),
                                "size_gb": round(m.get("size", 0) / (1024**3), 2),
                                "modified": m.get("modified_at", ""),
                                "family": info.get("family", "unknown") if info else "unknown",
                                "description": info.get("description", "") if info else "",
                            }
                        )
                    return json.dumps(enriched)
            finally:
                resp.close()
        except Exception as e:
            return json.dumps({"error": str(e)})
        return "[]"

    @dbus.service.method("org.axonos.ModelMarketplace", in_signature="s", out_signature="b")
    def PullModel(self, model_name):
        """Start downloading a model. Returns True if started."""
        if not _validate_model_name(model_name):
            return False
        with self._lock:
            current = self._downloads.get(model_name)
            if current and not current["status"].startswith("error"):
                return False
            self._downloads[model_name] = {
                "status": "downloading",
                "progress": 0,
                "started": time.time(),
            }
        threading.Thread(target=self._do_pull, args=(model_name,), daemon=True).start()
        return True

    @dbus.service.method("org.axonos.ModelMarketplace", in_signature="s", out_signature="b")
    def DeleteModel(self, model_name):
        """Delete a pulled model from Ollama."""
        if not _validate_model_name(model_name):
            return False
        try:
            resp = _http_post(
                f"{OLLAMA_BASE_URL}/api/delete",
                {"name": model_name},
                timeout=10.0,
            )
            try:
                return resp is not None and resp.status == 200
            finally:
                if resp is not None:
                    resp.close()
        except Exception:
            return False

    @dbus.service.method("org.axonos.ModelMarketplace", out_signature="s")
    def GetDiskUsage(self):
        """Return disk usage information for models."""
        try:
            total_bytes = 0
            model_count = 0
            resp = _http_get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3.0)
            if resp is not None:
                try:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode())
                        for m in data.get("models", []):
                            total_bytes += m.get("size", 0)
                            model_count += 1
                finally:
                    resp.close()

            # Get system disk info
            stat = os.statvfs(str(AXON_DIR)) if AXON_DIR.exists() else None
            disk_total = stat.f_blocks * stat.f_frsize if stat else 0
            disk_free = stat.f_bavail * stat.f_frsize if stat else 0

            return json.dumps(
                {
                    "models_size_gb": round(total_bytes / (1024**3), 2),
                    "model_count": model_count,
                    "disk_total_gb": round(disk_total / (1024**3), 2),
                    "disk_free_gb": round(disk_free / (1024**3), 2),
                    "disk_used_percent": round((1 - disk_free / disk_total) * 100, 1)
                    if disk_total > 0
                    else 0,
                }
            )
        except Exception as e:
            return json.dumps({"error": str(e)})

    @dbus.service.method("org.axonos.ModelMarketplace", out_signature="s")
    def GetDownloadStatus(self):
        """Return status of active downloads."""
        with self._lock:
            return json.dumps(dict(self._downloads))

    @dbus.service.method("org.axonos.ModelMarketplace", out_signature="s")
    def GetRecommendations(self):
        """Get model recommendations based on installed models."""
        installed = json.loads(self.ListInstalled())
        installed_names = {m["name"] for m in installed} if isinstance(installed, list) else set()

        recommendations = []
        for model in self._catalog:
            if model["name"] not in installed_names:
                score: float = 0.0
                if model["use_case"] == "speed":
                    score = 0.9
                elif model["use_case"] == "general":
                    score = 0.8
                elif model["use_case"] == "code":
                    score = 0.7
                elif model["use_case"] == "embedding":
                    score = 0.6
                recommendations.append({**model, "relevance_score": score})

        recommendations.sort(key=lambda m: m["relevance_score"], reverse=True)
        return json.dumps(recommendations[:5])

    # ------------------------------------------------------------------
    # Signals
    # ------------------------------------------------------------------

    @dbus.service.signal("org.axonos.ModelMarketplace", signature="ssx")
    def PullProgress(self, model_name, status, progress):
        """Fires during model download. progress is 0-100 or -1 for indeterminate."""

    # ------------------------------------------------------------------
    # Background workers
    # ------------------------------------------------------------------

    def _set_download(self, model_name, status, progress):
        with self._lock:
            if model_name in self._downloads:
                self._downloads[model_name].update(status=status, progress=progress)

    def _do_pull(self, model_name):
        """Download a model; a failure ends with the status ``error: <reason>``."""
        try:
            status = ""
            with _open_post(
                f"{OLLAMA_BASE_URL}/api/pull", {"name": model_name}, _PULL_READ_TIMEOUT
            ) as resp:
                for raw_line in resp:
                    line = raw_line.decode().strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise RuntimeError(str(data["error"]))
                    status = data.get("status", "")
                    completed, total = data.get("completed", 0), data.get("total", 0)
                    progress = int(completed / total * 100) if total > 0 else -1
                    GLib.idle_add(self.PullProgress, model_name, status, progress)
                    self._set_download(model_name, status, progress)
            if status != "success":
                raise RuntimeError("the download stopped before it finished")
            self._set_download(model_name, "completed", 100)
        except Exception as e:
            network = isinstance(e, (urllib.error.URLError, OSError))
            reason = f"error: {_ollama_error_message(e) if network else e}"
            log.warning("Could not download %s: %s", model_name, reason)
            self._set_download(model_name, reason, -1)
            GLib.idle_add(self.PullProgress, model_name, reason, -1)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_catalog(self) -> list[dict]:
        """The built-in catalog plus any models the user added to CATALOG_FILE."""
        known = _RETIRED_MODELS | {m["name"] for m in DEFAULT_CATALOG}
        extra = []
        if CATALOG_FILE.exists():
            try:
                saved = json.loads(CATALOG_FILE.read_text())
                if isinstance(saved, list):
                    extra = [
                        m
                        for m in saved
                        if isinstance(m, dict) and m.get("name") and m["name"] not in known
                    ]
            except (OSError, ValueError) as e:
                log.warning("Catalog file unreadable, using the built-in list: %s", e)
        return DEFAULT_CATALOG + extra

    def _find_in_catalog(self, name: str) -> dict | None:
        for m in self._catalog:
            if m["name"] == name:
                return m
        return None


if __name__ == "__main__":
    ModelMarketplaceService.main()
