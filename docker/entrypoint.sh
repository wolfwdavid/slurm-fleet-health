#!/bin/bash
# Role is the first argument: ctl (slurmctld), node (slurmd), anything else is run as a command.
set -e
mkdir -p /run/munge && chown munge:munge /run/munge
runuser -u munge -- /usr/sbin/munged

case "$1" in
  ctl)
    exec slurmctld -D
    ;;
  node)
    # Simulated GPUs: four copies of the null device, advertised to Slurm through gres.conf.
    for i in 0 1 2 3; do
      [ -e /dev/simgpu$i ] || mknod -m 666 /dev/simgpu$i c 1 3
    done
    # slurmd 23.11 insists on a cgroup v2 tree and, without systemd, expects system.slice to
    # exist under the cgroup of PID 1. Compose runs an init as PID 1 so that path stays fixed.
    mkdir -p /sys/fs/cgroup/system.slice
    exec slurmd -D
    ;;
  *)
    exec "$@"
    ;;
esac
