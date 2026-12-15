#!/usr/bin/env bash
# Run on a sandbox EC2 instance after its runtime configuration is ready.
set -euo pipefail

if [[ $# != 3 || $EUID != 0 ]]; then
  echo 'Usage (root): deploy.sh s3://release-bucket/releases/RELEASE_ID RELEASE_ID IMAGES_SHA256' >&2
  exit 2
fi
release_uri=$1
release_id=$2
digest=$3
if [[ ! $release_id =~ ^([a-f0-9]{40}|[a-f0-9]{64})$ || ! $digest =~ ^[a-f0-9]{64}$ ||
      ! $release_uri =~ ^s3://[a-z0-9.-]+/releases/[a-f0-9]+$ ||
      ${release_uri##*/} != "$release_id" ]]; then
  echo 'Use the exact release ID and image checksum from the package.' >&2
  exit 2
fi

configuration=/etc/yeonieum/sandbox.env
password=/etc/yeonieum/rds-password
if [[ ! -f $configuration || ! -s $password || $(stat -c '%u:%a' "$password") != 10001:400 ]]; then
  echo 'Configure sandbox.env and the app password file (owner 10001, mode 0400) first.' >&2
  exit 2
fi
# C-45: the SMTP password for school-mail sign-up is optional; without it that sign-up stays off.
smtp_password=/etc/yeonieum/smtp-password
smtp_mount=()
if [[ -e $smtp_password ]]; then
  if [[ ! -s $smtp_password || $(stat -c '%u:%a' "$smtp_password") != 10001:400 ]]; then
    echo 'The SMTP password file must be non-empty, owner 10001, mode 0400.' >&2
    exit 2
  fi
  smtp_mount=(--mount "type=bind,src=$smtp_password,dst=/run/secrets/smtp-password,readonly")
fi
# C-43: the school LLM key is optional; without it AI summaries fall back to text excerpts.
ai_key=/etc/yeonieum/ai-api-key
ai_mount=()
if [[ -e $ai_key ]]; then
  if [[ ! -s $ai_key || $(stat -c '%u:%a' "$ai_key") != 10001:400 ]]; then
    echo 'The AI API key file must be non-empty, owner 10001, mode 0400.' >&2
    exit 2
  fi
  ai_mount=(--mount "type=bind,src=$ai_key,dst=/run/secrets/ai-api-key,readonly")
fi
origin=$(sed -n 's/^YEONIEUM_PUBLIC_ORIGIN=//p' "$configuration")
region=$(sed -n 's/^AWS_REGION=//p' "$configuration")
if [[ ! $origin =~ ^https://[a-z0-9.-]+$ || ! $region =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]]; then
  echo 'Set the HTTPS public origin and the assigned lab region in sandbox.env.' >&2
  exit 2
fi

state=/var/lib/yeonieum-deploy
install -d -m 0700 "$state"
exec 9>"$state/deploy.lock"
flock -n 9
work=$(mktemp -d "$state/download.XXXXXXXX")
trap 'rm -f -- "$work/images.tar.gz"; rmdir -- "$work"' EXIT

aws s3 cp "$release_uri/images-$digest.tar.gz" "$work/images.tar.gz" --region "$region" --only-show-errors
printf '%s  %s\n' "$digest" "$work/images.tar.gz" | sha256sum --check --status

api_name=yeonieum-sandbox-api
web_name=yeonieum-sandbox-web
network=yeonieum-sandbox
previous_api=$(docker container inspect --format '{{.Image}}' "$api_name" 2>/dev/null || true)
previous_web=$(docker container inspect --format '{{.Image}}' "$web_name" 2>/dev/null || true)
docker load --input "$work/images.tar.gz"
api_image=$(docker image inspect --format '{{.Id}}' "$api_name:$release_id")
web_image=$(docker image inspect --format '{{.Id}}' "$web_name:$release_id")
docker network inspect "$network" >/dev/null 2>&1 || docker network create "$network" >/dev/null

remove_containers() {
  local name
  for name in "$web_name" "$api_name"; do
    if docker container inspect "$name" >/dev/null 2>&1; then
      docker container rm -f "$name" >/dev/null || return 1
    fi
  done
}

start_release() {
  local api_image_id=$1 web_image_id=$2 elapsed
  remove_containers || return 1
  docker run --detach --pull=never --name "$api_name" --restart unless-stopped --log-driver local \
    --network "$network" --env-file "$configuration" --env YEONIEUM_MODE=sandbox \
    --mount "type=bind,src=$password,dst=/run/secrets/rds-password,readonly" \
    "${smtp_mount[@]}" \
    "${ai_mount[@]}" \
    "$api_image_id" >/dev/null || return 1
  docker run --detach --pull=never --name "$web_name" --restart unless-stopped --log-driver local \
    --network "$network" --publish 8080:8080 --env "YEONIEUM_PUBLIC_HOST=${origin#https://}" \
    "$web_image_id" >/dev/null || return 1
  for ((elapsed=0; elapsed<90; elapsed+=3)); do
    if curl --fail --silent --max-time 3 http://127.0.0.1:8080/api/health \
      | python3 -c 'import json, sys; d = json.load(sys.stdin); sys.exit(d != {"status": "ok", "mode": "sandbox", "database": "postgresql"})' 2>/dev/null \
      && curl --fail --silent --max-time 3 http://127.0.0.1:8080/ >/dev/null; then
      return 0
    fi
    sleep 3
  done
  return 1
}

if start_release "$api_image" "$web_image"; then
  printf '%s\n' "$release_id" > "$state/current-release"
  echo "Deployed $release_id"
else
  echo 'Release did not pass the local health checks.' >&2
  if [[ $previous_api == sha256:* && $previous_web == sha256:* ]]; then
    if start_release "$previous_api" "$previous_web"; then
      echo 'Previous containers restored.' >&2
    else
      echo 'Rollback also failed. Check the service logs on EC2.' >&2
    fi
  else
    remove_containers
  fi
  exit 1
fi
