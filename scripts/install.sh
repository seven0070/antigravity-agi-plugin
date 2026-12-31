#!/usr/bin/env bash
set -euo pipefail

MODE="copy"
TARGET_DIR="${HOME}/.gemini/config/plugins/antigravity-agi"

usage() {
  cat <<'EOF'
Usage: install.sh [--copy | --symlink] [--target DIR]

Options:
  --copy         Copy plugin files into target directory (default)
  --symlink      Install target directory as a symlink to this plugin source
  --target DIR   Target installation directory (default: ~/.gemini/config/plugins/antigravity-agi)
  -h, --help     Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --copy)
      MODE="copy"
      shift
      ;;
    --symlink)
      MODE="symlink"
      shift
      ;;
    --target)
      if [[ $# -lt 2 || -z "$2" ]]; then
        echo "Error: --target requires a directory argument" >&2
        exit 2
      fi
      TARGET_DIR="$2"
      shift 2
      ;;
    --target=*)
      TARGET_DIR="${1#*=}"
      if [[ -z "$TARGET_DIR" ]]; then
        echo "Error: --target requires a non-empty directory" >&2
        exit 2
      fi
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PLUGINS_DIR="${HOME}/.gemini/config/plugins"
DATA_DIR="${HOME}/.gemini/config/antigravity-agi/data"
TARGET_PARENT="$(dirname "$TARGET_DIR")"

mkdir -p "$PLUGINS_DIR" "$DATA_DIR" "$TARGET_PARENT"

# Resolve canonical paths safely to avoid clobbering source if TARGET_DIR == SRC_DIR.
RESOLVED_SRC="$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$SRC_DIR")"
RESOLVED_TARGET_PARENT="$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$TARGET_PARENT")"
TARGET_BASE="$(basename "$TARGET_DIR")"
CANONICAL_TARGET="${RESOLVED_TARGET_PARENT}/${TARGET_BASE}"

if [[ "$MODE" == "symlink" ]]; then
  if [[ "$CANONICAL_TARGET" == "$RESOLVED_SRC" ]]; then
    echo "Target directory is already the plugin source: $SRC_DIR"
  else
    if [[ -L "$TARGET_DIR" || -f "$TARGET_DIR" ]]; then
      rm -f "$TARGET_DIR"
    elif [[ -d "$TARGET_DIR" ]]; then
      rm -rf "$TARGET_DIR"
    fi
    ln -s "$SRC_DIR" "$TARGET_DIR"
    echo "Linked plugin: $TARGET_DIR -> $SRC_DIR"
  fi
else
  if [[ "$CANONICAL_TARGET" == "$RESOLVED_SRC" ]]; then
    echo "Target directory matches source directory ($SRC_DIR); skipping copy."
  else
    STAGE_DIR="$(mktemp -d "${RESOLVED_TARGET_PARENT}/.antigravity-agi.stage.XXXXXX")"
    BACKUP_DIR=""
    cleanup() {
      if [[ -n "${STAGE_DIR:-}" && -d "$STAGE_DIR" ]]; then
        rm -rf "$STAGE_DIR"
      fi
    }
    trap cleanup EXIT

    python3 - "$SRC_DIR" "$STAGE_DIR" <<'PY'
import shutil
import sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])

ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".pytest_cache")
shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)
PY

    if [[ -L "$TARGET_DIR" || -f "$TARGET_DIR" ]]; then
      rm -f "$TARGET_DIR"
      mv "$STAGE_DIR" "$TARGET_DIR"
      STAGE_DIR=""
    elif [[ -d "$TARGET_DIR" ]]; then
      BACKUP_DIR="${RESOLVED_TARGET_PARENT}/.antigravity-agi.backup.$$"
      rm -rf "$BACKUP_DIR"
      mv "$TARGET_DIR" "$BACKUP_DIR"
      if mv "$STAGE_DIR" "$TARGET_DIR"; then
        STAGE_DIR=""
        rm -rf "$BACKUP_DIR"
      else
        mv "$BACKUP_DIR" "$TARGET_DIR"
        exit 1
      fi
    else
      mv "$STAGE_DIR" "$TARGET_DIR"
      STAGE_DIR=""
    fi

    chmod +x "$TARGET_DIR/scripts/install.sh" "$TARGET_DIR/scripts/doctor.py" "$TARGET_DIR/server/mcp_server.py" || true
    echo "Installed plugin copy to: $TARGET_DIR"
  fi
fi

echo "Seeding Brain Vault in ${DATA_DIR}/brain (preserving existing notes)..."
PYTHONDONTWRITEBYTECODE=1 python3 -B -c 'import sys; sys.path.insert(0, sys.argv[1]); from core.store import CognitiveStore; from core.vault import BrainVaultEngine; r = BrainVaultEngine(CognitiveStore(data_dir=sys.argv[2])).init_vault(seed_principles=True, force=False); print("Brain Vault ready: {} ({} notes, {} newly seeded)".format(r["vault_dir"], r["total_notes"], len(r["seeded_files"])))' "$TARGET_DIR" "$DATA_DIR"

echo "Running health doctor against $TARGET_DIR..."
PYTHONDONTWRITEBYTECODE=1 python3 -B "$TARGET_DIR/scripts/doctor.py" --plugin-dir "$TARGET_DIR"
