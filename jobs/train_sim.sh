#!/bin/bash
#SBATCH --job-name=train-sim
#SBATCH --gres=gpu:2
#SBATCH --requeue
#SBATCH --open-mode=append
# Stand-in for a checkpointing training job: one "step" per second, a checkpoint every five
# steps on shared storage, and a restart continues from the last checkpoint.
CKPT=/fh/work/$SLURM_JOB_ID.ckpt
step=$(cat "$CKPT" 2>/dev/null || echo 0)
echo "start node=$(hostname) gpus=$CUDA_VISIBLE_DEVICES restart=${SLURM_RESTART_COUNT:-0} from_step=$step"
while [ "$step" -lt "$STEPS" ]; do
  sleep 1
  step=$((step + 1))
  if [ $((step % 5)) -eq 0 ]; then echo "$step" > "$CKPT"; fi
done
echo "$step" > "$CKPT"
echo "done step=$step"
