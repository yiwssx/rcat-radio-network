#!/usr/bin/env bash
# Signing-only regression guard; never used in the listener runtime.
set -euo pipefail
sha="${1:?missing source SHA}"
parent="${2:?missing reviewed parent SHA}"
[[ "$sha" =~ ^[0-9a-f]{40}$ && "$parent" =~ ^[0-9a-f]{40}$ ]]
[[ "$(git --no-replace-objects rev-parse --is-shallow-repository)" == false ]] || {
  echo 'Radio Stage provenance requires a complete Git checkout (fetch-depth: 0)' >&2
  exit 1
}
[[ "$(git --no-replace-objects rev-parse HEAD)" == "$sha" ]]
[[ "$(git --no-replace-objects rev-list --parents -n 1 "$sha")" == "$sha $parent" ]] || {
  echo 'Radio Stage provenance: HEAD does not have the reviewed sole parent' >&2
  exit 1
}
echo 'RADIO_SIGNER_HISTORY=PASS'
