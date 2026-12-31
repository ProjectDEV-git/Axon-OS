#!/usr/bin/env python3
import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def get_system_ram():
    """Returns total system RAM in GB."""
    try:
        with open("/proc/meminfo") as f:
            meminfo = f.read()
        matched = re.search(r"MemTotal:\s+(\d+)\s+kB", meminfo)
        if matched:
            return int(matched.group(1)) / (1024 * 1024)
    except Exception as e:
        logger.warning("Failed to read /proc/meminfo: %s — defaulting to 8 GB", e)
    return 8.0  # Default fallback


def _sysfs_vram_gb(vendor_id):
    """Dedicated video memory (GB) of the largest card from this PCI vendor, or 0.0."""
    best = 0.0
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        try:
            vendor = (card / "device" / "vendor").read_text().strip().removeprefix("0x")
            total = int((card / "device" / "mem_info_vram_total").read_text().strip())
        except (OSError, ValueError):
            continue
        if vendor == vendor_id:
            best = max(best, round(total / 1024**3, 1))
    return best


def get_gpu_info():
    """
    Detects GPU vendor, model, and VRAM (in GB).
    Returns a dict with keys: 'vendor', 'model', 'vram', 'status'
    """
    # 1. Try NVIDIA
    if shutil.which("nvidia-smi"):
        try:
            # Query GPU name and total memory in MB
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            line = result.stdout.strip().split("\n")[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                name = parts[0]
                vram_mb = float(parts[1])
                return {
                    "vendor": "NVIDIA",
                    "model": name,
                    "vram": vram_mb / 1024.0,
                    "status": "detected",
                }
        except Exception as e:
            logger.debug("nvidia-smi detection failed: %s", e)
    if shutil.which("rocm-smi"):
        try:
            # Try to get VRAM from rocm-smi
            # ROCm-smi output formats vary, we search for card info or usage
            result = subprocess.run(
                ["rocm-smi", "--showmeminfo", "vram"],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            # Find lines like "VRAM Total Memory (B): 8589934592" or "VRAM Size: ... MB"
            vram_bytes = re.search(r"VRAM Total Memory \(B\):\s+(\d+)", result.stdout)
            if vram_bytes:
                vram_gb = int(vram_bytes.group(1)) / (1024 * 1024 * 1024)
                return {
                    "vendor": "AMD",
                    "model": "Radeon GPU (ROCm)",
                    "vram": vram_gb,
                    "status": "detected",
                }
        except Exception as e:
            logger.debug("rocm-smi detection failed: %s", e)

    # 3. Inspect /sys/class/drm or lspci as fallback for general GPUs
    try:
        # Check lspci for VGA/3D controller
        lspci_out = subprocess.check_output(["lspci"], text=True, timeout=10)
        if "NVIDIA" in lspci_out:
            return {
                "vendor": "NVIDIA",
                "model": "NVIDIA GPU (unconfigured)",
                "vram": 4.0,
                "status": "unsupported_driver",
            }
        elif "Advanced Micro Devices" in lspci_out or "ATI" in lspci_out:
            # amdgpu reports the real amount even without ROCm; 4 GB only if it can't
            amd_vram = _sysfs_vram_gb("1002")
            return {
                "vendor": "AMD",
                "model": "AMD Radeon GPU (unconfigured)",
                "vram": amd_vram if amd_vram else 4.0,
                "status": "unsupported_driver",
            }
        elif "Intel" in lspci_out:
            # Parse model string to distinguish Arc (discrete) from integrated
            model_str = ""
            for line in lspci_out.splitlines():
                if "Intel" in line and ("VGA" in line or "3D" in line or "Display" in line):
                    model_str = line
                    break

            if "Arc" in model_str:
                # Intel Arc discrete GPU
                if "A770" in model_str:
                    vram_gb = 16.0
                elif "A750" in model_str:
                    vram_gb = 8.0
                elif "A380" in model_str:
                    vram_gb = 6.0
                else:
                    vram_gb = 8.0  # conservative default for Arc
                return {
                    "vendor": "Intel",
                    "model": model_str.strip() if model_str else "Intel Arc GPU",
                    "vram": vram_gb,
                    "status": "detected",
                }
            else:
                return {
                    "vendor": "Intel",
                    "model": "Intel Integrated Graphics",
                    "vram": 2.0,
                    "status": "cpu_shared",
                }
    except Exception as e:
        logger.debug("lspci detection failed: %s", e)

    return {"vendor": "CPU", "model": "Generic System CPU", "vram": 0.0, "status": "fallback"}


# Tags, sizes and Apache 2.0 licences checked on the Ollama registry, 2026-12-31.
_MODELS = {
    "qwen3.5:0.8b": "Qwen 3.5 0.8B (1.3 GB): fastest, for short commands and quick tasks.",
    "qwen3.5:2b": "Qwen 3.5 2B (2.7 GB): light everyday chat on modest hardware.",
    "qwen3.5:4b": "Qwen 3.5 4B (3.3 GB): everyday chat, summaries and desktop context.",
    "qwen3.5:9b": "Qwen 3.5 9B (6.6 GB): stronger reasoning, writing and code.",
    "gemma4:12b": "Gemma 4 12B (8 GB): deep reasoning on a 12 GB graphics card.",
    "qwen3.8:27b": "Qwen 3.8 27B (18 GB): the hardest problems, on a 24 GB graphics card.",
}


def _pick_models(vendor, vram, ram):
    """Return (speed, general, deep) model tags for this hardware.

    Thresholds sit below the nominal sizes because drivers and the kernel report
    a little less than what is printed on the box (a 12 GB card shows 11.99).
    """
    if vendor in ("NVIDIA", "AMD"):
        if vram >= 22:
            return "qwen3.5:0.8b", "qwen3.5:9b", "qwen3.8:27b"
        if vram >= 11:
            return "qwen3.5:0.8b", "qwen3.5:9b", "gemma4:12b"
        if vram >= 7.5:
            return "qwen3.5:0.8b", "qwen3.5:4b", "qwen3.5:9b"
        if vram >= 5.5:
            return "qwen3.5:0.8b", "qwen3.5:4b", "qwen3.5:4b"
        return "qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b"
    if ram < 4:
        return "qwen3.5:0.8b", "qwen3.5:0.8b", "qwen3.5:0.8b"
    if ram >= 15:
        return "qwen3.5:0.8b", "qwen3.5:4b", "qwen3.5:9b"
    return "qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b"


def profile_hardware():
    ram = get_system_ram()
    gpu = get_gpu_info()
    picks = _pick_models(gpu["vendor"], gpu["vram"], ram)
    return {
        "hardware": {
            "ram_gb": round(ram, 2),
            "gpu_vendor": gpu["vendor"],
            "gpu_model": gpu["model"],
            "gpu_vram_gb": round(gpu["vram"], 2) if gpu["vram"] > 0 else 0,
            "status": gpu["status"],
        },
        "recommendations": {
            tier: {"model": model, "description": _MODELS[model]}
            for tier, model in zip(("speed", "general", "deep"), picks, strict=True)
        },
    }


if __name__ == "__main__":
    # install.sh reads this JSON from stdout; logging must never be the only output
    sys.stdout.write(json.dumps(profile_hardware(), indent=2) + "\n")
