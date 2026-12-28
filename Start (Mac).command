#!/bin/bash
# Double-click to start. The first time: right-click this file and choose Open.
cd "$(dirname "$0")" || exit 1
home="$HOME/Library/Application Support/GermanJobFilter"
py="$home/venv/bin/python"
stop() { echo; echo "$1"; read -n 1 -s -r -p "Press any key to close this window."; echo; exit 1; }
if [ ! -x "$py" ]; then
  boot=""
  # Apple's own python3 is too old, so the usual install folders are tried by their full path.
  for version in 3.13 3.12 3.11; do
    for candidate in "/Library/Frameworks/Python.framework/Versions/$version/bin/python3" \
        "/opt/homebrew/bin/python$version" "/usr/local/bin/python$version"; do
      [ -z "$boot" ] && [ -x "$candidate" ] && boot="$candidate"
    done
  done
  [ -z "$boot" ] && stop "Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/macos/ and start again."
  echo "Preparing the job filter. This happens once and takes a minute or two..."
  mkdir -p "$home" && "$boot" -m venv "$home/venv" || stop "The installation did not work."
fi
# Install again when the program changed or this folder is a new copy of it.
if ! cmp -s pyproject.toml "$home/installed.toml" || [ "$(cat "$home/installed_from" 2>/dev/null)" != "$PWD" ]; then
  "$py" -m pip install --quiet --disable-pip-version-check -e . || stop "The installation did not work. The lines above show why."
  cp pyproject.toml "$home/installed.toml"
  printf '%s' "$PWD" > "$home/installed_from"
fi
"$py" -m jobfilter setup
