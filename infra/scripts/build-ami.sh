#!/bin/bash
set -euo pipefail
# Build the cloudtube-base AMI (SPEC AMI-01, AMI-02). Needs the cloudtube-network
# stack. The software install itself is ami-install.sh, run on the builder.
# Progress goes to stderr; the last line of stdout is the new AMI ID.
# shellcheck source-path=SCRIPTDIR source=lib.sh
. "$(dirname "$0")/lib.sh"

BASE_AMI=$(aws ssm get-parameter --query Parameter.Value --output text \
  --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64)
SUBNET=$(stack_output cloudtube-network PublicSubnetA)
[ -n "$SUBNET" ] && [ "$SUBNET" != None ] || die "deploy the cloudtube-network stack first"
NAME="cloudtube-base-$(date -u +%Y%m%d-%H%M)"

# 1. Launch the builder; ami-install.sh runs on it at boot, then it powers off.
log "launching cloudtube-ami-builder from $BASE_AMI"
INSTANCE=$(aws ec2 run-instances --image-id "$BASE_AMI" --instance-type t3.small \
  --subnet-id "$SUBNET" --user-data "file://$(dirname "$0")/ami-install.sh" \
  --metadata-options HttpTokens=required --iam-instance-profile Name=LabInstanceProfile \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=cloudtube-ami-builder},{Key=Project,Value=cloudtube}]" \
  --query 'Instances[0].InstanceId' --output text)
# AMI-02.5: on any exit, success or failure, remove the builder.
trap 'log "terminating $INSTANCE"; aws ec2 terminate-instances --instance-ids "$INSTANCE" >/dev/null' EXIT

# 2. Wait for the install to finish (about 5 minutes), then check how it ended.
log "installing on $INSTANCE, waiting for it to power off"
# instance-stopped gives up on an ID it cannot see yet or on the pending state,
# so first wait for running, which retries both.
aws ec2 wait instance-running --instance-ids "$INSTANCE"
aws ec2 wait instance-stopped --instance-ids "$INSTANCE"
RESULT=$(aws ec2 describe-tags --filters "Name=resource-id,Values=$INSTANCE" "Name=key,Values=AmiBuild" \
  --query 'Tags[0].Value' --output text)
[ "$RESULT" = ok ] || die "install did not succeed (AmiBuild tag: $RESULT)"

# 3. Make the AMI and wait until it can be used.
log "creating image $NAME"
AMI=$(aws ec2 create-image --instance-id "$INSTANCE" --name "$NAME" \
  --tag-specifications "ResourceType=image,Tags=[{Key=Project,Value=cloudtube}]" \
  "ResourceType=snapshot,Tags=[{Key=Project,Value=cloudtube}]" \
  --query ImageId --output text)
aws ec2 wait image-available --image-ids "$AMI"
log "image $NAME is available"
echo "$AMI"
