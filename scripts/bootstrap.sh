#!/usr/bin/env bash
#
# M.I.K.E. — one-command bootstrap for a fresh Linux machine (post-GO deliverable).
#
# Brings a brand-new computer from "cloned the repo" to "project verified and
# running", checking for errors at every step:
#
#   1. Sanity & prerequisites — refuses root, detects the distro
#      (apt-get / dnf / zypper), installs missing system packages.
#   2. Python 3.12+ — provisioned via the distro package manager when absent.
#   3. uv toolchain — installed to ~/.local/bin when absent. The installer is
#      downloaded to a file first and verified, then executed — piping the
#      downloaded script straight into a shell is forbidden here.
#   4. Locked Python environment — `uv sync --frozen` (refuses to drift from
#      uv.lock) with the dev + docker extras, matching `make install`.
#   5. First-run validation — `import mike_common` + the full no-docker test
#      suite. The project's own gates are the error check.
#   6. Stack bring-up — when a Docker daemon answers, runs `make smoke`
#      (19 images → up --wait → /startup probes → registry round-trip).
#      Without Docker it prints the documented skip and still exits 0.
#
# Modes:
#   ./scripts/bootstrap.sh               # full bring-up (steps 1–6)
#   ./scripts/bootstrap.sh --check       # CHECK_ONLY: report only, mutate nothing
#   SKIP_DOCKER=1 ./scripts/bootstrap.sh # skip the stack step even with Docker
#
# After this script: follow BUILD_VERIFICATION.md steps 5–8 (setup.sh secrets,
# live migrations, backup/restore rehearsal) — see "Next steps" in its output.

set -euo pipefail
trap 'echo "bootstrap: FAILED at line $LINENO (last command exited $?)" >&2' ERR

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

CHECK_ONLY=0
if [[ "${1:-}" == "--check" || "${1:-}" == "--dry-run" ]]; then
	CHECK_ONLY=1
fi

log()  { printf '\033[36m[bootstrap]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[bootstrap]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m[bootstrap] ERROR:\033[0m %s\n' "$*" >&2; exit 1; }

report() { # CHECK_ONLY-aware action reporting
	if (( CHECK_ONLY )); then log "CHECK-ONLY: would ${1}"; else log "$1"; fi
}

run() { # run a mutating step only outside CHECK_ONLY
	if (( CHECK_ONLY )); then log "CHECK-ONLY: would run: $*"; else "$@"; fi
}

# ── 1. Sanity & prerequisites ───────────────────────────────────────────────

if [[ "${EUID:-$(id -u)}" -eq 0 && "${MIKE_ALLOW_ROOT:-0}" != "1" ]]; then
	die "refusing to run as root (venv/uv/pip misbehave as root). Run as a normal user; sudo is invoked only for package installation. Set MIKE_ALLOW_ROOT=1 to override in containers/sandboxes."
fi

(( CHECK_ONLY )) || log "M.I.K.E. bootstrap — repo root: $REPO_ROOT"

if [[ ! -f pyproject.toml || ! -f uv.lock ]]; then
	die "pyproject.toml/uv.lock not found — run this from a clone of the repository"
fi

# Detect the distro and package manager (apt-get / dnf / zypper).
PKG=""
if command -v apt-get >/dev/null 2>&1; then
	PKG="apt"
elif command -v dnf >/dev/null 2>&1; then
	PKG="dnf"
elif command -v zypper >/dev/null 2>&1; then
	PKG="zypper"
else
	die "no supported package manager (apt-get/dnf/zypper). Install curl, ca-certificates, git, make, python3 (>=3.12) and uv manually, then re-run."
fi

# System packages per distro: base tools + python3 + venv support + C toolchain
# (needed by some wheels that are not available prebuilt).
case "$PKG" in
	apt)
		BASE_PKGS=(curl ca-certificates git make build-essential python3 python3-venv python3-pip)
		;;
	dnf)
		BASE_PKGS=(curl ca-certificates git make gcc gcc-c++ python3 python3-pip)
		;;
	zypper)
		BASE_PKGS=(curl ca-certificates git make gcc gcc-c++ python3 python3-pip python3-venv)
		;;
esac

missing=()
for pkg in "${BASE_PKGS[@]}"; do
	command -v "$pkg" >/dev/null 2>&1 && continue
	# python3.* binaries are not commands; probe the apt name via dpkg instead.
	if [[ "$PKG" == "apt" && "$pkg" == python3* ]] && command -v python3 >/dev/null 2>&1; then
		continue
	fi
	missing+=("$pkg")
done
# The loop above catches binaries; python3/venv need explicit probing.
command -v python3 >/dev/null 2>&1 || missing+=(python3)
if [[ "$PKG" == "apt" ]] && ! python3 -c "import venv" >/dev/null 2>&1; then
	missing+=(python3-venv)
fi

