#!/bin/bash
# Debris R Us Lead Finder: install or update on a Mac that stays on (macOS 12 or newer, Intel or Apple chip).
#
# Paste this one line into Terminal (Applications → Utilities → Terminal):
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/orlandoa24/Debris-R-US-Lead-Finder/claude/keen-cori-t4d09m/deploy/setup-mac.sh)"
#
# Run the same line again any time to update. Your leads, notes, settings and passwords are kept.
#
# What it does:
#   - puts the app in ~/DebrisLeads (code in app/, your data in data/, passwords in .env)
#   - installs Python from python.org if this Mac doesn't have 3.11 or newer (asks for your Mac password)
#   - installs the browser the app uses to read the permit sites
#   - asks for the app password and optional keys (SAM.gov, bid mailbox, Sarasota County login)
#   - starts the app in the background, and again every time you log in
#   - keeps the Mac awake and turns it back on after a power outage (asks for your Mac password)
#   - shares it with your iPad privately through Tailscale (https://<name>.ts.net). Uses the Tailscale app if
#     it's installed; otherwise builds Tailscale's command-line version, which works on macOS 12
set -euo pipefail

REPO="orlandoa24/Debris-R-US-Lead-Finder"
BRANCH="${DEBRIS_BRANCH:-claude/keen-cori-t4d09m}"
HOME_DIR="$HOME/DebrisLeads"
APP="$HOME_DIR/app"
DATA="$HOME_DIR/data"
VENV="$HOME_DIR/venv"
ENVF="$HOME_DIR/.env"
LABEL="com.debrisrus.leadfinder"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
TS_APP="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
PORT=8000

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  ✓ %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }
ask()  { local __v; read -r -p "  $1 " __v </dev/tty || true; printf '%s' "$__v"; }
asks() { local __v; read -r -s -p "  $1 " __v </dev/tty || true; echo >/dev/tty; printf '%s' "$__v"; }

[ "$(uname)" = "Darwin" ] || { echo "This installer is for a Mac. On Linux use deploy/setup-server.sh."; exit 1; }
mkdir -p "$HOME_DIR" "$DATA/logs"

# ---------------------------------------------------------------- 1. code
say "1/6  Downloading the lead finder"
tmp="$(mktemp -d)"
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar -xz -C "$tmp"
src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -1)"
rm -rf "$APP.new" && mv "$src" "$APP.new"
rm -rf "$APP.old"; [ -d "$APP" ] && mv "$APP" "$APP.old"
mv "$APP.new" "$APP"; rm -rf "$APP.old" "$tmp"
ok "Saved in $APP"

