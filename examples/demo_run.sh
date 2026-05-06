#!/usr/bin/env bash
# Pinion demo runner — one-line reproducible demo.
#
# Behavior:
#   - If ANTHROPIC_API_KEY is set AND PINION_LLM_PROVIDER is anthropic
#     (or unset), run the real CLI against examples/demo_legacy.slugify.
#   - Otherwise, run the in-process mock-LLM demo (no network) and execute
#     the synthesized pytest file.
#
# Exit code 0 means the demo's emitted pytest file passed.

set -euo pipefail

cd "$(dirname "$0")/.."

PROVIDER="${PINION_LLM_PROVIDER:-anthropic}"

echo "[demo] provider=${PROVIDER}"

if [ "${PROVIDER}" = "anthropic" ] && [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "[demo] ANTHROPIC_API_KEY not set -> falling back to mock-LLM demo."
  exec python3 examples/demo_with_mock.py
fi

if [ "${PROVIDER}" = "openai" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "[demo] OPENAI_API_KEY not set -> falling back to mock-LLM demo."
  exec python3 examples/demo_with_mock.py
fi

if [ "${PROVIDER}" = "gemini" ] && \
   [ -z "${GEMINI_API_KEY:-}" ] && [ -z "${GOOGLE_API_KEY:-}" ]; then
  echo "[demo] GEMINI_API_KEY/GOOGLE_API_KEY not set -> falling back to mock-LLM demo."
  exec python3 examples/demo_with_mock.py
fi

if [ "${PROVIDER}" = "enterprise-gateway" ] && \
   { [ -z "${PINION_GATEWAY_URL:-}" ] || [ -z "${PINION_GATEWAY_API_KEY:-}" ]; }; then
  echo "[demo] enterprise-gateway env not complete -> mock-LLM demo."
  exec python3 examples/demo_with_mock.py
fi

OUT="examples/test_slugify_pinned.py"
echo "[demo] running real LLM characterize on examples/demo_legacy.py::slugify"
python3 -m pinion characterize examples/demo_legacy.py \
  --function slugify \
  --out "${OUT}" \
  --max-cases 8 \
  --coverage-threshold 0.6 \
  --max-rounds 2

echo "[demo] running emitted pytest..."
python3 -m pytest "${OUT}" -v --no-header -p no:cacheprovider
echo "[demo] OK"
