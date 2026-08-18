#!/usr/bin/env bash
set -euo pipefail

ARTIFACT="${CONTEXT_ENGINE_ARTIFACT:-}"
CHECKSUM="${CONTEXT_ENGINE_CHECKSUM:-}"
INSTALL_ROOT="${CONTEXT_ENGINE_INSTALL_ROOT:-$HOME/.local/lib/engineering-intelligence}"
BIN_DIR="${CONTEXT_ENGINE_BIN_DIR:-$HOME/.local/bin}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --artifact) ARTIFACT="$2"; shift 2 ;;
    --checksum) CHECKSUM="$2"; shift 2 ;;
    --install-root) INSTALL_ROOT="$2"; shift 2 ;;
    --bin-dir) BIN_DIR="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

[[ -n "$ARTIFACT" ]] || { echo "Provide --artifact or CONTEXT_ENGINE_ARTIFACT" >&2; exit 2; }
command -v python3 >/dev/null || { echo "Python 3.11+ is required" >&2; exit 2; }
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Python 3.11+ is required" >&2; exit 2; }

mkdir -p "$INSTALL_ROOT" "$BIN_DIR"
TEMP="$(mktemp)"
trap 'rm -f "$TEMP"' EXIT
if [[ "$ARTIFACT" =~ ^https:// ]]; then
  curl --fail --silent --show-error --location "$ARTIFACT" --output "$TEMP"
else
  cp "$ARTIFACT" "$TEMP"
fi

ACTUAL="$(sha256sum "$TEMP" | awk '{print $1}')"
if [[ -n "$CHECKSUM" && "$ACTUAL" != "$CHECKSUM" ]]; then
  echo "Scanner checksum mismatch" >&2
  exit 3
fi

cp "$TEMP" "$INSTALL_ROOT/engineering-intelligence-scanner.pyz"
chmod 0755 "$INSTALL_ROOT/engineering-intelligence-scanner.pyz"
cat > "$BIN_DIR/engineering-intelligence" <<EOF
#!/usr/bin/env bash
exec python3 "$INSTALL_ROOT/engineering-intelligence-scanner.pyz" "\$@"
EOF
chmod 0755 "$BIN_DIR/engineering-intelligence"
ln -sf "$BIN_DIR/engineering-intelligence" "$BIN_DIR/semantic-context"
printf 'Installed engineering-intelligence scanner (%s)\n' "$ACTUAL"
