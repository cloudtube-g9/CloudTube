#!/bin/bash
set -euo pipefail
# Delete the whole platform (SPEC OPS-03). Videos in the raw and hls buckets
# are deleted too, and so is the certificate. With --all, also the artifacts
# bucket and the cloudtube-base-* images, leaving the account empty.
# Usage: infra/scripts/teardown.sh [--all]
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"

ALL=0
case "${1:-}" in
  "") ;;
  --all) ALL=1 ;;
  *) die "usage: $0 [--all]" ;;
esac

# ---------- OPS-03.1: confirm the account ----------
echo "This deletes every cloudtube stack and all uploaded videos in account $ACCOUNT_ID." >&2
[ "$ALL" -eq 1 ] && echo "--all: the artifacts bucket, its releases and the cloudtube-base-* images go too." >&2
read -r -p "Type the account ID to continue: " answer
[ "$answer" = "$ACCOUNT_ID" ] || die "account ID does not match; nothing was deleted"

empty_bucket() {
  if aws s3api head-bucket --bucket "$1" >/dev/null 2>&1; then
    log "emptying $1"
    aws s3 rm --only-show-errors --recursive "s3://$1"
  fi
}

delete_stack() {
  stack_exists "$1" || return 0
  log "deleting $1"
  aws cloudformation delete-stack --stack-name "$1"
  aws cloudformation wait stack-delete-complete --stack-name "$1" \
    || die "$1 did not delete; see its Events in the CloudFormation console"
}

# ---------- OPS-03.2, 03.3: reverse order of the imports ----------
# Compute goes first, so no Worker is left to write into hls after it is
# emptied. A stack cannot delete a bucket that still has objects.
delete_stack cloudtube-monitoring
delete_stack cloudtube-compute
empty_bucket "cloudtube-raw-$ACCOUNT_ID"
empty_bucket "cloudtube-hls-$ACCOUNT_ID"
delete_stack cloudtube-data
delete_stack cloudtube-network

# ---------- OPS-03.4: the certificate names the old ALB, so it is useless now ----------
for arn in $(aws acm list-certificates --query 'CertificateSummaryList[].CertificateArn' --output text); do
  if aws acm list-tags-for-certificate --certificate-arn "$arn" \
    --query "Tags[?Key=='Project'].Value" --output text | grep -qx cloudtube; then
    log "deleting certificate $arn"
    aws acm delete-certificate --certificate-arn "$arn"
  fi
done

# ---------- OPS-03.4: --all also drops the releases and the images ----------
if [ "$ALL" -eq 1 ]; then
  if aws s3api head-bucket --bucket "$ARTIFACTS_BUCKET" >/dev/null 2>&1; then
    log "deleting $ARTIFACTS_BUCKET"
    # rb --force empties the bucket first; S3 refuses to delete a full one.
    aws s3 rb --force "s3://$ARTIFACTS_BUCKET" >/dev/null
  fi
  # An image keeps billing through its snapshot, so delete both.
  for ami in $(aws ec2 describe-images --owners self --filters 'Name=name,Values=cloudtube-base-*' \
    --query 'Images[].ImageId' --output text); do
    snaps=$(aws ec2 describe-images --image-ids "$ami" \
      --query 'Images[0].BlockDeviceMappings[].Ebs.SnapshotId' --output text)
    log "deleting image $ami"
    aws ec2 deregister-image --image-id "$ami" >/dev/null
    for snap in $snaps; do
      aws ec2 delete-snapshot --snapshot-id "$snap"
    done
  done
fi

log "done"
