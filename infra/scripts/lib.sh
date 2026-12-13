#!/bin/bash
# Shared setup for the infra scripts (SPEC OPS-00). Source it, do not run it.
set -euo pipefail

# OPS-00.4: always us-east-1, whatever the local AWS config says.
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
export AWS_PAGER=""

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
export REPO_ROOT

log() { echo "[$(date +%H:%M:%S)] $*" >&2; }
die() { log "ERROR: $*"; exit 1; }

# OPS-00.3
if ! ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>/dev/null); then
  die "AWS credentials are missing or expired. Start the Learner Lab, open AWS Details, and paste the new values into ~/.aws/credentials."
fi
# After a Lab session ends, sts still answers but everything else is denied
# (voc-cancel-cred), so also try one ordinary read.
aws ec2 describe-availability-zones --zone-names us-east-1a >/dev/null 2>&1 \
  || die "the Learner Lab session has ended. Press Start Lab, then paste the new credentials into ~/.aws/credentials."
export ACCOUNT_ID
export ARTIFACTS_BUCKET="cloudtube-artifacts-${ACCOUNT_ID}"

stack_output() { # stack key
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

stack_exists() {
  aws cloudformation describe-stacks --stack-name "$1" >/dev/null 2>&1
}

# S3-01: the bucket for templates and releases lives outside the stacks, so
# deleting a stack never takes the release files with it. Safe to repeat.
ensure_artifacts_bucket() {
  aws s3api head-bucket --bucket "$ARTIFACTS_BUCKET" >/dev/null 2>&1 && return 0
  log "creating $ARTIFACTS_BUCKET"
  aws s3api create-bucket --bucket "$ARTIFACTS_BUCKET" >/dev/null
  aws s3api put-public-access-block --bucket "$ARTIFACTS_BUCKET" \
    --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-tagging --bucket "$ARTIFACTS_BUCKET" \
    --tagging 'TagSet=[{Key=Project,Value=cloudtube}]'
}
