#!/bin/sh
set -eu

KEYHOLDER_APP_PASSWORD="$(cat /run/keyholder-postgres/app-password)"
test -n "$KEYHOLDER_APP_PASSWORD"
export KEYHOLDER_APP_PASSWORD
psql -X --no-password --set=ON_ERROR_STOP=1 --username=postgres --dbname=keyholder <<'SQL'
\getenv keyholder_password KEYHOLDER_APP_PASSWORD
SET log_statement = 'none';
CREATE ROLE keyholder LOGIN PASSWORD :'keyholder_password';
ALTER DATABASE keyholder OWNER TO keyholder;
SQL
unset KEYHOLDER_APP_PASSWORD
