FROM ubuntu:24.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      slurmctld slurmd slurm-client munge python3 \
 && rm -rf /var/lib/apt/lists/*
# shortcut: one munge key baked into the image and shared by every container; lab use only.
RUN dd if=/dev/urandom of=/etc/munge/munge.key bs=1024 count=1 \
 && chown munge:munge /etc/munge/munge.key && chmod 400 /etc/munge/munge.key \
 && mkdir -p /var/spool/slurmctld /var/spool/slurmd
COPY slurm.conf gres.conf cgroup.conf /etc/slurm/
COPY entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh /etc/slurm/*.conf && chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
