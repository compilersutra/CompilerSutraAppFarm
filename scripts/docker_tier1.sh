#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run tier-1 CI subset inside Docker with runner=docker tagging (paper T5).
# Never merge these results with host T1 tables.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DISTRO="${1:-ubuntu}"
TOOLCHAIN="${2:-clang}"
FLAGS="${3:-baseline}"
IMAGE="csfarm/${DISTRO}-clang:local"
REPORT_HOST="${ROOT}/results/batch/tier1-docker-${TOOLCHAIN}-${FLAGS}.json"
REPORT_CT="/farm/results/batch/tier1-docker-${TOOLCHAIN}-${FLAGS}.json"

cd "$ROOT"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  ./scripts/docker_matrix.sh build "$DISTRO"
fi

mkdir -p results/batch
# Bypass default csfarm entrypoint; still mark /farm safe for git (host UID mounts).
docker run --rm \
  --entrypoint bash \
  -v "$ROOT:/farm:rw" \
  -w /farm \
  "$IMAGE" \
  -lc "git config --global --add safe.directory '*' && \
       python3 scripts/batch_run.py --tier1 --ci \
         --toolchain '$TOOLCHAIN' --flags '$FLAGS' --skip-perf \
         --runner docker \
         --report '$REPORT_CT'"

echo "Docker report: $REPORT_HOST"
echo "Aggregate: python3 scripts/paper_eval.py --include-sanitize --docker-report $REPORT_HOST"