# ---------------------------------------------------------------- 2. python
say "2/6  Checking for Python"
PY=""
for c in /Library/Frameworks/Python.framework/Versions/3.1[1-9]/bin/python3 /usr/local/bin/python3.1[1-9] /opt/homebrew/bin/python3.1[1-9]; do
  [ -x "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && PY="$c"
done
if [ -z "$PY" ]; then
  pkg=""
  for n in $(seq 25 -1 1); do
    u="https://www.python.org/ftp/python/3.13.$n/python-3.13.$n-macos11.pkg"
    if curl -fsIL -o /dev/null "$u"; then pkg="$u"; break; fi
  done
  [ -n "$pkg" ] || { warn "Couldn't find the Python installer. Install Python 3.13 from python.org, then run this again."; exit 1; }
  echo "  Installing ${pkg##*/} from python.org. Enter your Mac login password if asked (it won't show as you type)."
  curl -fL --progress-bar -o "$HOME_DIR/python.pkg" "$pkg"
  sudo -v
  echo "  Installing Python. This takes 1–3 minutes and shows nothing until it's done..."
  sudo installer -pkg "$HOME_DIR/python.pkg" -target / >/dev/null
  rm -f "$HOME_DIR/python.pkg"
  PY="$(ls -d /Library/Frameworks/Python.framework/Versions/3.13/bin/python3)"
fi
ok "Using $("$PY" --version)"

# ---------------------------------------------------------------- 3. packages + browser
say "3/6  Installing the app's parts (a few minutes the first time)"
[ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || { rm -rf "$VENV"; "$PY" -m venv "$VENV"; }
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r "$APP/requirements.txt" certifi
ok "Packages installed"
echo "  Downloading the browser the app uses (about 150 MB)..."
"$VENV/bin/python" -m playwright install chromium >/dev/null 2>&1 || warn "Browser download had a problem; checking below"
CHROME_PATH=""
if ! (cd "$APP" && "$VENV/bin/python" - <<'PYEOF' >/dev/null 2>&1
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(); b.new_page().set_content("ok"); b.close()
PYEOF
); then
  if [ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
    CHROME_PATH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    warn "Using Google Chrome to read the permit sites"
  else
    warn "The built-in browser wouldn't start. Install Google Chrome, then run this again."
  fi
else
  ok "Browser works"
fi

# ---------------------------------------------------------------- 4. passwords and keys
say "4/6  Passwords and keys"
setenv() {   # setenv KEY VALUE  (writes/replaces one line in .env)
  local k="$1" v="$2"
  touch "$ENVF"; chmod 600 "$ENVF"
  grep -v "^$k=" "$ENVF" > "$ENVF.tmp" || true
  printf '%s=%s\n' "$k" "$v" >> "$ENVF.tmp"
  mv "$ENVF.tmp" "$ENVF"; chmod 600 "$ENVF"
}
has() { [ -f "$ENVF" ] && grep -q "^$1=." "$ENVF"; }

if ! has DASHBOARD_PASSWORD; then
  while :; do
    p1="$(asks "Choose a password for the app (8+ characters, you'll type it once on the iPad):")"
    p2="$(asks "Type it again:")"
    [ "${#p1}" -ge 8 ] && [ "$p1" = "$p2" ] && break
    warn "Didn't match or too short. Try again."
  done
  setenv DASHBOARD_PASSWORD "$p1"
  ok "App password saved"
else
  ok "App password already set (keeping it)"
fi
[ -n "$CHROME_PATH" ] && setenv CHROMIUM_PATH "$CHROME_PATH"

ENABLE=""
if ! has SAM_API_KEY; then
  k="$(asks "SAM.gov API key (sam.gov → your profile → Account Details → Public API Key). Press Return to skip:")"
  [ -n "$k" ] && { setenv SAM_API_KEY "$k"; ENABLE="$ENABLE sam"; ok "SAM.gov key saved"; }
fi
if ! has BIDS_IMAP_USER; then
  u="$(ask "Bid mailbox Gmail address (Return to skip):")"
  if [ -n "$u" ]; then
    k="$(asks "That Gmail's App Password (16 letters; Google Account → Security → App passwords):")"
    k="${k// /}"
    setenv BIDS_IMAP_HOST imap.gmail.com; setenv BIDS_IMAP_USER "$u"; setenv BIDS_IMAP_PASSWORD "$k"
    setenv SMTP_PASSWORD "$k"
    to="$(ask "Email the morning summary to (Return to skip):")"; to="${to// /}"
    ENABLE="$ENABLE inbox"; [ -n "$to" ] && ENABLE="$ENABLE digest:$u:$to"
    ok "Bid mailbox saved"
  fi
fi
if ! has SARASOTA_COUNTY_ACA_USER; then
  u="$(ask "Sarasota County Citizen Access login (free account at aca-prod.accela.com/SARASOTACO). Username, or Return to skip:")"
  if [ -n "$u" ]; then
    k="$(asks "Its password:")"
    setenv SARASOTA_COUNTY_ACA_USER "$u"; setenv SARASOTA_COUNTY_ACA_PASSWORD "$k"
    ENABLE="$ENABLE sarasota_county"; ok "Sarasota County login saved"
  fi
fi

# Settings live in data/config.yaml (the iPad Settings page edits the same file). Turn on what was just set up.
(cd "$APP" && DEBRIS_DATA_DIR="$DATA" "$VENV/bin/python" - $ENABLE <<'PYEOF'
import sys, yaml
from pathlib import Path
from debris_leads.config import ROOT, data_dir
p = data_dir() / "config.yaml"
cfg = yaml.safe_load(p.read_text()) if p.exists() else yaml.safe_load((ROOT / "config.example.yaml").read_text())
for item in sys.argv[1:]:
    if item in ("sam", "inbox"):
        cfg.setdefault("bids", {}).setdefault(item, {})["enabled"] = True
    elif item == "sarasota_county":
        cfg.setdefault("sources", {}).setdefault("sarasota_county", {})["enabled"] = True
    elif item.startswith("digest:"):
        _, user, to = item.split(":", 2)
        d = cfg.setdefault("digest", {})
        d.update(enabled=True, smtp_user=user, to=[t.strip() for t in to.split(",") if t.strip()])
p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))
PYEOF
)
ok "Settings saved in $DATA/config.yaml"

# ---------------------------------------------------------------- 5. run in the background
say "5/6  Starting the lead finder"
CERTS="$("$VENV/bin/python" -c 'import certifi; print(certifi.where())')"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$VENV/bin/python</string><string>-m</string><string>debris_leads.scheduler</string>
  </array>
  <key>WorkingDirectory</key><string>$APP</string>
  <key>EnvironmentVariables</key><dict>
    <key>DEBRIS_DATA_DIR</key><string>$DATA</string>
    <key>DEBRIS_ENV_FILE</key><string>$ENVF</string>
    <key>DEBRIS_LOG_FILE</key><string>$DATA/logs/app.log</string>
    <key>HOST</key><string>127.0.0.1</string>
    <key>PORT</key><string>$PORT</string>
    <key>SSL_CERT_FILE</key><string>$CERTS</string>
    <key>TZ</key><string>America/New_York</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$DATA/logs/startup.log</string>
  <key>StandardErrorPath</key><string>$DATA/logs/startup.log</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
sleep 2
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for _ in $(seq 1 90); do curl -fs "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
if curl -fs "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
  ok "Running. On this Mac: http://127.0.0.1:$PORT"
else
  warn "It didn't answer yet. Last lines of the log:"
  tail -20 "$DATA/logs/startup.log" 2>/dev/null || true; tail -20 "$DATA/logs/app.log" 2>/dev/null || true; exit 1
fi

# ---------------------------------------------------------------- 6. stay awake + iPad access
say "6/6  Keeping the Mac awake and connecting the iPad"
echo "  Enter your Mac login password if asked."
if pmset -g batt 2>/dev/null | grep -q InternalBattery; then
  sudo pmset -c sleep 0 disksleep 0 displaysleep 10 womp 1 && ok "Won't sleep while plugged in (keep it plugged in, lid open)"
else
  sudo pmset -a sleep 0 disksleep 0 displaysleep 10 womp 1 && ok "Won't sleep (the screen still turns off)"
  sudo pmset -a autorestart 1 >/dev/null 2>&1 && ok "Turns back on by itself after a power outage"
fi

# Tailscale: use the Mac app if it's installed. Otherwise (e.g. macOS 12, where the current app won't install)
# build Tailscale's open-source command-line version, which runs at boot as a system service.
TS_CLI_VERSION="v1.94.2"     # newest release that builds with Go 1.25, the last Go for macOS 12
# The app counts only if it actually runs: on macOS 12 the current app is installed fine but crashes.
TS="/usr/local/bin/tailscale"
TS_NOTE="Tailscale runs as a system service and starts by itself when the Mac turns on."
if [ -x "$TS_APP" ] && bash -c '"$0" version >/dev/null; exit $?' "$TS_APP" >/dev/null 2>&1; then
  TS="$TS_APP"
  TS_NOTE='In the Tailscale menu-bar app, turn on "Launch at login".'
elif [ -d /Applications/Tailscale.app ]; then
  warn "The Tailscale app in Applications doesn't run on this macOS. You can drag it to the Trash."
fi
if [ "$TS" = "/usr/local/bin/tailscale" ] && { [ ! -x /usr/local/bin/tailscale ] || [ ! -x /usr/local/bin/tailscaled ]; }; then
  echo "  Setting up Tailscale's command-line version (works on macOS 12)."
  echo "  This downloads Go and builds Tailscale: about 5–15 minutes on an older Mac."
  arch="$(uname -m)"; [ "$arch" = "x86_64" ] && arch=amd64
  B="$HOME_DIR/build"; rm -rf "$B"; mkdir -p "$B"
  # Go 1.25 from the Go module proxy (the same place `go` itself fetches toolchains from).
  gover="$(curl -fsSL https://proxy.golang.org/golang.org/toolchain/@v/list | "$VENV/bin/python" -c '
import re, sys
arch = sys.argv[1]
vs = [l.strip() for l in sys.stdin if re.fullmatch(rf"v0\.0\.1-go1\.25\.\d+\.darwin-{arch}", l.strip())]
print(max(vs, key=lambda v: int(v.split(".")[-2])) if vs else "")' "$arch")"
  [ -n "$gover" ] || { warn "Couldn't find Go to download. Check the internet connection and run this again."; exit 1; }
  curl -fL --progress-bar -o "$B/go.zip" "https://proxy.golang.org/golang.org/toolchain/@v/$gover.zip"
  (cd "$B" && unzip -q go.zip && rm go.zip)
  GOROOT_DIR="$B/golang.org/toolchain@$gover"
  chmod -R u+x "$GOROOT_DIR/bin" "$GOROOT_DIR/pkg/tool"
  echo "  Building Tailscale $TS_CLI_VERSION..."
  GOTOOLCHAIN=local CGO_ENABLED=0 GOFLAGS=-modcacherw GOPATH="$B/gopath" GOCACHE="$B/cache" \
    GOROOT="$GOROOT_DIR" "$GOROOT_DIR/bin/go" install "tailscale.com/cmd/tailscale@$TS_CLI_VERSION" "tailscale.com/cmd/tailscaled@$TS_CLI_VERSION"
  sudo -v
  echo "  Installing Tailscale as a system service..."
  sudo mkdir -p /usr/local/bin
  sudo cp "$B/gopath/bin/tailscale" /usr/local/bin/tailscale
  sudo "$B/gopath/bin/tailscaled" install-system-daemon
  chmod -R u+w "$B" 2>/dev/null; rm -rf "$B"
  ok "Tailscale installed (starts when the Mac turns on)"
fi
for _ in $(seq 1 30); do "$TS" status --json >/dev/null 2>&1 && break; sleep 1; done
state="$("$TS" status --json 2>/dev/null | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("BackendState",""))' 2>/dev/null || true)"
if [ "$state" != "Running" ] && [ "$TS" = "/usr/local/bin/tailscale" ]; then
  echo
  echo "  Sign this Mac in to Tailscale: a link appears below. Hold ⌘ (Command) and double-click it,"
  echo "  sign in with the same account you'll use on the iPad, then come back here."
  sudo "$TS" up --hostname=debris-leads --operator="$USER" || true
  state="$("$TS" status --json 2>/dev/null | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin).get("BackendState",""))' 2>/dev/null || true)"
fi

URL=""
if [ "$state" = "Running" ]; then
  sudo "$TS" serve --bg "$PORT" >/dev/null 2>&1 || sudo "$TS" serve --bg "$PORT" || true
  NAME="$("$TS" status --json 2>/dev/null | "$VENV/bin/python" -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)"
  [ -n "$NAME" ] && URL="https://$NAME"
  [ -n "$URL" ] && ok "Shared privately with your devices at $URL"
else
  warn "Tailscale isn't signed in on this Mac yet. Run this installer again to finish."
fi

if [ "$(fdesetup isactive 2>/dev/null || echo false)" = "true" ]; then
  FV="FileVault is on, so after a restart someone has to log in to this Mac before the app starts."
else
  FV="Turn on automatic login so it starts after a restart: System Preferences → Users & Groups → Login Options."
fi

IPAD_URL="$URL"
[ -n "$IPAD_URL" ] || IPAD_URL="https://<this Mac's Tailscale name>.ts.net  (run this installer again after installing Tailscale)"

cat <<EOF

────────────────────────────────────────────────────────────
 Done. The lead finder runs in the background and checks for
 new permits and bids at 6:15am and 1:15pm. The first check
 starts now and takes 30–45 minutes.

 On the iPad: open Tailscale (switch on), then in Safari go to
   $IPAD_URL
 sign in, then Share → Add to Home Screen.

 Keep in mind:
   • $FV
   • $TS_NOTE
   • To update later, run the same Terminal line again.
   • Log: $DATA/logs/app.log
────────────────────────────────────────────────────────────
EOF
