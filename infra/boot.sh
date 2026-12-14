#!/bin/bash
# Boot flow for Web and Worker machines (SPEC DEP-03, DEP-04). Runs as root
# on every new instance, once the launch template's user data has downloaded
# the release and unpacked it into /opt/cloudtube.
#
# The user data sets these and then runs this file:
#   ROLE                       web or worker (DEP-04.1)
#   RAW_BUCKET HLS_BUCKET VIDEOS_TABLE
#   SPLIT_QUEUE_URL TRANSCODE_QUEUE_URL SPLIT_DLQ_URL TRANSCODE_DLQ_URL
#   COGNITO_USER_POOL_ID COGNITO_CLIENT_ID COGNITO_DOMAIN
#   APP_BASE_URL FLASK_SECRET_KEY
#   CFN_STACK                  stack to signal (DEP-04.8); leave it unset when
#                              trying this by hand, and no signal is sent
set -Eeuo pipefail

LOG=/var/log/cloudtube-boot.log
APP=/opt/cloudtube
export HOME=/root PATH=/usr/local/bin:$PATH
export AWS_REGION=us-east-1

# DEP-04.7: everything below also lands in the log, with times (DEP-04.9).
exec > >(while IFS= read -r line; do echo "$(date -u +%H:%M:%S) $line"; done >>"$LOG") 2>&1
echo "boot start, role=${ROLE:-unset}"

# DEP-04.8: tell CloudFormation whether this machine came up. The Web and
# Worker ASGs are the resources WebAsg and WorkerAsg in compute.yaml.
signal() {
  [ -n "${CFN_STACK:-}" ] || return 0
  /opt/aws/bin/cfn-signal -e "$1" --stack "$CFN_STACK" --region "$AWS_REGION" \
    --resource "$([ "$ROLE" = web ] && echo WebAsg || echo WorkerAsg)" || true
}
trap 'echo "boot FAILED at line $LINENO: $BASH_COMMAND"; signal 1' ERR

case "${ROLE:-}" in
  web | worker) ;;
  *) echo "ROLE must be web or worker"; false ;;
esac

# 1. Environment file (DEP-03). Every value must be present (DEP-03.7).
#    AUTH_DISABLED is never written here (DEP-03.6). The two DLQ URLs and
#    TMP_ROOT are C's proposals P6 and P7: AL2023 mounts /tmp in memory
#    (about 1.9 GB), too small for a 5 GB upload, so scratch files go to disk.
for v in RAW_BUCKET HLS_BUCKET VIDEOS_TABLE SPLIT_QUEUE_URL TRANSCODE_QUEUE_URL \
  SPLIT_DLQ_URL TRANSCODE_DLQ_URL COGNITO_USER_POOL_ID COGNITO_CLIENT_ID \
  COGNITO_DOMAIN APP_BASE_URL FLASK_SECRET_KEY; do
  [ -n "${!v:-}" ] || { echo "missing $v"; false; }
done
install -m 600 -o root -g root /dev/null /etc/cloudtube.env
cat >/etc/cloudtube.env <<EOF
AWS_REGION=$AWS_REGION
RAW_BUCKET=$RAW_BUCKET
HLS_BUCKET=$HLS_BUCKET
VIDEOS_TABLE=$VIDEOS_TABLE
SPLIT_QUEUE_URL=$SPLIT_QUEUE_URL
TRANSCODE_QUEUE_URL=$TRANSCODE_QUEUE_URL
SPLIT_DLQ_URL=$SPLIT_DLQ_URL
TRANSCODE_DLQ_URL=$TRANSCODE_DLQ_URL
COGNITO_USER_POOL_ID=$COGNITO_USER_POOL_ID
COGNITO_CLIENT_ID=$COGNITO_CLIENT_ID
COGNITO_DOMAIN=$COGNITO_DOMAIN
APP_BASE_URL=$APP_BASE_URL
FLASK_SECRET_KEY=$FLASK_SECRET_KEY
CHUNK_SECONDS=${CHUNK_SECONDS:-120}
TMP_ROOT=/var/tmp/cloudtube
EOF
echo "wrote /etc/cloudtube.env"

# 2. The service user (DEP-05.2). It can read /opt/cloudtube but not write it.
id cloudtube >/dev/null 2>&1 ||
  useradd --system --no-create-home --shell /sbin/nologin cloudtube

# 3. Python packages for this role only (DEP-04.4). Python 3.12 is already on
#    the AMI under /opt/uv/python (AMI-01.6), so never download another.
cd "$APP"
UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_PYTHON_DOWNLOADS=never \
  uv sync --frozen --no-default-groups --group "$ROLE"
echo "installed the $ROLE packages"

# 4. Services (DEP-05.1).
install -m 644 "$APP"/infra/systemd/cloudtube-*.service /etc/systemd/system/
systemctl daemon-reload

if [ "$ROLE" = web ]; then
  # DEP-04.5, NGX-05. Replace the AL2023 nginx.conf: its built-in server
  # would also claim port 80. This one only sets the basics and loads
  # conf.d, where our server lives.
  cat >/etc/nginx/nginx.conf <<'EOF'
user nginx;
worker_processes auto;
pid /run/nginx.pid;
error_log /var/log/nginx/error.log;
events { worker_connections 1024; }
http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    types_hash_max_size 4096;
    sendfile on;
    access_log /var/log/nginx/access.log;
    include /etc/nginx/conf.d/*.conf;
}
EOF
  # NGX-03.1: the platform cache is 5 GB of the 20 GB disk (to be confirmed).
  # shellcheck disable=SC2016 # the single quotes are meant: envsubst reads the names
  HLS_BUCKET=$HLS_BUCKET AWS_REGION=$AWS_REGION CACHE_MAX_SIZE=5g \
    envsubst '${HLS_BUCKET} ${AWS_REGION} ${CACHE_MAX_SIZE}' \
    <"$APP"/infra/nginx/cloudtube.template.conf >/etc/nginx/conf.d/cloudtube.conf
  install -d -o nginx -g nginx /var/cache/nginx/hls
  nginx -t
  systemctl enable --now cloudtube-web nginx

  # Only report success once the health check path answers through nginx,
  # the same way the ALB will ask.
  for _ in $(seq 30); do
    curl -fs -o /dev/null http://127.0.0.1/healthz && break
    sleep 2
  done
  curl -fs -o /dev/null http://127.0.0.1/healthz
else
  # DEP-04.6: the worker only. nginx stays disabled, as on the AMI.
  install -d -o cloudtube -g cloudtube /var/tmp/cloudtube
  systemctl enable --now cloudtube-worker
  sleep 5
  systemctl is-active --quiet cloudtube-worker
fi

echo "boot done"
signal 0
