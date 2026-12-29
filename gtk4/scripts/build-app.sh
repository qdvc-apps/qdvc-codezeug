#!/usr/bin/env bash
# Build QDVC Codezeug (GTK 4 / libadwaita) as a Flatpak and install it for
# the current user (no root, no Flathub publishing). Adapted from QDVC
# Empirics' build script.
#
#   scripts/build-app.sh               # check, run the tests, build the Flatpak into build/
#   scripts/build-app.sh --install     # ...and install it for your user
#   scripts/build-app.sh --run         # after building/installing, start it
#   scripts/build-app.sh --bundle      # also write build/qdvc-codezeug.flatpak (a single-file bundle)
#   scripts/build-app.sh --uninstall   # remove the installed app (your folders untouched)
#   scripts/build-app.sh --no-tests    # skip the unit tests
#
# Needs flatpak and flatpak-builder, and the GNOME runtime and SDK the
# manifest names (installed once from Flathub; the script says how). The
# first build also fetches VTE and three of its subprojects from git (pinned
# by tag and commit in the manifest) and compiles VTE, which takes a few
# minutes; flatpak-builder keeps them in .flatpak-builder/ for later builds.
set -euo pipefail

cd "$(dirname "$0")/.."
APP_ID="qdvc.codezeug.gtk4app"
MANIFEST="flatpak/$APP_ID.yml"
BUILD="build/flatpak-app"
STATE="build/flatpak-builder"
REPO="build/flatpak-repo"
RUNTIME_VERSION="$(sed -n "s/^runtime-version: *'\{0,1\}\([^']*\)'\{0,1\}/\1/p" "$MANIFEST")"

install=0 uninstall=0 tests=1 run=0 bundle=0
for arg in "$@"; do
    case "$arg" in
        --install) install=1 ;;
        --uninstall) uninstall=1 ;;
        --no-tests) tests=0 ;;
        --run) run=1 ;;
        --bundle) bundle=1 ;;
        -h|--help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

say() { printf '==> %s\n' "$*"; }
need() { command -v "$1" >/dev/null 2>&1 || { echo "error: $1 is not installed. $2" >&2; exit 1; }; }

need flatpak "Install it from your distribution (e.g. sudo apt install flatpak)."

running() { flatpak ps --columns=application 2>/dev/null | grep -qx "$APP_ID"; }
ask_running_to_quit() {
    # Ask the running copy to quit through its D-Bus actions. If it has unsaved
    # changes it asks what to do and stays open: it is never killed, so no edit
    # is lost. Returns 0 if it quit.
    if command -v gdbus >/dev/null 2>&1; then
        gdbus call --session --dest "$APP_ID" --object-path "/${APP_ID//./\/}" \
            --method org.gtk.Actions.Activate quit [] {} >/dev/null 2>&1 || true
    fi
    for _ in $(seq 1 50); do running || return 0; sleep 0.1; done
    return 1
}

if [[ $uninstall -eq 1 ]]; then
    if running && ! ask_running_to_quit; then
        echo "error: QDVC Codezeug is still running (it may have unsaved changes). Close it and try again." >&2
        exit 1
    fi
    flatpak uninstall --user -y "$APP_ID" || true
    say "Uninstalled (your folders and ~/.var/app/$APP_ID are untouched)"
    exit 0
fi

need flatpak-builder "Install it from your distribution (e.g. sudo apt install flatpak-builder)."

# --- the runtime ------------------------------------------------------------
missing=()
for ref in "org.gnome.Platform//$RUNTIME_VERSION" "org.gnome.Sdk//$RUNTIME_VERSION"; do
    flatpak info "$ref" >/dev/null 2>&1 || missing+=("$ref")
