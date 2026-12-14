#!/usr/bin/env bash
# Builds the release files that install.sh downloads:
#   dist/mivb-smdr.tar.gz         (docker folder + CHANGELOG, top folder "mivb-smdr")
#   dist/mivb-smdr.tar.gz.sha256
# Attach both to a GitHub release named v<VERSION>.
set -euo pipefail
cd "$(dirname "$0")"
V="$(cat docker/VERSION)"
rm -rf dist && mkdir -p dist/stage/mivb-smdr
cp -p docker/* dist/stage/mivb-smdr/
cp -p CHANGELOG.md dist/stage/mivb-smdr/
chmod +x dist/stage/mivb-smdr/setup.sh dist/stage/mivb-smdr/smdr
tar --owner=0 --group=0 -C dist/stage -czf dist/mivb-smdr.tar.gz mivb-smdr
(cd dist && sha256sum mivb-smdr.tar.gz > mivb-smdr.tar.gz.sha256)
rm -rf dist/stage
echo "Built v$V:"; ls -l dist
