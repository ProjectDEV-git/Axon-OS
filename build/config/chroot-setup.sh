#!/usr/bin/env bash
# Axon OS — chroot configuration script.
# Executed by build/build.sh *inside* the debootstrapped root filesystem.
# Expects the repository to be available at /opt/axon-src and the
# AXON_VERSION environment variable to be set.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C
export HOME=/root

SRC="/opt/axon-src"
VERSION="${AXON_VERSION:-0.3.0}"
EDITION="${AXON_EDITION:-standard}"
CODENAME="Pulse"

log() { echo "[chroot-setup] $*"; }

# Version of the kernel the ISO boots: the newest /boot/vmlinuz-*, which is
# the one build.sh copies into casper/. Empty if no kernel is installed.
iso_kernel_version() {
    local k
    k="$(find /boot -maxdepth 1 -name 'vmlinuz-*' -printf '%f\n' | sort -V | tail -1 || true)"
    echo "${k#vmlinuz-}"
}

# QUICK mode: passed from build.sh via env var (build.sh --quick/--fast sets
# AXON_QUICK=true; AXON_QUICK=1 also works). Skips expensive steps whose
# results a reused chroot already has (WhiteSur theme build, unchanged kernel
# module rebuild) and regenerates only the ISO kernel's initramfs, to speed up
# iterative development rebuilds.
case "${AXON_QUICK:-0}" in
    1 | true) QUICK=1 ;;
    *) QUICK=0 ;;
esac
[[ "${QUICK}" == "1" ]] && log "QUICK MODE enabled — skipping expensive non-essential steps"

# ---------------------------------------------------------------------------
# 0. Guards against services starting inside the chroot
# ---------------------------------------------------------------------------
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod +x /usr/sbin/policy-rc.d

# ---------------------------------------------------------------------------
# 1. APT sources (main + universe + multiverse, with updates and security)
# ---------------------------------------------------------------------------
log "Writing APT sources..."
RELEASE="${AXON_RELEASE:-resolute}"
case "${RELEASE}" in
    noble | resolute) ;;
    *) log "ERROR: unsupported Ubuntu release '${RELEASE}' (use resolute or noble)"; exit 1 ;;
esac
cat > /etc/apt/sources.list <<EOF
deb https://us.archive.ubuntu.com/ubuntu/ ${RELEASE} main restricted universe multiverse
deb https://us.archive.ubuntu.com/ubuntu/ ${RELEASE}-updates main restricted universe multiverse
deb https://security.ubuntu.com/ubuntu/ ${RELEASE}-security main restricted universe multiverse
EOF
# debootstrap may have created the new deb822 file; sources.list wins, drop it
rm -f /etc/apt/sources.list.d/ubuntu.sources

# Force IPv4 and retries to avoid CDN hash-mismatch errors
# Parallel downloads for speed (16 concurrent connections)
cat > /etc/apt/apt.conf.d/99force-ipv4 <<'APTEOF'
Acquire::ForceIPv4 "true";
Acquire::Retries "3";
Acquire::http::Pipeline-Depth "0";
Acquire::Parallel::Downloads "16";
APT::Acquire::QueueMode "acquire";
APTEOF

dpkg --add-architecture i386
# A reused chroot already has the axon-os package's apt source; the package
# is built from this checkout, so the build never needs that repo.
rm -f /etc/apt/sources.list.d/axon-os.sources
apt-get update

# ---------------------------------------------------------------------------
# 2. Base system, machine-id, locale
# ---------------------------------------------------------------------------
log "Installing core system..."
apt-get install -y systemd-sysv dbus libnss-systemd

# A machine-id must exist for systemd tooling during the build; it is
# truncated again at cleanup so every installed/live system gets its own.
dbus-uuidgen > /etc/machine-id
ln -fs /etc/machine-id /var/lib/dbus/machine-id

apt-get install -y locales
locale-gen en_US.UTF-8
update-locale LANG=en_US.UTF-8

ln -fs /usr/share/zoneinfo/UTC /etc/localtime

# ---------------------------------------------------------------------------
# 3. Kernel + casper (Ubuntu live-boot infrastructure)
# ---------------------------------------------------------------------------
log "Installing kernel and casper..."
apt-get install -y linux-image-generic initramfs-tools casper
for p in discover laptop-detect os-prober; do
    apt-get install -y "${p}" || log "Optional package ${p} unavailable — skipped"
done

# ---------------------------------------------------------------------------
# 4. Desktop + Axon dependencies from the package manifest
# ---------------------------------------------------------------------------
log "Installing desktop packages from build/package-lists/common.list..."
# common.list is for every release; common.<release>.list holds what differs (renamed or dropped
# packages), see scripts/verify-packages.py
mapfile -t PACKAGES < <(grep -hvE '^\s*(#|$)' "${SRC}/build/package-lists/common.list" \
    "${SRC}/build/package-lists/common.${RELEASE}.list")
# DKMS/WiFi packages often fail on mismatched kernels — install them last
# and tolerate failures so the rest of the build continues.
DKMS_PACKAGES=(bcmwl-kernel-source broadcom-sta-dkms)
NON_DKMS_PACKAGES=()
for p in "${PACKAGES[@]}"; do
    skip=false
    for dk in "${DKMS_PACKAGES[@]}"; do
        [[ "${p}" == "${dk}" ]] && skip=true && break
    done
    ${skip} || NON_DKMS_PACKAGES+=("${p}")
done
if ! apt-get install -y "${NON_DKMS_PACKAGES[@]}"; then
    log "Bulk install failed — retrying packages one at a time..."
    for p in "${NON_DKMS_PACKAGES[@]}"; do
        apt-get install -y "${p}" || log "WARNING: package ${p} failed to install"
    done
