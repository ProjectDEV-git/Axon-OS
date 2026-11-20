#!/usr/bin/env bash
# Axon OS NVIDIA edition: prove the driver will load on the kernel the ISO boots.
#
# Usage: verify-nvidia.sh <kernel-version>
#
# Fails (exit 1) unless, for that kernel:
#   - nvidia, nvidia_modeset, nvidia_drm and nvidia_uvm modules exist
#   - they are the open modules (Dual MIT/GPL), which GTX 16 / RTX 20 and newer need,
#     and the only ones RTX 50-series cards support
#   - they are signed, so they load with Secure Boot on
#   - the module version equals the userspace driver version
#   - the 32-bit GL libraries Steam needs are installed
#   - nouveau is blacklisted
# MODINFO and DPKG_QUERY can be overridden for tests.
set -euo pipefail

MODINFO="${MODINFO:-modinfo}"
DPKG_QUERY="${DPKG_QUERY:-dpkg-query}"
MODPROBE_DIRS="${MODPROBE_DIRS:-/lib/modprobe.d /usr/lib/modprobe.d /etc/modprobe.d}"

fail() { echo "[verify-nvidia] ERROR: $*" >&2; exit 1; }
log() { echo "[verify-nvidia] $*"; }

KVER="${1:-}"
[[ -n "${KVER}" ]] || fail "usage: verify-nvidia.sh <kernel-version>"

DEPENDS="$("${DPKG_QUERY}" -W -f '${Depends}' axon-nvidia 2>/dev/null)" \
    || fail "axon-nvidia is not installed"
BRANCH="$(grep -oE 'nvidia-utils-[0-9]+' <<<"${DEPENDS}" | head -n1 | sed 's/nvidia-utils-//')"
[[ -n "${BRANCH}" ]] || fail "cannot tell the driver branch from axon-nvidia's Depends: ${DEPENDS}"
log "Driver branch ${BRANCH}, kernel ${KVER}"

for mod in nvidia nvidia_modeset nvidia_drm nvidia_uvm; do
    "${MODINFO}" -k "${KVER}" "${mod}" >/dev/null 2>&1 \
        || fail "kernel module ${mod} is missing for ${KVER}: linux-modules-nvidia-${BRANCH}-open for this kernel is not installed (kernel newer than the published NVIDIA modules?)"
done

LICENSE="$("${MODINFO}" -k "${KVER}" -F license nvidia)"
[[ "${LICENSE}" == "Dual MIT/GPL" ]] \
    || fail "nvidia module for ${KVER} is not the open driver (license '${LICENSE}')"

SIGNER="$("${MODINFO}" -k "${KVER}" -F signer nvidia)"
[[ -n "${SIGNER}" ]] || fail "nvidia module for ${KVER} is unsigned; it will not load with Secure Boot on"

KMOD_VERSION="$("${MODINFO}" -k "${KVER}" -F version nvidia)"
USER_VERSION="$("${DPKG_QUERY}" -W -f '${Version}' "nvidia-utils-${BRANCH}" 2>/dev/null)" \
    || fail "nvidia-utils-${BRANCH} is not installed"
USER_VERSION="${USER_VERSION%%-*}"
[[ "${KMOD_VERSION}" == "${USER_VERSION}" ]] \
    || fail "nvidia module ${KMOD_VERSION} does not match the userspace driver ${USER_VERSION}"

STATUS="$("${DPKG_QUERY}" -W -f '${db:Status-Status}' "libnvidia-gl-${BRANCH}:i386" 2>/dev/null || true)"
[[ "${STATUS}" == "installed" ]] \
    || fail "libnvidia-gl-${BRANCH}:i386 (32-bit GL for Steam) is not installed"

# shellcheck disable=SC2086  # MODPROBE_DIRS is a list of directories
grep -rqsE '^\s*blacklist\s+nouveau\b' ${MODPROBE_DIRS} \
    || fail "nouveau is not blacklisted in ${MODPROBE_DIRS}"

log "OK: NVIDIA ${KMOD_VERSION} open modules, signed by ${SIGNER}, for ${KVER}"
