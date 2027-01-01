#!/usr/bin/env bash
# GitHub's Ubuntu image may omit Poppler. Missing PDF support only affects OMB.
set -eu
if ! command -v pdftotext >/dev/null; then
  if ! timeout 60s sudo bash -c 'apt-get -qq update && apt-get -qq install -y --no-install-recommends poppler-utils'; then
    echo "::warning::OMB PDF support unavailable. Continuing with other calendar sources."
  fi
fi
