#!/usr/bin/env bash
# Build and package the x86_64 images consumed by the sandbox launch template.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 || ( $# == 2 && ! $2 =~ ^[a-f0-9]{40}$ ) ]]; then
  echo 'Usage: bash infra/aws-academy/package-release.sh NEW_OUTPUT_DIRECTORY [GIT_COMMIT]' >&2
  exit 2
fi
output=$1
commit=${2:-}
mkdir -- "$output"
output=$(cd -- "$output" && pwd)
root=$(cd -- "$(dirname -- "$0")/../.." && pwd)

staging="build-$RANDOM-$RANDOM-$$"
api_image=yeonieum-sandbox-api
web_image=yeonieum-sandbox-web
trap 'docker image rm "$api_image:$staging" "$web_image:$staging" >/dev/null 2>&1 || true' EXIT

docker build --platform linux/amd64 --provenance=false --tag "$api_image:$staging" "$root/apps/api"
docker build --platform linux/amd64 --provenance=false --target sandbox --tag "$web_image:$staging" "$root/apps/web"
MSYS2_ARG_CONV_EXCL=/etc/caddy/Caddyfile docker run --rm -e YEONIEUM_PUBLIC_HOST=sandbox.example "$web_image:$staging" \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile

installer="$root/infra/aws-academy/deploy.sh"
installer_digest=$(sha256sum < "$installer" | cut -d ' ' -f 1)
release_id=$commit
if [[ -z $release_id ]]; then
  image_ids=$(docker image inspect --format '{{.Id}}' "$api_image:$staging" "$web_image:$staging")
  release_id=$(printf '%s\n%s\n' "$image_ids" "$installer_digest" | sha256sum | cut -d ' ' -f 1)
fi
printf '%s\n' "$release_id" > "$output/release.id"
docker tag "$api_image:$staging" "$api_image:$release_id"
docker tag "$web_image:$staging" "$web_image:$release_id"
docker save "$api_image:$release_id" "$web_image:$release_id" | gzip -1 > "$output/images.tar.gz"
images_digest=$(sha256sum < "$output/images.tar.gz" | cut -d ' ' -f 1)
mv -- "$output/images.tar.gz" "$output/images-$images_digest.tar.gz"
cp -- "$installer" "$output/deploy-$installer_digest.sh"
(
  cd -- "$output"
  printf '%s  %s\n' "$images_digest" "images-$images_digest.tar.gz" "$installer_digest" "deploy-$installer_digest.sh"
  sha256sum release.id
) > "$output/SHA256SUMS"
printf 'Packaged release %s in %s\n' "$release_id" "$output"
