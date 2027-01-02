#!/bin/sh
# Give Docker a disk of its own on an ephemeral GitHub-hosted runner.
#
# The runner's disk writes about 220 MB/s, and every fsync on its root file
# system flushes everything written so far, so unpacking the images waits for
# the disk. Here Docker's directory is an ext4 image without a journal and
# without write barriers, and the kernel may hold more unwritten data: the
# disk writes in the background. A crash would lose data; the runner is
# discarded after the job anyway. Measured 2027-01-02 (16 runs, per CPU model):
# 12 to 18 s less until the test stack can start.
#
# Run it before the first Docker command: it restarts Docker with an empty
# store. Runners with little free disk keep their store
# (tools/ci/free-runner-disk.sh is still freeing theirs).
set -eu

if [ "${GITHUB_ACTIONS:-}" != true ] || [ "${RUNNER_ENVIRONMENT:-}" != github-hosted ]; then
  echo "fast-docker-disk: ERROR: only for ephemeral GitHub Actions runners" >&2
  exit 64
fi
store=/var/lib/docker
image=/leonaid-docker.img
if mountpoint -q "$store"; then
  echo "fast-docker-disk: already set up in this job"
  exit 0
fi
# The heaviest job uses about 25 GB; the sparse file grows only as needed.
available=$(df -Pk / | awk 'NR == 2 { print int($4 / 1048576) }')
if [ "$available" -lt 60 ]; then
  echo "fast-docker-disk: skipped: ${available} GB free, 60 GB needed"
  exit 0
fi
if [ -n "$(docker ps -aq)" ]; then
  echo "fast-docker-disk: ERROR: containers exist; run this step first" >&2
  exit 70
fi
sudo sysctl -q vm.dirty_background_ratio=5 vm.dirty_ratio=80 vm.dirty_expire_centisecs=360000
sudo truncate -s 50G "$image"
sudo mkfs.ext4 -q -F -O ^has_journal -E lazy_itable_init=1,nodiscard "$image"
sudo systemctl stop docker.service docker.socket
sudo mount -o loop,noatime,nobarrier "$image" "$store"
sudo systemctl start docker.socket docker.service
docker info --format 'fast-docker-disk: OK: {{.DockerRootDir}} ({{.Driver}})'
