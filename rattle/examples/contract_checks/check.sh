#!/bin/bash
# SPDX-License-Identifier: Apache-2.0

# The logic_test rule supplies the compiler, a scratch path and the Linux logic.
set -euo pipefail
here=$(dirname "$0")
mkdir -p "$1"
work=$(mktemp -d "$1/contracts.XXXXXXXX")
shift
logic=(--logic-hashes "$LOGIC_HASHES")
while (( $# )); do
  logic+=(--logic "$1=$2")
  shift 2
done

common=(--crate-name app --threads 2 "${logic[@]}")
"$RATTLE" logic "${common[@]}" --output "$work/checked"
common+=(--checked-logic "$work/checked")

# Each case gets fresh outputs. Only the checked, unchanged logic is shared.
check_program() {
  local name=$1 expected=$2 dir="$work/$1" source="$here/$1.rt" status=0
  mkdir "$dir"
  "$RATTLE" contracts "${common[@]}" --output "$dir/app.contracts" "$source"
  "$RATTLE" theorem "${common[@]}" --output "$dir/app.theorem" \
    --contracts "$dir/app.contracts" --antt "Lib.antt=$here/Lib.antt" "$source" \
    2>"$dir/theorem.log" || status=$?
  cat "$dir/theorem.log" >&2

  if [[ $expected == reject ]]; then
    # A parse error, crash or unrelated refusal must fail this test.
    if [[ $status != 1 || -e "$dir/app.theorem" ]]; then
      echo "$name: expected exit 1 and no theorem, got exit $status" >&2
      exit 1
    fi
    grep -Fq 'error: `main` has goals' "$dir/theorem.log"
    grep -Eq '^ +goal returns, line [0-9]+ : ⟦result ≡ 7⟧ where result = 8$' "$dir/theorem.log"
    grep -Fxq 'found 1 error' "$dir/theorem.log"
    echo "$name: rejected the incorrect return value"
    return
  fi

  if [[ $status != 0 || ! -s "$dir/app.theorem" ]]; then
    echo "$name: expected a theorem, got exit $status" >&2
    exit 1
  fi
  "$RATTLE" typing "${common[@]}" --output "$dir/app.typing" "$dir/app.theorem"
  "$RATTLE" verdict "${common[@]}" --no-fallback --output "$dir/app.verdict" "$dir/app.typing"
  if [[ ! -x "$dir/app.verdict" || -e "$dir/app.verdict.axioms" ]]; then
    echo "$name: expected an executable with no additional axioms" >&2
    exit 1
  fi
  timeout 10 "$dir/app.verdict" </dev/null || status=$?
  if [[ $status != "$expected" ]]; then
    echo "$name: expected exit $expected, got $status" >&2
    exit 1
  fi
  echo "$name: verified and returned $status"
}

check_program seven 7
check_program eight reject
check_program debit 70
