#!/usr/bin/env bash
# Safe deploy wrapper for sovereignsanctuary GREEN
# Snapshots vault BEFORE deploy, counts metrics files, refuses if count drops >10%
# Usage: ./scripts/safe_deploy.sh <service1> [<service2> ...]

set -euo pipefail

cd /opt/clinical-sovereignty-lab

preserve_studio_tapes() {
  local tape_root="data/backend/studio_tapes"
  mkdir -p "$tape_root"
  if docker ps --format '{{.Names}}' | grep -qx nate_backend; then
    docker cp nate_backend:/tmp/studio_tapes/. "$tape_root/" 2>/dev/null || true
  fi
  if [ -d /root/studio_review ]; then
    while IFS= read -r -d '' slice; do
      local rel="${slice#/root/studio_review/}"
      local dest="$tape_root/$rel"
      mkdir -p "$(dirname "$dest")"
      if [ ! -f "$dest" ]; then
        cp -n "$slice" "$dest" 2>/dev/null || true
      fi
    done < <(find /root/studio_review -name '*.bin' -print0 2>/dev/null || true)
  fi
  find "$tape_root" -name '*.bin' 2>/dev/null | wc -l
}

publish_studio_pages() {
  local name
  for name in studio_nate_room.html studio_livekit_room.html studio_program_out.html; do
    if [ -f "mobile/web/$name" ]; then
      cp "mobile/web/$name" "/var/www/sovereignsanctuary-web/$name" 2>/dev/null || true
      cp "mobile/web/$name" "/var/www/sovereign-command/$name" 2>/dev/null || true
    fi
    if [ -f "dashboard/$name" ]; then
      cp "dashboard/$name" "/var/www/sovereign-command/$name" 2>/dev/null || true
    fi
  done
  local portrait="mobile/web/avatar-modes"
  if [ -d "$portrait" ]; then
    local dest
    for dest in /var/www/sovereignsanctuary-web/avatar-modes /var/www/sovereign-command/avatar-modes; do
      mkdir -p "$dest/plates"
      cp "$portrait/studio_portrait.html" "$dest/studio_portrait.html" 2>/dev/null || true
      cp "$portrait/thera_world_bg.jpg" "$dest/thera_world_bg.jpg" 2>/dev/null || true
      cp "$portrait"/plates/exp_0*.png "$dest/plates/" 2>/dev/null || true
    done
  fi
}

# Email-window advisory (non-blocking). Scheduler dedup is per-process; a backend
# restart inside these windows re-runs auditors and can re-send ops digests.
if printf '%s\n' "$@" | grep -qx backend; then
  et_hour=$(TZ=America/New_York date +%H)
  if [ "$et_hour" = "06" ] || [ "$et_hour" = "20" ]; then
    echo "[safe_deploy] WARNING: ${et_hour}:xx ET is a Schedule-Ops digest hour — restarting backend now may re-send the ops digest."
  fi
fi

ts=$(date -u +%Y%m%dT%H%M%SZ)
pre_slices=0
if printf '%s\n' "$@" | grep -qx backend; then
  pre_slices=$(preserve_studio_tapes)
  echo "[safe_deploy] Studio tape slices on the data mount: ${pre_slices}"
  utc_hm=$(date -u +%H%M)
  case "$utc_hm" in
    045[0-9]|05[0-1][0-9]|165[0-9]|17[0-1][0-9]|225[0-9]|23[0-1][0-9])
      echo "[safe_deploy] audit window — tapes preserved, restart skipped"
      exit 3 ;;
  esac
fi
snapshot_dir="/opt/clinical-sovereignty-lab/backups/vaults"
mkdir -p "$snapshot_dir"

echo "[safe_deploy] Snapshot: pre_deploy_${ts}.tar.gz"
tar -czf "${snapshot_dir}/pre_deploy_${ts}.tar.gz" data/bridge/Vaults data/backend/Vaults 2>/dev/null || true

pre_count=$(find data/bridge/Vaults/Clients -name 'metrics.json' 2>/dev/null | wc -l)
echo "[safe_deploy] Pre-deploy vault metrics count: ${pre_count}"

echo "[safe_deploy] Running: docker compose -f docker-compose.prod.yml up -d $@"
docker compose -f docker-compose.prod.yml up -d "$@"

# Bind-mounted Python code requires process restart to load new routes/modules.
if printf '%s\n' "$@" | grep -qxE 'backend|bridge'; then
  echo "[safe_deploy] Restarting: $* (reload bind-mounted app code)"
  docker compose -f docker-compose.prod.yml restart "$@"
fi

sleep 10

post_count=$(find data/bridge/Vaults/Clients -name 'metrics.json' 2>/dev/null | wc -l)
echo "[safe_deploy] Post-deploy vault metrics count: ${post_count}"

threshold=$((pre_count * 9 / 10))

if [ "$post_count" -lt "$threshold" ]; then
  echo ""
  echo "================================================"
  echo "ALERT: VAULT WIPE DETECTED"
  echo "Pre-deploy:  ${pre_count} metrics files"
  echo "Post-deploy: ${post_count} metrics files"
  echo "Threshold:   ${threshold} (90% of pre-count)"
  echo "Snapshot:    ${snapshot_dir}/pre_deploy_${ts}.tar.gz"
  echo "================================================"
  exit 2
fi

if printf '%s\n' "$@" | grep -qx backend; then
  publish_studio_pages
  post_slices=$(find data/backend/studio_tapes -name '*.bin' 2>/dev/null | wc -l)
  echo "[safe_deploy] Studio tape slices after restart: ${post_slices}"
  if [ "${pre_slices}" -gt 0 ]; then
    slice_floor=$((pre_slices * 9 / 10))
    if [ "${post_slices}" -lt "${slice_floor}" ]; then
      echo "ALERT: studio tape slice count dropped ${pre_slices} -> ${post_slices}"
      exit 2
    fi
  fi
fi

echo "[safe_deploy] OK: vault metrics ${pre_count} -> ${post_count}"
