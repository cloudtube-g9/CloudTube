#!/bin/bash
set -euo pipefail
# Package the committed code and upload it (SPEC DEP-01, OPS-02). If the
# cloudtube-compute stack already takes a ReleaseKey, roll it out to the
# machines too, unless UPLOAD_ONLY=1 (deploy.sh rolls it out itself).
# The last line of stdout is the release key.
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"
cd "$REPO_ROOT"

# DEP-01.3: a release must match a commit, so refuse uncommitted changes.
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  die "commit or discard your changes first; a release is built from HEAD only"
fi

SHA=$(git rev-parse --short HEAD)
KEY="releases/$SHA.tar.gz"
TARBALL=$(mktemp -t "cloudtube-$SHA.XXXXXX")
trap 'rm -f "$TARBALL"' EXIT

# DEP-01.1: exactly these paths, taken from the commit itself, so files that
# are not in git never slip in.
git archive --format=tar.gz -o "$TARBALL" HEAD -- \
  web worker pyproject.toml uv.lock .python-version \
  infra/boot.sh infra/nginx infra/systemd

# DEP-01.2, DEP-01.4
ensure_artifacts_bucket
aws s3 cp --only-show-errors "$TARBALL" "s3://$ARTIFACTS_BUCKET/$KEY"
log "uploaded s3://$ARTIFACTS_BUCKET/$KEY"

# OPS-02.2, 02.3: swap only ReleaseKey and keep every other parameter.
# The week 1 compute stack has no ReleaseKey, so then stop after the upload.
CURRENT=""
if [ -z "${UPLOAD_ONLY:-}" ] && stack_exists cloudtube-compute; then
  CURRENT=$(aws cloudformation describe-stacks --stack-name cloudtube-compute \
    --query "Stacks[0].Parameters[?ParameterKey=='ReleaseKey'].ParameterValue" --output text)
fi
if [ "$CURRENT" = "$KEY" ]; then
  # update-stack refuses a call that changes nothing.
  log "cloudtube-compute already runs $KEY"
elif [ -n "$CURRENT" ]; then
  params=("ParameterKey=ReleaseKey,ParameterValue=$KEY")
  for p in $(aws cloudformation describe-stacks --stack-name cloudtube-compute \
    --query "Stacks[0].Parameters[?ParameterKey!='ReleaseKey'].ParameterKey" --output text); do
    params+=("ParameterKey=$p,UsePreviousValue=true")
  done
  log "rolling $KEY out to cloudtube-compute, one machine at a time"
  aws cloudformation update-stack --stack-name cloudtube-compute \
    --use-previous-template --parameters "${params[@]}" >/dev/null
  aws cloudformation wait stack-update-complete --stack-name cloudtube-compute || true
  status=$(aws cloudformation describe-stacks --stack-name cloudtube-compute \
    --query 'Stacks[0].StackStatus' --output text)
  log "cloudtube-compute: $status"
  if [ "$status" != UPDATE_COMPLETE ]; then
    aws cloudformation describe-stack-events --stack-name cloudtube-compute --max-items 10 \
      --query "StackEvents[?contains(ResourceStatus, 'FAILED')].[LogicalResourceId,ResourceStatusReason]" \
      --output text >&2
    die "the rollout did not complete"
  fi
else
  log "uploaded only; nothing rolled out"
fi

echo "$KEY"
