#!/bin/bash
set -euo pipefail
# Build the whole platform, or bring it up to date after a commit (SPEC
# OPS-01, OPS-02): templates, code and all. Safe to rerun: a stack with no
# changes is left alone.
# Usage: infra/scripts/deploy.sh [AmiId] [ReleaseKey]
#   Defaults: the newest cloudtube-base-* image and the release of HEAD.
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"
cd "$REPO_ROOT"

AMI_ID=${1:-}
RELEASE_KEY=${2:-}
TEMPLATES=infra/templates

# DEP-01.3: what runs must match a commit, templates included.
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  die "commit or discard your changes first; deploy.sh deploys HEAD only"
fi

# deploy_stack name template-path [Key=Value ...]
# Parameters not given keep their old value on an existing stack.
deploy_stack() {
  local name=$1 template=$2
  shift 2
  log "deploying $name"
  local args=(--stack-name "$name" --template-file "$template"
    --tags Project=cloudtube --no-fail-on-empty-changeset)
  [ $# -gt 0 ] && args+=(--parameter-overrides "$@")
  aws cloudformation deploy "${args[@]}" >/dev/null
}

# A stack whose first create failed sits in ROLLBACK_COMPLETE and cannot be
# updated, only deleted.
clear_failed_create() {
  local status
  status=$(aws cloudformation describe-stacks --stack-name "$1" \
    --query 'Stacks[0].StackStatus' --output text 2>/dev/null) || return 0
  if [ "$status" = ROLLBACK_COMPLETE ]; then
    log "$1 is ROLLBACK_COMPLETE from an earlier failed create; deleting it"
    aws cloudformation delete-stack --stack-name "$1"
    aws cloudformation wait stack-delete-complete --stack-name "$1"
  fi
}

show_failures() {
  aws cloudformation describe-stack-events --stack-name "$1" --max-items 30 \
    --query "StackEvents[?contains(ResourceStatus, 'FAILED')].[LogicalResourceId,ResourceStatusReason]" \
    --output text >&2 || true
}

# ---------- OPS-01.1: artifacts bucket ----------
ensure_artifacts_bucket

# ---------- OPS-01.9: ASG service-linked role ----------
# In a new account the first ASG fails if this role was only just created
# (IAM takes a while to replicate). Make it now, minutes before compute.
aws iam get-role --role-name AWSServiceRoleForAutoScaling >/dev/null 2>&1 \
  || aws iam create-service-linked-role --aws-service-name autoscaling.amazonaws.com >/dev/null

# ---------- OPS-01.3: network ----------
# Home IPs change, so each deploy lets SSH in from wherever it runs.
clear_failed_create cloudtube-network
MY_IP=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
log "Bastion SSH allowed from $MY_IP/32"
deploy_stack cloudtube-network $TEMPLATES/network.yaml "AdminCidr=$MY_IP/32"

# ---------- OPS-01.4: self-signed certificate for the ALB name ----------
ALB_DNS=$(stack_output cloudtube-network AlbDnsName)
CERT_ARN=$(aws acm list-certificates \
  --query "CertificateSummaryList[?DomainName=='$ALB_DNS'] | [0].CertificateArn" --output text)
if [ "$CERT_ARN" = None ] || [ -z "$CERT_ARN" ]; then
  log "importing a self-signed certificate for $ALB_DNS"
  CERT_DIR=$(mktemp -d)
  trap 'rm -rf "$CERT_DIR"' EXIT
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
    -keyout "$CERT_DIR/key.pem" -out "$CERT_DIR/cert.pem" \
    -subj "/CN=$ALB_DNS" -addext "subjectAltName=DNS:$ALB_DNS" 2>/dev/null
  CERT_ARN=$(aws acm import-certificate \
    --certificate "fileb://$CERT_DIR/cert.pem" --private-key "fileb://$CERT_DIR/key.pem" \
    --tags Key=Project,Value=cloudtube --query CertificateArn --output text)
  rm -rf "$CERT_DIR"
fi

# ---------- OPS-01.5: data ----------
clear_failed_create cloudtube-data
deploy_stack cloudtube-data $TEMPLATES/data.yaml

# ---------- OPS-01.7: which image and release ----------
if [ -z "$AMI_ID" ]; then
  AMI_ID=$(aws ec2 describe-images --owners self --filters 'Name=name,Values=cloudtube-base-*' \
    --query 'sort_by(Images, &Name)[-1].ImageId' --output text)
  if [ "$AMI_ID" = None ]; then
    # A new account has no image yet. build-ami.sh needs the network stack,
    # which exists by now.
    log "no cloudtube-base-* image yet; building one"
    AMI_ID=$("$REPO_ROOT/infra/scripts/build-ami.sh" | tail -n 1)
  fi
fi
if [ -z "$RELEASE_KEY" ]; then
  # DEP-01: package HEAD once; a commit already uploaded is reused.
  SHA=$(git rev-parse --short HEAD)
  RELEASE_KEY="releases/$SHA.tar.gz"
  if ! aws s3api head-object --bucket "$ARTIFACTS_BUCKET" --key "$RELEASE_KEY" >/dev/null 2>&1; then
    TARBALL=$(mktemp -t "cloudtube-$SHA.XXXXXX")
    git archive --format=tar.gz -o "$TARBALL" HEAD -- \
      web worker pyproject.toml uv.lock .python-version \
      infra/boot.sh infra/nginx infra/systemd
    aws s3 cp --only-show-errors "$TARBALL" "s3://$ARTIFACTS_BUCKET/$RELEASE_KEY"
    rm -f "$TARBALL"
    log "uploaded $RELEASE_KEY"
  fi
fi
log "image $AMI_ID, release $RELEASE_KEY"

# ---------- OPS-01.6, 01.9: compute ----------
clear_failed_create cloudtube-compute
COMPUTE_PARAMS=("AmiId=$AMI_ID" "ReleaseKey=$RELEASE_KEY" "CertificateArn=$CERT_ARN")
# DEP-06: make the Flask key once; later deploys keep the old value because
# the parameter is left out. Never print it.
if ! stack_exists cloudtube-compute; then
  COMPUTE_PARAMS+=("FlaskSecretKey=$(openssl rand -hex 32)")
fi
# DEP-03.5: CHUNK_SECONDS=30 deploy.sh for a demo. Left out, the stack keeps
# its current value (120 on a new stack).
if [ -n "${CHUNK_SECONDS:-}" ]; then
  COMPUTE_PARAMS+=("ChunkSeconds=$CHUNK_SECONDS")
fi

deploy_stack cloudtube-compute $TEMPLATES/compute.yaml "${COMPUTE_PARAMS[@]}" \
  || { show_failures cloudtube-compute; die "cloudtube-compute failed"; }

# ---------- OPS-01.11: C's dashboard and alarms ----------
# Its own stack, after compute: it only names the queues and the Worker ASG.
deploy_stack cloudtube-monitoring worker/deploy/monitoring.yaml \
  || { show_failures cloudtube-monitoring; die "cloudtube-monitoring failed"; }

log "done: https://$ALB_DNS/ (self-signed certificate, so the browser warns once)"
