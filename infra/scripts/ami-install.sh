#!/bin/bash
# Runs on the AMI builder as user data, not on your machine (SPEC AMI-01).
# It reports how it ended in the AmiBuild tag on its own instance, which
# build-ami.sh reads once the machine has powered off. The full log stays in
# /var/log/cloud-init-output.log.
set -Eeuo pipefail
export HOME=/root PATH=/usr/local/bin:$PATH
report() {
  local token id region
  token=$(curl -sX PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
  id=$(curl -s -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/instance-id)
  region=$(curl -s -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/placement/region)
  aws ec2 create-tags --region "$region" --resources "$id" --tags "Key=AmiBuild,Value=${1:0:250}" || true
}
trap 'report "failed at line $LINENO: $BASH_COMMAND"; poweroff' ERR

# nginx is started by boot.sh only on Web machines (AMI-01.4); gettext gives envsubst
dnf install -y nginx aws-cfn-bootstrap gettext tar xz
systemctl disable nginx

# ffmpeg and ffprobe, static build (AMI-01.2, AMI-01.3)
curl -fsSL https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz -o /tmp/ffmpeg.tar.xz
mkdir /tmp/ffmpeg
tar -xJf /tmp/ffmpeg.tar.xz -C /tmp/ffmpeg --strip-components 1
install -m 755 /tmp/ffmpeg/ffmpeg /tmp/ffmpeg/ffprobe /usr/local/bin/
rm -rf /tmp/ffmpeg /tmp/ffmpeg.tar.xz

# uv, and Python 3.12 where the cloudtube user can read it (AMI-01.5, AMI-01.6)
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
export UV_PYTHON_INSTALL_DIR=/opt/uv/python
echo 'export UV_PYTHON_INSTALL_DIR=/opt/uv/python' >/etc/profile.d/uv.sh
uv python install 3.12

# Version checks (AMI-02.3): any failure trips the ERR trap above
ffmpeg -version | head -1 | grep -qE '^ffmpeg version ([6-9]|[1-9][0-9])'
[ "$(ffprobe -version | head -1 | cut -d' ' -f3)" = "$(ffmpeg -version | head -1 | cut -d' ' -f3)" ]
nginx -v
[ "$(systemctl is-enabled nginx || true)" = disabled ]
uv python find 3.12
/opt/aws/bin/cfn-signal --help >/dev/null

report ok
poweroff