done
if [[ ${#missing[@]} -gt 0 ]]; then
    cat >&2 <<HELP
error: the GNOME $RUNTIME_VERSION runtime is not installed. Install it once:
  flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
  flatpak install --user flathub ${missing[*]}
(To build against another GNOME version, change runtime-version in $MANIFEST.)
HELP
    exit 1
fi
if ! flatpak run --command=python3 "org.gnome.Platform//$RUNTIME_VERSION" -c \
        'import gi; gi.require_version("Adw", "1"); gi.require_version("GtkSource", "5"); from gi.repository import Adw, GtkSource' \
        >/dev/null 2>&1; then
    cat >&2 <<HELP
error: the GNOME $RUNTIME_VERSION runtime lacks PyGObject, libadwaita or GtkSourceView 5 for Python.
GtkSourceView 5 is expected in the GNOME runtime; if a future runtime drops it, add a
gtksourceview module to $MANIFEST (as is done for VTE).
HELP
    exit 1
fi
say "GNOME $RUNTIME_VERSION runtime: Python, PyGObject, libadwaita and GtkSourceView 5 present"

# --- checks and tests ---------------------------------------------------------
if grep -nE -- '^[^#]*(--share=network|--socket=network)' "$MANIFEST"; then
    echo "error: $MANIFEST must not grant the app network access" >&2
    exit 1
fi
if [[ $tests -eq 1 ]]; then
    say "Running the tests (the window test runs only where GTK 4 and a display are available)"
    python3 -m unittest discover -s tests -q
fi
command -v desktop-file-validate >/dev/null 2>&1 && desktop-file-validate "data/$APP_ID.desktop"
command -v appstreamcli >/dev/null 2>&1 && appstreamcli validate --no-net --explain "data/$APP_ID.metainfo.xml" >/dev/null \
    || true

# --- build ---------------------------------------------------------------------
was_running=0
if [[ $install -eq 1 ]] && running; then
    say "Asking the running copy to quit"
    if ask_running_to_quit; then
        was_running=1
    else
        say "It is still running (perhaps asking about unsaved changes); installing anyway."
        say "The new version starts the next time you open QDVC Codezeug."
    fi
fi
say "Building $APP_ID (GNOME $RUNTIME_VERSION; the first build also compiles VTE, a few minutes)"
builder=(flatpak-builder --force-clean --disable-rofiles-fuse --state-dir="$STATE")
if [[ $install -eq 1 ]]; then
    "${builder[@]}" --user --install "$BUILD" "$MANIFEST"
else
    "${builder[@]}" "$BUILD" "$MANIFEST"
fi
if ! flatpak-builder --run "$BUILD" "$MANIFEST" python3 -c \
        'import gi; gi.require_version("Vte", "3.91"); from gi.repository import Vte' >/dev/null 2>&1; then
    echo "error: the build has no VTE for Python (Vte-3.91 typelib); see the vte module in $MANIFEST" >&2
    exit 1
fi
say "VTE (terminal) built with GObject introspection"
if [[ $bundle -eq 1 ]]; then
    "${builder[@]}" --repo="$REPO" "$BUILD" "$MANIFEST" >/dev/null
    flatpak build-bundle "$REPO" "build/qdvc-codezeug.flatpak" "$APP_ID"
    say "Wrote build/qdvc-codezeug.flatpak (install elsewhere with flatpak install --user <file>)"
fi
if [[ $install -eq 1 ]]; then
    say "Installed: open QDVC Codezeug from Activities, or run: flatpak run $APP_ID [folder…]"
    say "Permissions: home folder, no network for the app, host shell for the terminal."
    say "Check them with Flatseal or: flatpak info --show-permissions $APP_ID"
    if [[ $was_running -eq 1 ]]; then run=1; fi
fi
if [[ $run -eq 1 ]]; then
    if [[ $install -eq 1 ]]; then
        say "Starting QDVC Codezeug"
        nohup flatpak run "$APP_ID" >/dev/null 2>&1 &
    else
        say "Starting the build (not installed)"
        nohup flatpak-builder --run "$BUILD" "$MANIFEST" qdvc-codezeug >/dev/null 2>&1 &
    fi
fi
say "Done"