fi
# Install DKMS packages separately, tolerate failure (host kernel may differ)
for p in "${DKMS_PACKAGES[@]}"; do
    apt-get install -y "${p}" 2>/dev/null || log "WARNING: DKMS package ${p} failed (expected if host kernel differs)"
done

# Edition packages (standard.list / nvidia.list): no tolerance for failure. An edition
# without its graphics stack is not the edition it claims to be.
if [[ ! -f "${SRC}/build/package-lists/${EDITION}.list" ]]; then
    log "ERROR: no package list for edition '${EDITION}'"
    exit 1
fi
log "Installing ${EDITION} edition packages..."
mapfile -t EDITION_PACKAGES < <(grep -vE '^\s*(#|$)' "${SRC}/build/package-lists/${EDITION}.list")
EDITION_DEBS=0
for p in "${EDITION_PACKAGES[@]}"; do
    # Packages that come from this repository are built below, after the axon-os package
    [[ -d "${SRC}/packaging/${p}" ]] && EDITION_DEBS=1
done
if [[ "${EDITION_DEBS}" == "0" && ${#EDITION_PACKAGES[@]} -gt 0 ]]; then
    apt-get install -y "${EDITION_PACKAGES[@]}"
fi

log "Adding flathub remote..."
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo || true

# ── Web browser: Brave (official apt repo, signing key pinned) ───────────────
# Falls back to GNOME Web (Epiphany) so the image always has a browser.
# Brave's release keyring holds several keys and Brave signs with one of them
# (DBF1A116... as of 2026-10). All three are listed on https://brave.com/signing-keys/.
# Every primary key in the downloaded keyring must be one of these.
BRAVE_KEY_FPRS=(
    "DBF1A116C220B8C7164F98230686B78420038257"
    "47D32A74E9A9E013A4B4926C68D513D36A73CD96"
    "B2A3DCA350E67256740DF904DE4EC67BE4B0DCA0"
)
BRAVE_KEYRING="/usr/share/keyrings/brave-browser-archive-keyring.gpg"
BROWSER_DESKTOP="brave-browser.desktop"
log "Installing Brave browser..."
install_brave() {
    apt-get install -y gnupg || return 1
    curl -fsSL --retry 3 -o "${BRAVE_KEYRING}.new" \
        https://brave-browser-apt-release.s3.brave.com/brave-browser-archive-keyring.gpg || return 1
    local gnupghome fprs
    gnupghome="$(mktemp -d)"
    fprs="$(GNUPGHOME="${gnupghome}" gpg --show-keys --with-colons "${BRAVE_KEYRING}.new" 2>/dev/null || true)"
    rm -rf "${gnupghome}"
    local pub_fprs fpr
    pub_fprs="$(awk -F: '/^pub:/{p=1;next} /^fpr:/&&p{print $10;p=0}' <<<"${fprs}")"
    if [ -z "${pub_fprs}" ]; then
        log "WARNING: Brave keyring has no keys; not adding its repository"
        rm -f "${BRAVE_KEYRING}.new"
        return 1
    fi
    for fpr in ${pub_fprs}; do
        if ! printf '%s\n' "${BRAVE_KEY_FPRS[@]}" | grep -qx "${fpr}"; then
            log "WARNING: Brave signing key fingerprint mismatch (${fpr}); not adding its repository"
            rm -f "${BRAVE_KEYRING}.new"
            return 1
        fi
    done
    mv "${BRAVE_KEYRING}.new" "${BRAVE_KEYRING}"
    cat > /etc/apt/sources.list.d/brave-browser-release.sources <<BRAVEEOF
Types: deb
URIs: https://brave-browser-apt-release.s3.brave.com/
Suites: stable
Components: main
Architectures: amd64
Signed-By: ${BRAVE_KEYRING}
BRAVEEOF
    apt-get update && apt-get install -y brave-browser
}
if install_brave; then
    apt-get purge -y epiphany-browser 2>/dev/null || true
else
    log "WARNING: Brave install failed — falling back to GNOME Web"
    rm -f /etc/apt/sources.list.d/brave-browser-release.sources
    apt-get install -y epiphany-browser || log "WARNING: epiphany-browser failed to install"
    BROWSER_DESKTOP="org.gnome.Epiphany.desktop"
fi
# Default browser for every user (GNOME reads /etc/xdg/mimeapps.list)
cat > /etc/xdg/mimeapps.list <<MIMEEOF
[Default Applications]
text/html=${BROWSER_DESKTOP}
x-scheme-handler/http=${BROWSER_DESKTOP}
x-scheme-handler/https=${BROWSER_DESKTOP}
x-scheme-handler/about=${BROWSER_DESKTOP}
x-scheme-handler/unknown=${BROWSER_DESKTOP}
MIMEEOF

log "Installing Python AI libraries inside chroot..."
# Pinned versions: unpinned installs pulled whatever PyPI served at build time
# pip can't upgrade Debian's typing_extensions in place (no RECORD file), so put a
# newer copy in /usr/local first; it shadows the Debian one on sys.path.
pip3 install --no-cache-dir --ignore-installed typing_extensions --break-system-packages \
    || log "WARNING: typing_extensions upgrade failed"
pip3 install --no-cache-dir "faster-whisper==1.2.1" "sqlite-vec==0.1.9" --break-system-packages || log "WARNING: Python AI libraries failed to install"


# ---------------------------------------------------------------------------
# 5. Axon OS components (system-wide)
# ---------------------------------------------------------------------------
log "Installing Axon OS components (axon-os package)..."

AXON_LIB="/usr/lib/axon"
APPS_DIR="${AXON_LIB}/apps"
SERVICES_DIR="${AXON_LIB}/services"

# Everything Axon ships that changes between releases is one package, so
# installed systems update it from the Axon apt repo via axon-update.
# packaging/build-deb.sh lists what goes in it.
rm -rf /tmp/axon-deb
bash "${SRC}/packaging/build-deb.sh" /tmp/axon-deb
# force-confmiss: restores the apt source removed above on reused chroots
apt-get install -y --reinstall -o Dpkg::Options::=--force-confmiss /tmp/axon-deb/axon-os_*_all.deb
rm -rf /tmp/axon-deb

# Local AI: the Ollama program and its CPU libraries (about 50 MB), hash-pinned. The service
# stays disabled until the user opts into local AI; the CUDA/ROCm libraries (over 2 GB) are
# never in the image and are added by install-ollama-gpu.sh when a graphics card is found.
log "Installing Ollama (CPU only)..."
bash /usr/lib/axon/ollama/install-ollama.sh --cpu-only

# The axon-os package added the Axon apt repository (and the pin that keeps its rebuilt Ubuntu
# libraries from replacing Ubuntu's own). Read it so Gamescope can be found there.
apt-get update || log "WARNING: could not read the Axon repository; Gamescope will be left out"

# Gaming: small packages built by packaging/build-pkg.sh (see docs/gaming.md).
# steam-installer asks for the Steam Subscriber Agreement through debconf; an
# unattended image build needs the answer preseeded. Steam itself shows the
# agreement again on its first start, before anyone can log in or play.
log "Installing gaming packages (packaging/*/)..."
echo "steam steam/question select I AGREE" | debconf-set-selections
echo "steam steam/license note" | debconf-set-selections
rm -rf /tmp/axon-gaming-debs
bash "${SRC}/packaging/build-pkg.sh" --all /tmp/axon-gaming-debs
# axon-nvidia belongs to the NVIDIA edition only; the rest are in every edition.
if [[ "${EDITION}" != "nvidia" ]]; then
    rm -f /tmp/axon-gaming-debs/axon-nvidia_*.deb
fi
# axon-console needs Gamescope: Ubuntu 26.04 has it, on 24.04 it comes from the Axon repository
# (packaging/backports); without a candidate the package is left out.
if ! apt-cache policy gamescope | grep -q 'Candidate: [^(]'; then
    log "gamescope is not available; leaving out axon-console"
    rm -f /tmp/axon-gaming-debs/axon-console_*.deb
fi
apt-get install -y --reinstall /tmp/axon-gaming-debs/*_all.deb
rm -rf /tmp/axon-gaming-debs

if [[ "${EDITION}" == "nvidia" ]]; then
    # The driver is the whole point of this edition: fail the build if it is not there
    # and loads on the kernel the ISO boots (a lagging NVIDIA module build means a desktop
    # with no driver, so this stops the build instead).
    bash "${SRC}/build/config/verify-nvidia.sh" "$(iso_kernel_version)" \
        || { log "ERROR: the NVIDIA driver will not load on the ISO kernel"; exit 1; }
fi

# The live-session installer stays out of the package: the install engine
# deletes it from installed systems and an upgrade must not bring it back.
mkdir -p "${APPS_DIR}"
rm -rf "${APPS_DIR}/axon-installer"
cp -r "${SRC}/apps/axon-installer" "${APPS_DIR}/"
find "${APPS_DIR}/axon-installer" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
sed "s|AXON_APPS_DIR|${APPS_DIR}|g" "${SRC}/data/applications/install-axon-os.desktop" \
    > /usr/share/applications/install-axon-os.desktop

# NOTE: the boot-attempts watchdog lives in /etc/grub.d/06_axon_watchdog
# (shipped by the package) and counts in a grubenv file on the ESP, which
# GRUB can actually write. Do NOT append watchdog logic to 00_header:
# appended lines execute as *bash* while update-grub runs (they are not
# emitted into grub.cfg), where save_env does not exist — under 00_header's
# `set -e` that aborts grub-mkconfig and leaves the system with a stale or
# missing grub.cfg (boot error / blank screen).

# Copy and configure polished GRUB theme for installed system
log "Installing polished GRUB theme..."
mkdir -p /boot/grub/themes
cp -r "${SRC}/theme/grub/axon" /boot/grub/themes/
cp /usr/share/grub/unicode.pf2 /boot/grub/themes/axon/unicode.pf2 || true

if [[ -f /etc/default/grub ]]; then
    log "Configuring system GRUB default settings..."
    # Boot straight through: the menu stays hidden for 1 second (hold Shift or
    # press Esc to show it). The installer switches back to a visible menu
    # when installing alongside another OS, and the boot watchdog shows it
    # itself when it picks the rollback entry. GRUB cannot write its env on
    # btrfs, so cap the recordfail timeout too (Ubuntu's default is 30 s).
    sed -i '/^GRUB_TIMEOUT_STYLE=/d; /^GRUB_TIMEOUT=/d; /^GRUB_RECORDFAIL_TIMEOUT=/d' /etc/default/grub
    {
        echo 'GRUB_TIMEOUT_STYLE=hidden'
        echo 'GRUB_TIMEOUT=1'
        echo 'GRUB_RECORDFAIL_TIMEOUT=5'
    } >> /etc/default/grub
    
    # Remove existing GRUB_THEME setting if any and append the custom one
    sed -i '/^GRUB_THEME=/d' /etc/default/grub
    echo 'GRUB_THEME="/boot/grub/themes/axon/theme.txt"' >> /etc/default/grub
fi

mkdir -p /etc/skel/.config/autostart
cat > /etc/skel/.config/autostart/axon-firstboot.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=Axon OS First Boot Setup
Comment=Runs once on first login to complete Axon OS setup
Exec=/usr/local/bin/axon-firstboot
Terminal=false
StartupNotify=false
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Phase=Applications
EOF

# ── 5a. Axon Windows ABI kernel module ──────────────────────────────────────
# Built against the kernel the ISO boots: the newest /boot/vmlinuz-* in the
# chroot, which is the one build.sh copies into casper/. `uname -r` would give
# the build host's kernel, and /lib/modules may still hold host-kernel dirs
# left by older builds in a reused chroot.
#
# The module is an untested prototype that parses untrusted PE files in the
# kernel, so release images do not ship it. It is only built for development
# images that opt in with AXON_WINABI_BUILD=1, and only auto-loaded at boot
# when AXON_WINABI_AUTOLOAD=1 is also set. Failing to build it never fails the
# ISO build.
MODULE_BUILT=false
# Drop the auto-load entry and module that older builds left in reused chroots
rm -f /etc/modules-load.d/axon-winabi.conf
if [[ "${AXON_WINABI_BUILD:-0}" != "1" ]]; then
    log "Skipping Axon Windows ABI kernel module (set AXON_WINABI_BUILD=1 to build it)"
    find /lib/modules -path '*/extra/axon-winabi.ko*' -delete 2>/dev/null || true
elif [[ -d "${SRC}/kernel/axon-winabi" ]]; then
    log "Building Axon Windows ABI kernel module (AXON_WINABI_BUILD=1)..."
    KSRC="${SRC}/kernel/axon-winabi"
    KVER="$(iso_kernel_version)"
    KDIR="/usr/src/linux-headers-${KVER}"
    KMOD_DIR="/lib/modules/${KVER}/extra"
    # .ko or .ko.zst (noble kernels compress modules on modules_install)
    KMOD_FILE="$(compgen -G "${KMOD_DIR}/axon-winabi.ko*" | head -1 || true)"

    if [[ -z "${KVER}" ]]; then
        log "WARNING: no kernel found in /boot — Windows ABI module skipped"
    elif [[ "${QUICK}" == "1" ]] && [[ -n "${KMOD_FILE}" ]] && \
         [[ -z "$(find "${KSRC}" -type f -newer "${KMOD_FILE}" -print -quit)" ]]; then
        # Like make: rebuild only when a source file is newer than the module
        log "Quick mode: Windows ABI module up to date for ${KVER} — skipping rebuild"
        MODULE_BUILT=true
    else
        apt-get install -y "linux-headers-${KVER}" || \
            log "WARNING: could not install linux-headers-${KVER} — Windows ABI module skipped"

        if [[ -d "${KDIR}" ]]; then
            # Not `make install`: its bare `depmod -a` targets `uname -r`
            if (cd "${KSRC}" && \
                make KDIR="${KDIR}" && \
                make -C "${KDIR}" M="${KSRC}" modules_install && \
                depmod -a "${KVER}"); then
                MODULE_BUILT=true
                log "Windows ABI module installed to ${KMOD_DIR}"
            else
                log "WARNING: Windows ABI kernel module build failed for ${KVER}"
            fi

            # Configure binfmt_misc support
            echo "binfmt_misc" > /etc/modules-load.d/binfmt.conf
        fi
    fi

    if [[ "${MODULE_BUILT}" == "true" ]] && [[ "${AXON_WINABI_AUTOLOAD:-0}" == "1" ]]; then
        log "AXON_WINABI_AUTOLOAD=1 — auto-loading untested axon-winabi module at boot"
        echo "axon-winabi" > /etc/modules-load.d/axon-winabi.conf
    fi
else
    log "Windows ABI module source not found — skipping"
fi

# ── 5a2. DirectX / Gaming integration ──────────────────────────────────────
log "Configuring DirectX translation layers..."
# Register DXVK and vk3d-proton DLL overrides
mkdir -p /usr/lib/axon-winabi/dlls
# Symlink DXVK native libraries
for dll in d3d9 d3d10 d3d10_1 d3d10core d3d11 dxgi; do
    if [ -f "/usr/lib/dxvk/${dll}.dll.so" ]; then
        ln -sf "/usr/lib/dxvk/${dll}.dll.so" "/usr/lib/axon-winabi/dlls/${dll}.dll.so"
        log "Linked DXVK ${dll}"
    fi
done
# Symlink vkd3d-proton
for dll in d3d12; do
    if [ -f "/usr/lib/vkd3d-proton/${dll}.dll.so" ]; then
        ln -sf "/usr/lib/vkd3d-proton/${dll}.dll.so" "/usr/lib/axon-winabi/dlls/${dll}.dll.so"
        log "Linked vkd3d-proton ${dll}"
    fi
done

# ── 5a3. Windows ABI desktop integration ─────────────────────────────────────
log "Configuring Windows ABI desktop integration..."

# Install launcher script
install -Dm755 "${SRC}/scripts/axon-winabi-run" /usr/local/bin/axon-winabi-run
install -Dm755 "${SRC}/scripts/axon-winabi-sandbox" /usr/local/bin/axon-winabi-sandbox

# MIME type for .exe files
cp "${SRC}/data/mime/axon-winabi-exe.xml" /usr/share/mime/packages/
update-mime-database /usr/share/mime || true

# Desktop entries for file associations
cp "${SRC}/data/applications/axon-winabi-run-exe.desktop" /usr/share/applications/
cp "${SRC}/data/applications/axon-winabi-exe-handler.desktop" /usr/share/applications/
update-desktop-database /usr/share/applications || true

# No polkit policy: Windows apps run as the invoking user, never as root.
# Remove the one older builds installed (it let any user run files as root).
rm -f /usr/share/polkit-1/actions/org.axonos.winabi.policy

# Create registry directory
mkdir -p /var/lib/axon-winabi/registry

# Create default Windows C: drive structure
mkdir -p /usr/lib/axon-winabi/drive_c/windows/system32
mkdir -p /usr/lib/axon-winabi/drive_c/windows/temp
mkdir -p /usr/lib/axon-winabi/drive_c/Program\ Files
mkdir -p /usr/lib/axon-winabi/drive_c/users

# Set up default environment
cat > /etc/profile.d/axon-winabi.sh <<'EOF'
# Axon Windows ABI environment
export WINEDLLPATH=/usr/lib/axon-winabi/dlls
export WINEPREFIX=${HOME}/.axon-winabi/prefix
export AXON_WINABI=1
EOF

# ── 5a4. APEX-WIN: run any Windows program with a double-click ──────────────
# apex-win/ is vendored from https://github.com/Gaming-RF/APEX-WIN. build.sh
# builds the runner on the host (scripts/build-apex-win.sh); install it here.
# Every .exe opens through axon-apex-run, which runs APEX-WIN Tier 0: Wine
# directly, no sandbox, as the logged-in user. Two entry points:
#   * double-click in Files  -> axon-apex-win.desktop (default MIME handler)
#   * ./program.exe          -> kernel binfmt_misc rule (MZ header)
# The root win-sandbox-runner daemon is not installed: nothing needs it.
log "Installing APEX-WIN (Windows programs via Wine)..."
APEX_SRC="${SRC}/apex-win"
if [[ -x "${APEX_SRC}/dist/win-sandbox-runner" ]]; then
    install -Dm755 "${APEX_SRC}/dist/win-sandbox-runner" /usr/bin/win-sandbox-runner
    install -Dm644 "${APEX_SRC}/config/rules.json" /etc/win-sandbox-runner/rules.json
    install -Dm644 "${APEX_SRC}/config/rules.schema.json" /etc/win-sandbox-runner/rules.schema.json
    install -Dm644 "${APEX_SRC}/config/appdb.json" /etc/win-sandbox-runner/appdb.json
    install -Dm644 "${APEX_SRC}/config/net-optimizer.json" /etc/win-sandbox-runner/net-optimizer.json
    install -Dm644 "${APEX_SRC}/config/win-sandbox-runner.conf" /etc/win-sandbox-runner.conf
    log "APEX-WIN runner installed"
else
    log "WARNING: APEX-WIN runner was not built — .exe files will open with plain Wine"
fi
install -Dm755 "${SRC}/scripts/axon-apex-run" /usr/bin/axon-apex-run
install -Dm755 "${SRC}/scripts/axon-proton-runners" /usr/bin/axon-proton-runners
install -Dm644 "${SRC}/data/applications/axon-apex-win.desktop" \
    /usr/share/applications/axon-apex-win.desktop
update-desktop-database /usr/share/applications || true

# Kernel-level hand-off: systemd-binfmt.service registers this at boot.
install -Dm644 "${SRC}/data/binfmt/axon-apex-win.conf" /usr/lib/binfmt.d/axon-apex-win.conf
echo "binfmt_misc" > /etc/modules-load.d/binfmt.conf
# Wine's own MZ handler (wine-binfmt) would race ours for the same files.
if command -v update-binfmts >/dev/null 2>&1; then
    update-binfmts --disable wine 2>/dev/null || true
fi

# Default handler for Windows programs, for every user. xdg-mime here would
# only change root's own preferences, so add to the system-wide list instead.
cat >> /etc/xdg/mimeapps.list <<'MIMEEOF'
application/vnd.microsoft.portable-executable=axon-apex-win.desktop
application/x-ms-dos-executable=axon-apex-win.desktop
application/x-msdownload=axon-apex-win.desktop
application/x-msi=axon-apex-win.desktop
application/x-ms-installer=axon-apex-win.desktop
MIMEEOF

# ---------------------------------------------------------------------------
# 5b. Networking — hand every interface to NetworkManager
# ---------------------------------------------------------------------------
# Ubuntu's network-manager package marks all non-wifi devices "unmanaged"
# unless a desktop netplan config exists. debootstrap provides neither, so
# without these two files the live system boots with no working ethernet.
log "Configuring networking (NetworkManager manages everything)..."
mkdir -p /etc/netplan
cat > /etc/netplan/01-network-manager-all.yaml <<'EOF'
# Axon OS: let NetworkManager manage all devices
network:
  version: 2
  renderer: NetworkManager
EOF
chmod 600 /etc/netplan/01-network-manager-all.yaml

# Override the package default that excludes ethernet from NM management
mkdir -p /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/10-globally-managed-devices.conf <<'EOF'
[keyfile]
unmanaged-devices=none
EOF

systemctl enable NetworkManager.service || log "WARNING: could not enable NetworkManager"

# Boot time: nothing on a desktop should hold boot until the network is up.
# docker.service Wants=network-online.target, which pulls in
# NetworkManager-wait-online (up to 30 s with no cable/Wi-Fi). Docker starts
# on first use through its socket instead, and the wait-online units are
# disabled; services that need the network (axon-ai-firstboot, Ollama) wait
# for it themselves.
systemctl disable NetworkManager-wait-online.service \
    systemd-networkd-wait-online.service 2>/dev/null || true
systemctl disable docker.service containerd.service 2>/dev/null || true
systemctl enable docker.socket 2>/dev/null || log "WARNING: could not enable docker.socket"

# ---------------------------------------------------------------------------
# 6a. VM guest display integration (VirtualBox / VMware / QEMU)
# ---------------------------------------------------------------------------
# Display auto-resize, clipboard and drag-and-drop come from the guest
# packages in common.list — they start themselves in every X11 session:
#   * VirtualBox: virtualbox-guest-x11 runs VBoxClient from
#     /etc/X11/Xsession.d/98vboxadd-xclient. Its --vmsvga-session helper
#     falls back to the X11 RandR resize agent (Ubuntu does not ship
#     VBoxDRMClient). The service side is virtualbox-guest-utils.service.
#   * VMware: open-vm-tools-desktop's /etc/xdg/autostart/vmware-user.desktop
#   * QEMU/KVM: spice-vdagent's own autostart entry and system unit
#
# Do NOT pin an Xorg driver for VMs. Ubuntu 24.04 has no vboxvideo_drv.so,
# and Xorg's autodetection already picks the right one: `vmware` for
# VirtualBox's default VMSVGA adapter (VBoxClient needs its VMWARE_CTRL
# extension for multi-monitor resize) and `modesetting` for VBoxVGA.
log "Configuring VM guest display integration..."

# Axon OS 1.0.7 shipped hand-rolled replacements for the above: a
# 10-vboxvideo.conf that forced a non-existent X driver (pushing VMSVGA onto
# modesetting) and a root system unit running VBoxClient without an X
# display. build.sh reuses the chroot between builds, so remove them
# explicitly rather than just no longer creating them.
systemctl disable axon-vbox-xorg-setup.service axon-vm-guest.service 2>/dev/null || true
rm -f /etc/systemd/system/axon-vbox-xorg-setup.service \
      /etc/systemd/system/sysinit.target.wants/axon-vbox-xorg-setup.service \
      /etc/systemd/system/axon-vm-guest.service \
      /etc/systemd/system/graphical.target.wants/axon-vm-guest.service \
      /usr/local/bin/axon-vbox-xorg-setup \
      /usr/local/bin/axon-vm-guest-init \
      /etc/xdg/autostart/axon-vm-guest.desktop \
      /etc/X11/xorg.conf.d/10-vboxvideo.conf

# VirtualBox's service unit on Ubuntu (there is no "vboxservice" unit). The
# package already enables it; ConditionVirtualization=oracle keeps it inert
# outside VirtualBox.
systemctl enable virtualbox-guest-utils.service 2>/dev/null || \
    log "WARNING: could not enable virtualbox-guest-utils.service"

# VirtualBox's VMSVGA "3D acceleration" path (Mesa's svga driver) is a common
# cause of black screens and frozen GNOME Shell sessions on 24.04 guests,
# while booting with nomodeset (safe graphics) avoids it. Render with
# llvmpipe inside VirtualBox instead. With 3D acceleration off (the
# VirtualBox default) Mesa already uses llvmpipe, so this changes nothing.
# A systemd user environment generator is evaluated at login, so it also
# covers the GDM greeter, and does nothing on other hypervisors or hardware.
install -Dm755 "${SRC}/build/config/axon-vm-graphics-env" \
    /usr/lib/systemd/user-environment-generators/60-axon-vm-graphics

# One-shot log collector for black-screen / resolution bug reports.
install -Dm755 "${SRC}/build/config/axon-display-diag" /usr/local/bin/axon-display-diag

# ---------------------------------------------------------------------------
# 6b. GNOME defaults (gschema overrides apply to every user, incl. live)
# ---------------------------------------------------------------------------
# Window look: the Axon GTK theme (GTK's own default theme plus the Axon
# accent, from scripts/gen_tokens.py). The WhiteSur GTK + Shell theme (MIT,
# a macOS look) is opt-in with AXON_WHITESUR=1; Axon's look is its own.
# Icons: Papirus (GPL-3.0, from the Ubuntu archive). The WhiteSur icon theme
# redraws Apple's app icons, so it is no longer shipped. See
# docs/THIRD-PARTY.md for every bundled theme and app and its license.
log "Applying the GTK theme (WhiteSur only with AXON_WHITESUR=1)..."
GTK_THEME_NAME='axon-gtk'
ICON_THEME_NAME='Papirus-Dark'
SHELL_THEME_NAME=''
# Drop the WhiteSur icon theme that older builds left in reused chroots
rm -rf /usr/share/icons/WhiteSur /usr/share/icons/WhiteSur-dark /usr/share/icons/WhiteSur-light

# In quick mode, skip theme rebuild if themes are already installed
WHITESUR_SKIP=false
if [[ "${AXON_WHITESUR:-0}" != "1" ]]; then
    WHITESUR_SKIP=true
elif [[ "${QUICK}" == "1" ]] && [[ -d /usr/share/themes/WhiteSur-Dark ]]; then
    log "Quick mode: WhiteSur theme already installed — skipping rebuild"
    GTK_THEME_NAME='WhiteSur-Dark'
    SHELL_THEME_NAME='WhiteSur-Dark'
    WHITESUR_SKIP=true
fi

if [[ "${WHITESUR_SKIP}" == "false" ]]; then
    apt-get install -y sassc libglib2.0-dev-bin || log "WARNING: theme build deps failed"
    # Pinned commit hashes for reproducible builds — update these when bumping themes.
    # Their install.sh runs as root in the image, so never track a branch.
    WHITESUR_GTK_COMMIT="${WHITESUR_GTK_COMMIT:-d5782652d412137e26fb8ff55b55a5572e4c6995}"
    if git clone https://github.com/vinceliuice/WhiteSur-gtk-theme.git /tmp/wsg \
       && git -C /tmp/wsg checkout "${WHITESUR_GTK_COMMIT}" \
       && /tmp/wsg/install.sh -d /usr/share/themes -c Dark -N glassy; then
        GTK_THEME_NAME='WhiteSur-Dark'
        SHELL_THEME_NAME='WhiteSur-Dark'
    else
        log "WARNING: WhiteSur GTK theme install failed — keeping axon-gtk"
    fi
    rm -rf /tmp/wsg
fi

# The user-theme extension schema lives outside the default schema dir; copy
# it in so the gschema override below can reference it.
USER_THEME_EXT="user-theme@gnome-shell-extensions.gcampax.github.com"
USER_THEME_SCHEMA="/usr/share/gnome-shell/extensions/${USER_THEME_EXT}/schemas/org.gnome.shell.extensions.user-theme.gschema.xml"
if [[ -f "${USER_THEME_SCHEMA}" ]]; then
    cp "${USER_THEME_SCHEMA}" /usr/share/glib-2.0/schemas/
fi

log "Applying GNOME defaults..."
# GLib uses a desktop-specific group ([schema:GNOME]) over a plain one whenever that name is in
# XDG_CURRENT_DESKTOP, whatever the file number. gnome-shell-common sets
# [org.gnome.mutter:GNOME] dynamic-workspaces=true, which beat Axon's fixed 9 workspaces in the
# GNOME session; Ubuntu's ubuntu-settings sets Yaru themes and fonts for the "ubuntu" session
# (XDG_CURRENT_DESKTOP=ubuntu:GNOME) should a later build pull it in. So the Axon defaults are
# written once as plain groups and again for each of those desktop names.
AXON_GSCHEMA_OVERRIDE=/usr/share/glib-2.0/schemas/90_axon-os.gschema.override
AXON_DESKTOP_NAMES=(GNOME ubuntu)

# $1: group suffix, '' for the plain groups or ':<desktop>'
axon_gnome_defaults() {
    local d="$1"
    cat <<EOF
[org.gnome.desktop.interface${d}]
color-scheme='prefer-dark'
gtk-theme='${GTK_THEME_NAME}'
icon-theme='${ICON_THEME_NAME}'
font-name='Inter 11'
enable-animations=true
cursor-theme='Adwaita'
cursor-size=24
text-scaling-factor=1.0

[org.gnome.desktop.background${d}]
picture-uri='file:///usr/share/backgrounds/axon/axon-keycaps-classic-light.png'
picture-uri-dark='file:///usr/share/backgrounds/axon/axon-keycaps-classic-dark.png'
picture-options='zoom'

[org.gnome.desktop.screensaver${d}]
picture-uri='file:///usr/share/backgrounds/axon/axon-keycaps-classic-dark.png' 

[org.gnome.desktop.wm.preferences${d}]
num-workspaces=9
workspace-names=['Code', 'Web', 'Chat', 'Files', 'Media', 'Work', 'Personal', 'Terminal', 'Notes']
button-layout='close,minimize,maximize:'

[org.gnome.mutter${d}]
dynamic-workspaces=false
edge-tiling=true
experimental-features=['scale-monitor-framebuffer', 'xwayland-native-scaling']

[org.gnome.desktop.peripherals.touchpad${d}]
tap-to-click=true

[org.gnome.shell${d}]
enabled-extensions=['axon-shell@axon-os', '${USER_THEME_EXT}']
favorite-apps=['axon-welcome.desktop', 'install-axon-os.desktop', 'org.gnome.Nautilus.desktop', '${BROWSER_DESKTOP}', 'org.axonos.Today.desktop', 'axon-terminal.desktop', 'axon-ai-panel.desktop', 'axon-settings.desktop']
EOF
}

{
    axon_gnome_defaults ''
    cat <<'EOF'

[org.gnome.settings-daemon.plugins.media-keys]
custom-keybindings=['/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/axon-voice/']

[org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/axon-voice/]
name='Axon Voice (push-to-talk)'
command='/usr/local/bin/axon-voice-toggle'
binding='<Super>v'

# ubuntu-settings sets the Yaru cursor on the login screen, but the Yaru icons are not installed;
# a missing cursor theme leaves the pointer invisible on Wayland.
[org.gnome.desktop.interface:GNOME-Greeter]
cursor-theme='Adwaita'

EOF
    for desktop in "${AXON_DESKTOP_NAMES[@]}"; do
        echo
        axon_gnome_defaults ":${desktop}"
    done
} > "${AXON_GSCHEMA_OVERRIDE}"

if [[ -n "${SHELL_THEME_NAME}" && -f /usr/share/glib-2.0/schemas/org.gnome.shell.extensions.user-theme.gschema.xml ]]; then
    cat >> "${AXON_GSCHEMA_OVERRIDE}" <<EOF

[org.gnome.shell.extensions.user-theme]
name='${SHELL_THEME_NAME}'
EOF
fi
glib-compile-schemas /usr/share/glib-2.0/schemas/

# ---------------------------------------------------------------------------
# 7. Plymouth boot splash
# ---------------------------------------------------------------------------
log "Installing Plymouth theme..."
mkdir -p /usr/share/plymouth/themes/axon
cp "${SRC}/plymouth/axon-splash/axon.plymouth" \
   "${SRC}/plymouth/axon-splash/axon.script" \
   "${SRC}/plymouth/axon-splash/axon.png" \
   "${SRC}/plymouth/axon-splash/progress-track.png" \
   "${SRC}/plymouth/axon-splash/progress-fill.png" \
   /usr/share/plymouth/themes/axon/
update-alternatives --install /usr/share/plymouth/themes/default.plymouth \
    default.plymouth /usr/share/plymouth/themes/axon/axon.plymouth 200
update-alternatives --set default.plymouth \
    /usr/share/plymouth/themes/axon/axon.plymouth

# ---------------------------------------------------------------------------
# 8. Axon Installer (native welcome + install wizard)
# ---------------------------------------------------------------------------
log "Configuring the Axon Installer..."

# Root-engine wrapper, referenced by the polkit policy so pkexec can grant it
# Refuses to run outside the live session: the polkit policy grants it root
# without a password, and the install engine strips both from the target.
cat > /usr/local/bin/axon-install-engine <<EOF
#!/bin/sh
grep -qw boot=casper /proc/cmdline || { echo "axon-install-engine: live session only" >&2; exit 1; }
exec /usr/bin/python3 ${APPS_DIR}/axon-installer/install_engine.py "\$@"
EOF
chmod 755 /usr/local/bin/axon-install-engine

mkdir -p /usr/share/polkit-1/actions
cp "${SRC}/data/polkit/org.axonos.install-engine.policy" /usr/share/polkit-1/actions/

# The AI first-boot provisioner (axon-ai-firstboot + its unit) comes from the
# axon-os package; its unit stays disabled until the install engine enables it.

# Auto-launch the installer wizard in the live session only (boot=casper)
mkdir -p /etc/xdg/autostart
cat > /etc/xdg/autostart/axon-installer-live.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Welcome to Axon OS
Comment=Welcome and installation wizard for the live session
Exec=sh -c "grep -q boot=casper /proc/cmdline && exec /usr/bin/python3 ${APPS_DIR}/axon-installer/main.py"
Terminal=false
StartupNotify=false
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Phase=Applications
EOF

# ---------------------------------------------------------------------------
# 9. Identity: hostname, casper live user, os-release
# ---------------------------------------------------------------------------
log "Setting system identity..."
echo "axon-os" > /etc/hostname
cat > /etc/hosts <<'EOF'
127.0.0.1   localhost
127.0.1.1   axon-os

::1         ip6-localhost ip6-loopback
fe00::0     ip6-localnet
ff00::0     ip6-mcastprefix
ff02::1     ip6-allnodes
ff02::2     ip6-allrouters
EOF

cat > /etc/casper.conf <<'EOF'
export USERNAME="axon"
export USERFULLNAME="Axon Live"
export HOST="axon-os"
export BUILD_SYSTEM="Ubuntu"
export FLAVOUR="Axon"
EOF

# GDM autologin for the live session — casper's built-in autologin can fail on
# Ubuntu 24.04, leaving the user on a black screen after Plymouth quits.
log "Configuring GDM autologin for live session..."
mkdir -p /etc/gdm3
# GNOME 50 (Ubuntu 26.04) has no X11 session, so only 24.04 images may force X11 (VM guests).
cat > /etc/gdm3/custom.conf <<'EOF'
[daemon]
AutomaticLoginEnable=true
AutomaticLogin=axon
EOF
if [[ "${RELEASE}" == "noble" ]]; then
    echo "WaylandEnable=false" >> /etc/gdm3/custom.conf
fi

# /etc/os-release is a symlink to /usr/lib/os-release on Ubuntu; replace the
# link with Axon identity while keeping ID_LIKE for tooling compatibility.
rm -f /etc/os-release
cat > /etc/os-release <<EOF
PRETTY_NAME="Axon OS ${VERSION} (${CODENAME})"
NAME="Axon OS"
VERSION_ID="${VERSION}"
VERSION="${VERSION} (${CODENAME})"
VERSION_CODENAME=${CODENAME,,}
ID=axonos
ID_LIKE="ubuntu debian"
UBUNTU_CODENAME=${RELEASE}
HOME_URL="https://github.com/ProjectDEV-git/Axon-OS"
SUPPORT_URL="https://github.com/ProjectDEV-git/Axon-OS/issues"
BUG_REPORT_URL="https://github.com/ProjectDEV-git/Axon-OS/issues"
LOGO=axon-os
EOF

cat > /etc/axon-release <<EOF
AXON_VERSION=${VERSION}
AXON_CODENAME=${CODENAME}
EOF

# ---------------------------------------------------------------------------
# 10. Regenerate initramfs (casper + plymouth hooks) and clean up
# ---------------------------------------------------------------------------
if [[ "${QUICK}" == "1" ]]; then
    # Not skippable: the casper and plymouth hooks copy /etc/casper.conf and
    # the Plymouth theme written above into the initrd. Only the ISO kernel's
    # initrd is shipped, so regenerate just that one.
    ISO_KVER="$(iso_kernel_version)"
    log "Quick mode: regenerating initramfs only for the ISO kernel ${ISO_KVER}"
    update-initramfs -u -k "${ISO_KVER:-all}"
else
    log "Regenerating initramfs..."
    update-initramfs -u -k all
fi

# ---------------------------------------------------------------------------
# Slim the image (ISO size budget, see build/size-budget.conf): nothing here is needed to
# boot, install or use Axon OS, and each can be installed later. linux-firmware stays whole.
# ---------------------------------------------------------------------------
if [[ "${AXON_SLIM:-1}" == "1" ]]; then
    log "Removing Snap, extra language packs and documentation packages..."
    SLIM=()
    # Snap: Axon uses apt and Flatpak only
    if dpkg -s snapd >/dev/null 2>&1; then SLIM+=(snapd); fi
    # Language packs beyond English, and *-doc packages (they are leaves; nothing depends on them)
    while read -r p; do
        case "${p}" in
            language-pack-en | language-pack-en-base | language-pack-gnome-en | language-pack-gnome-en-base) ;;
            *) SLIM+=("${p}") ;;
        esac
    done < <(dpkg-query -W -f='${Package}\n' 'language-pack-*' '*-doc' 2>/dev/null || true)
    if [[ ${#SLIM[@]} -gt 0 ]]; then
        apt-get purge -y "${SLIM[@]}" || log "WARNING: could not remove ${SLIM[*]} (non-fatal)"
    fi
fi

log "Cleaning up..."
dpkg --configure -a 2>/dev/null || log "WARNING: dpkg configure had errors (DKMS-related, non-fatal)"
apt-get autoremove -y 2>/dev/null || log "WARNING: autoremove had errors (non-fatal)"
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*
rm -f /usr/sbin/policy-rc.d /root/.bash_history /root/.wget-hsts
# Fresh machine-id is generated on first boot of each system
truncate -s 0 /etc/machine-id

log "Chroot configuration complete."