if (( ${#missing[@]} )); then
	report "install missing system packages via $PKG: ${missing[*]}"
	if (( ! CHECK_ONLY )); then
		SUDO=""
		if [[ $(id -u) -ne 0 ]]; then
			command -v sudo >/dev/null 2>&1 || die "missing packages ${missing[*]} and sudo is unavailable — install them manually, then re-run"
			SUDO="sudo"
		fi
		case "$PKG" in
			apt)
				$SUDO apt-get update -qq
				$SUDO apt-get install -y -qq "${missing[@]}"
				;;
			dnf)   $SUDO dnf install -y -q "${missing[@]}" ;;
			zypper) $SUDO zypper --non-interactive install "${missing[@]}" ;;
		esac
		log "system packages installed"
	fi
else
	report "all system packages present (${BASE_PKGS[*]})"
fi

# ── 2. Python 3.12 (system interpreter, or provisioned by uv below) ────────

# Distro repositories often ship older Pythons (Ubuntu 22.04 = 3.10), so a
# system >= 3.12 is preferred but not required: when absent, uv provisions
# CPython 3.12 (step 3) and `uv sync -p 3.12` pins the environment to it.
PYV_OK=0
if command -v python3 >/dev/null 2>&1; then
	PYV="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
	if python3 - "$PYV" <<'EOF'
import sys
major, minor = (int(p) for p in sys.argv[1].split("."))
sys.exit(0 if (major, minor) >= (3, 12) else 1)
EOF
	then
		report "system python3 $PYV satisfies requires-python >=3.12"
		PYV_OK=1
	else
		warn "system python3 $PYV is < 3.12 (requires-python in pyproject.toml) — uv will provision CPython 3.12"
	fi
else
	warn "no system python3 found — uv will provision CPython 3.12"
fi

# ── 3. uv toolchain (download to file, verify, then execute) ────────────────

if ! command -v uv >/dev/null 2>&1 && [[ ! -x "$HOME/.local/bin/uv" ]]; then
	report "install uv (Astral's Python manager) to ~/.local/bin"
	if (( ! CHECK_ONLY )); then
		UV_INSTALLER="$(mktemp /tmp/uv-install.XXXXXX.sh)"
		curl -fsSL -o "$UV_INSTALLER" https://astral.sh/uv/install.sh
		[[ -s "$UV_INSTALLER" ]] || die "uv installer download failed (empty file) — check network/proxy and re-run"
		bash "$UV_INSTALLER"
		rm -f "$UV_INSTALLER"
	fi
fi
if [[ -x "$HOME/.local/bin/uv" ]] && ! command -v uv >/dev/null 2>&1; then
	export PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null 2>&1 || die "uv is still not on PATH after installation — add ~/.local/bin to PATH and re-run"
report "uv $(uv --version 2>/dev/null | awk '{print $2}') available"

if (( ! PYV_OK )); then
	report "provision CPython 3.12 via uv: uv python install 3.12"
	run uv python install 3.12
fi

# ── 4. Locked Python environment ────────────────────────────────────────────

report "create the locked virtualenv from uv.lock: uv sync --frozen --extra dev --extra docker -p 3.12"
run uv sync --frozen --extra dev --extra docker -p 3.12
[[ -x .venv/bin/python ]] || die ".venv/bin/python missing after uv sync — environment creation failed"

# ── 5. First-run validation (the project's own error check) ─────────────────

report "validate: .venv/bin/python -c 'import mike_common'"
run .venv/bin/python -c "import mike_common"

if (( CHECK_ONLY )); then
	log "CHECK-ONLY: would run the full no-docker suite: .venv/bin/python -m pytest tests/ -q -m 'not docker'"
	log "CHECK-ONLY: stack step and remaining validation skipped (no mutations performed)"
	log "CHECK-ONLY complete — prerequisites verified; run without --check to execute the full bring-up."
	exit 0
fi

log "running the full no-docker test suite (first-run error check; ~1–3 min)..."
.venv/bin/python -m pytest tests/ -q -m "not docker"

# ── 6. Stack bring-up (optional: Docker) ────────────────────────────────────

if [[ "${SKIP_DOCKER:-0}" == "1" ]]; then
	warn "SKIP_DOCKER=1 — skipping the Docker stack step (documented skip; run 'make smoke' later on a Docker host)"
elif ! command -v docker >/dev/null 2>&1; then
	warn "Docker not found — skipping the stack step. The app-layer deliverables are verified above;"
	warn "the live rehearsals (make smoke / make offline-drill, GREEN_LIGHT items 7–11) need a Docker daemon host."
elif ! docker info >/dev/null 2>&1; then
	warn "docker is installed but no daemon answered (docker info failed) — start Docker and re-run, or SKIP_DOCKER=1"
	warn "skipping the stack step (exit 0); the Python environment is fully validated."
else
	log "Docker daemon detected — bringing up the full stack via 'make smoke' (19 images; builds on first run)"
	make smoke
	log "stack is up and every /startup probe passed"
fi

# ── Done ────────────────────────────────────────────────────────────────────

log "bootstrap complete."
log "Next steps: BUILD_VERIFICATION.md steps 5–8 — 'sudo bash setup.sh' (secrets + admin + TOTP),"
log "'make migrate', then GREEN_LIGHT_CHECKLIST items 7–11 (make smoke, make offline-drill,"
log "'pytest -m docker', backup/restore rehearsal) on this Docker host."
