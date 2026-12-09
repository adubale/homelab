#!/bin/bash
# Preflight check for pihole/.env. Run from the repo root:
#   ./pihole/check-env.sh
# Prints only whether each value is OK; never prints the password.

ENV_FILE="pihole/.env"

if [ ! -f "$ENV_FILE" ]; then
    echo "Missing $ENV_FILE. Create it with: cp pihole/env.example $ENV_FILE"
    exit 1
fi

get_value() {
    grep -E "^$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2-
}

status=0

tz="$(get_value TZ)"
if [ -z "$tz" ] || [ "$tz" = "America/YOUR_TIME_ZONE" ]; then
    echo "TZ: not set"
    status=1
else
    echo "TZ: ok ($tz)"
fi

password="$(get_value PIHOLE_PASSWORD)"
if [ -z "$password" ] || [ "$password" = "CHANGE_THIS_PASSWORD" ]; then
    echo "PIHOLE_PASSWORD: still empty or the placeholder"
    status=1
else
    echo "PIHOLE_PASSWORD: ok"
fi

if [ "$status" -eq 0 ]; then
    echo "pihole/.env looks good. Next: docker compose config -q && docker compose up -d"
fi
exit "$status"
