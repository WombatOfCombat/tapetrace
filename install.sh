#!/bin/sh
# tapetrace installer for Linux (any distribution). No root needed; everything goes under your home.
#
#   ./install.sh              install or update (the CLI, the app's launcher entry, icon, offline page)
#   ./install.sh --uninstall  remove exactly what install put there
#   ./install.sh --uninstall --purge   also delete the app's cache (finished runs)
#   options: --yes (don't ask), --no-desktop (skip launcher entry and icon)
#
# It uses uv (https://docs.astral.sh/uv/) when present: uv fetches a suitable Python by itself, so
# the system Python doesn't matter. Without uv it uses python3 >= 3.12 and a virtual environment.
# If neither is there it offers to install uv, and only does so if you say yes.
set -eu

APP=tapetrace
SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
CACHE=${XDG_CACHE_HOME:-$HOME/.cache}
BIN=$HOME/.local/bin
HOME_DIR=$DATA/$APP
MANIFEST=$HOME_DIR/installed.txt
DESKTOP=$DATA/applications/$APP.desktop
ICON=$DATA/icons/hicolor/scalable/apps/$APP.svg
OFFLINE=$HOME_DIR/$APP-offline.html

YES=0; DESK=1; MODE=install; PURGE=0
for a in "$@"; do
  case $a in
    --yes|-y) YES=1 ;;
    --no-desktop) DESK=0 ;;
    --uninstall) MODE=uninstall ;;
    --purge) PURGE=1 ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $a (try --help)" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "tapetrace: $*"; }
die() { printf '%s\n' "tapetrace: $*" >&2; exit 1; }
ask() {  # ask "question" -> 0 for yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || return 1
  printf '%s [y/N] ' "tapetrace: $1"
  read -r ans || return 1
  case $ans in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

[ "$(uname -s)" = Linux ] || die "this installer is for Linux. Elsewhere: pip install $SRC, or open the offline page (tapetrace gui --export-static FILE)."

# ---- uninstall ----------------------------------------------------------------------------------
if [ "$MODE" = uninstall ]; then
  [ -f "$MANIFEST" ] || die "nothing to uninstall ($MANIFEST is missing)"
  method=$(sed -n 's/^method=//p' "$MANIFEST")
  case $method in
    uv) if command -v uv >/dev/null 2>&1; then uv tool uninstall "$APP" >/dev/null 2>&1 || true; fi ;;
    venv) rm -rf "$HOME_DIR/venv" ;;
  esac
  sed -n 's/^file=//p' "$MANIFEST" | while IFS= read -r f; do
    [ -n "$f" ] && { [ -f "$f" ] || [ -L "$f" ]; } && rm -f "$f" && say "removed $f"
  done
  rm -f "$MANIFEST"
  rmdir "$HOME_DIR" 2>/dev/null || true
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
  if [ "$PURGE" = 1 ]; then rm -rf "$CACHE/$APP/gui"; rmdir "$CACHE/$APP" 2>/dev/null || true; say "removed the app cache"; fi
  say "uninstalled"
  exit 0
fi

# ---- install ------------------------------------------------------------------------------------
[ -f "$SRC/pyproject.toml" ] || die "run this script from the tapetrace source folder"
mkdir -p "$HOME_DIR" "$BIN"

python_ok() {
  command -v python3 >/dev/null 2>&1 &&
    python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null
}

if ! command -v uv >/dev/null 2>&1 && ! python_ok; then
  say "needs uv, or python3 3.12 or newer; neither was found"
  if ask "install uv now from astral.sh (the official installer, into your home)?"; then
    if command -v curl >/dev/null 2>&1; then curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget >/dev/null 2>&1; then wget -qO- https://astral.sh/uv/install.sh | sh
    else die "needs curl or wget to fetch uv"; fi
    PATH=$HOME/.local/bin:$HOME/.cargo/bin:$PATH
    command -v uv >/dev/null 2>&1 || die "uv did not install; see https://docs.astral.sh/uv/"
  else
    die "install uv (https://docs.astral.sh/uv/) or Python 3.12+, then run this again"
  fi
fi

if command -v uv >/dev/null 2>&1; then
  method=uv
  say "installing with uv"
  uv tool install --force --reinstall "$SRC" >/dev/null
  exe=$(uv tool dir --bin)/$APP
  linked=""
else
  method=venv
  say "installing into $HOME_DIR/venv"
  python3 -m venv "$HOME_DIR/venv"
  "$HOME_DIR/venv/bin/python" -m pip install --quiet --upgrade pip
  "$HOME_DIR/venv/bin/python" -m pip install --quiet --upgrade "$SRC"
  exe=$HOME_DIR/venv/bin/$APP
  ln -sf "$exe" "$BIN/$APP"
  linked=$BIN/$APP
fi
[ -x "$exe" ] || die "install finished but $exe is missing"

"$exe" gui --export-static "$OFFLINE" >/dev/null
files="$OFFLINE"
[ -n "$linked" ] && files="$files
$linked"

if [ "$DESK" = 1 ]; then
  mkdir -p "$(dirname "$DESKTOP")" "$(dirname "$ICON")"
  cp "$SRC/assets/$APP.svg" "$ICON"
  cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=tapetrace
GenericName=Copper-tape board maker
Comment=Turn a KiCad board into 3D-printable plates for copper tape
Exec="$exe" gui %f
Icon=$APP
Terminal=false
Categories=Development;Electronics;Engineering;
MimeType=application/x-kicad-pcb;
Keywords=KiCad;PCB;3D print;STL;copper tape;
StartupNotify=false
EOF
  files="$files
$DESKTOP
$ICON"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
fi

{
  echo "method=$method"
  echo "exe=$exe"
  printf '%s\n' "$files" | sed 's/^/file=/'
} > "$MANIFEST"

say "installed: $exe"
say "offline page (for other computers): $OFFLINE"
[ "$DESK" = 1 ] && say "launcher entry: $DESKTOP"
ondir=$(dirname "${linked:-$exe}")
case ":$PATH:" in
  *":$ondir:"*) ;;
  *) say "note: $ondir is not on your PATH; add it to run 'tapetrace' from a terminal" ;;
esac
say "start the app with: tapetrace gui   (or from your app launcher)"
