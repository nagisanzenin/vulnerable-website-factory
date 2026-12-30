#!/bin/sh
# On the workstation: a bundle of one committed version. Contains code and docs only, no data or keys.
set -eu
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "commit first: the bundle is built from HEAD" >&2; exit 1; }
version="$(git rev-parse --short=12 HEAD)"
stage="$(mktemp -d)"; trap 'rm -rf "$stage"' EXIT
name="factory-orchestrator-$version"
mkdir -p "$stage/$name" dist
git archive HEAD orch catalogue deploy docs | tar -C "$stage/$name" -xf -
echo "$version" > "$stage/$name/VERSION"
(cd "$stage/$name" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
chmod +x "$stage/$name"/deploy/*.sh
tar -C "$stage" --owner=0 --group=0 -czf "dist/$name.tar.gz" "$name"
(cd dist && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256")
echo "dist/$name.tar.gz"
