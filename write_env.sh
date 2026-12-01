#!/usr/bin/env bash
# Turn .env.example into a working .env for this demo. Run it inside a clone of NVIDIA/auto-ontology.
#
#   NVIDIA_API_KEY=nvapi-... ./write_env.sh [database-name]      # default database: legacy_sales
#
# The key and the random passwords go into .env only, never to the screen. The admin password is also saved to
# .admin-password (readable by you only) because you need it to sign in to the web app.
set -euo pipefail
: "${NVIDIA_API_KEY:?set NVIDIA_API_KEY first (a free key from build.nvidia.com)}"
DB="${1:-legacy_sales}"
POSTGRES_PW="$(openssl rand -hex 16)"
ADMIN_PW="$(openssl rand -hex 16)"
PGADMIN_PW="$(openssl rand -hex 16)"
SECRET="$(openssl rand -base64 32)"

cp .env.example .env
sed -i.bak \
  -e "s|nvapi-your-api-key-here|${NVIDIA_API_KEY}|g" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${POSTGRES_PW}|" \
  -e "s|^PGADMIN_PASSWORD=.*|PGADMIN_PASSWORD=${PGADMIN_PW}|" \
  -e "s|^AUTO_ONTOLOGY_ADMIN_PASSWORD=.*|AUTO_ONTOLOGY_ADMIN_PASSWORD=${ADMIN_PW}|" \
  -e "s|^AUTH_SECRET=.*|AUTH_SECRET=${SECRET}|" \
  -e "s|^CONNECTION_STRINGS=.*|CONNECTION_STRINGS=postgresql://postgres:${POSTGRES_PW}@postgres:5432/${DB}|" \
  .env
rm -f .env.bak
chmod 600 .env
( umask 077; printf '%s\n' "$ADMIN_PW" > .admin-password )
ADMIN_EMAIL="$(sed -n 's/^AUTO_ONTOLOGY_ADMIN_EMAIL=//p' .env)"
echo "wrote .env: key and passwords set, none shown. Admin sign-in: ${ADMIN_EMAIL}, password in .admin-password"
