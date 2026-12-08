#!/usr/bin/env bash
# Edit the SDK path below once, then run ./start_linux.sh
cd "$(dirname "$0")"
python3 -m odk20 --sdk "$HOME/ASI_Camera_SDK/lib/x64/libASICamera2.so" "$@"
