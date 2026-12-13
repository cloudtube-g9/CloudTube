#!/bin/bash
set -euo pipefail
# Write the repo-root .env from the cloudtube-data stack outputs (SPEC OPS-04),
# so B and C can run web/ and worker/ on a laptop against the cloud resources.
# Usage: infra/scripts/env-local.sh [--force]
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"

FORCE=0
case "${1:-}" in
  "") ;;
  --force) FORCE=1 ;;
  *) die "usage: $0 [--force]" ;;
esac

ENV_FILE="$REPO_ROOT/.env"
# OPS-04.5: never overwrite without --force.
if [ -e "$ENV_FILE" ] && [ "$FORCE" -eq 0 ]; then
  die "$ENV_FILE already exists; rerun with --force to replace it"
fi

stack_exists cloudtube-data || die "deploy the cloudtube-data stack first"

# Read one output and refuse an empty one, so no line of .env ends in '='.
need() {
  local value
  value=$(stack_output cloudtube-data "$1")
  [ -n "$value" ] && [ "$value" != None ] || die "cloudtube-data has no output $1"
  echo "$value"
}

RAW_BUCKET=$(need RawBucketName)
HLS_BUCKET=$(need HlsBucketName)
VIDEOS_TABLE=$(need VideosTableName)
SPLIT_QUEUE_URL=$(need SplitQueueUrl)
TRANSCODE_QUEUE_URL=$(need TranscodeQueueUrl)
COGNITO_USER_POOL_ID=$(need UserPoolId)
COGNITO_CLIENT_ID=$(need UserPoolClientId)
COGNITO_DOMAIN=$(need CognitoDomain)
SPLIT_DLQ_URL=$(need SplitDlqUrl)
TRANSCODE_DLQ_URL=$(need TranscodeDlqUrl)
# OPS-04.4: a key for this laptop only, never the cloud one.
FLASK_SECRET_KEY=$(openssl rand -hex 32)

# Write to a temp file, then move it into place, so a failure halfway never
# leaves a half-written .env behind. umask keeps it readable by you only.
umask 077
TMP=$(mktemp "$ENV_FILE.XXXXXX")
trap 'rm -f "$TMP"' EXIT
cat >"$TMP" <<EOF
# Written by infra/scripts/env-local.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ) for account $ACCOUNT_ID.
# Variables follow docs/contracts.md section 7. Rerun with --force after redeploying.
AWS_REGION=$AWS_REGION
RAW_BUCKET=$RAW_BUCKET
HLS_BUCKET=$HLS_BUCKET
VIDEOS_TABLE=$VIDEOS_TABLE
SPLIT_QUEUE_URL=$SPLIT_QUEUE_URL
TRANSCODE_QUEUE_URL=$TRANSCODE_QUEUE_URL
COGNITO_USER_POOL_ID=$COGNITO_USER_POOL_ID
COGNITO_CLIENT_ID=$COGNITO_CLIENT_ID
COGNITO_DOMAIN=$COGNITO_DOMAIN
APP_BASE_URL=http://localhost:8000
FLASK_SECRET_KEY=$FLASK_SECRET_KEY
CHUNK_SECONDS=120
AUTH_DISABLED=1
# Proposal P6 (worker/docs/contract-proposals.md): the worker's DLQ sweeper.
SPLIT_DLQ_URL=$SPLIT_DLQ_URL
TRANSCODE_DLQ_URL=$TRANSCODE_DLQ_URL
EOF
mv "$TMP" "$ENV_FILE"
trap - EXIT
log "wrote $ENV_FILE"
