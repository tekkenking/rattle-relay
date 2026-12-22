#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# logic_test supplies RATTLE, LOGIC_HASHES, scratch space and library pairs.
set -euo pipefail
exec python3 "$(dirname "$0")/report.py" "$@"
