#!/usr/bin/env bash
# Checks of the CI job "Compose install" (.github/workflows/ci-cd.yml). Run in the
# directory with compose.yaml and .env, as the README's install leaves it.
#
#   compose_install_ci.sh wait              until Curio's container is healthy
#   compose_install_ci.sh check             migrated database file, sign-in page and backend on port 8080
#   compose_install_ci.sh check-1x          the same for a 1.x install, whose database is PostgreSQL
#   compose_install_ci.sh version           the version Curio reports
#   compose_install_ci.sh write-data        a user row and an image file, before an update
#   compose_install_ci.sh write-data-1x     the same in the PostgreSQL database of a 1.x install
#   compose_install_ci.sh check-copy        the 1.x data was copied from PostgreSQL, which is unchanged
#   compose_install_ci.sh check-data        both still there, the user readable on port 8080
#   compose_install_ci.sh check-single-user the newspaper without sign-in; other sites refused
#   compose_install_ci.sh logs              state and logs of the stack
set -euo pipefail

URL=http://localhost:8080
MARKER_SUB=compose-install-ci
MARKER_FILE=compose-install-ci.txt
MARKER_TEXT=written-before-the-update

psql_value() {
  docker compose exec -T db psql -v ON_ERROR_STOP=1 -U curio -d curio -tAc "$1"
}

# One SQL statement on Curio's database file, through the container's Python
sqlite_value() {
  docker compose exec -T curio python -c '
import sqlite3, sys
connection = sqlite3.connect("/app/data/curio.db", timeout=30)
rows = connection.execute(sys.argv[1]).fetchall()
connection.commit()
print("\n".join("|".join(map(str, row)) for row in rows))
' "$1"
}

curio_python() {
  docker compose exec -T curio python -c "$1"
}

wait_healthy() {
  local status
  for _ in $(seq 1 72); do
    status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
      "$(docker compose ps -aq curio)" 2>/dev/null || echo missing)
    echo "curio: $status"
    case $status in
      healthy) return 0 ;;
      unhealthy | exited | dead) return 1 ;;
    esac
    sleep 5
  done
  echo "curio did not become healthy within 6 minutes"
  return 1
}

version() {
  curio_python 'import json, urllib.request; print(json.load(urllib.request.urlopen("http://127.0.0.1:8000/", timeout=5))["version"])'
}

# The database's revision is the image's newest migration
check_revision() {
  local revision=$1 head
  head=$(docker compose exec -T curio alembic heads | awk '{print $1}')
  echo "database at revision '$revision', the image's newest migration is '$head'"
  [ -n "$revision" ] && [ "$revision" = "$head" ] || {
    echo "::error::The database is not at the image's newest migration"
    return 1
  }
}

check_logs() {
  local log
  log=$(docker compose logs --no-color curio)
  if grep -q "Database migration failed\|Preparing the database failed" <<<"$log"; then
    echo "::error::Preparing the database failed"
    return 1
  fi
  if grep -q "OAuth is not configured" <<<"$log"; then
    echo "::error::Curio takes the README's login provider settings as not configured"
    return 1
  fi
}

check() {
  check_logs
  if docker compose logs --no-color curio | grep -q "is not mapped"; then
    echo "::error::Curio warns that its data folder is not mapped"
    return 1
  fi
  check_revision "$(sqlite_value "select version_num from alembic_version")"
  check_web
}

check_1x() {
  check_logs
  check_revision "$(psql_value "select version_num from alembic_version")"
  check_web
}

check_web() {
  local body code
  body=$(curl -fsS "$URL/login")
  grep -q '<div id="root">' <<<"$body" || {
    echo "::error::$URL/login is not Curio's web app"
    echo "$body" | head -n 20
    return 1
  }
  echo "$URL/login serves the web app (the sign-in page)"

  # Without a session the backend answers 401; nginx alone would answer 502
  code=$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/auth/me")
  echo "$URL/api/auth/me without a session: $code"
  [ "$code" = 401 ] || {
    echo "::error::The backend does not answer through port 8080"
    return 1
  }
  echo "Curio reports version $(version)"
}

MARKER_USER="insert into users (sub, email, name) values ('$MARKER_SUB', 'compose-ci@example.com', 'Compose CI') returning id"

write_marker_file() {
  docker compose exec -T curio sh -c "echo $MARKER_TEXT > /app/media/$MARKER_FILE"
  curl -fsS "$URL/media/$MARKER_FILE"
}

write_data() {
  sqlite_value "$MARKER_USER"
  write_marker_file
}

write_data_1x() {
  psql_value "$MARKER_USER"
  write_marker_file
}

check_copy() {
  local log users_before users_after
  log=$(docker compose logs --no-color curio)
  grep -E "^curio.*(rows in PostgreSQL|Copied)" <<<"$log" || true
  grep -q "every table has as many rows as in PostgreSQL" <<<"$log" || {
    echo "::error::The log does not report a complete copy from PostgreSQL"
    return 1
  }
  users_before=$(psql_value "select count(*) from users")
  users_after=$(sqlite_value "select count(*) from users")
  echo "users: $users_before in PostgreSQL, $users_after in the database file"
  [ "$users_before" = "$users_after" ] || {
    echo "::error::The database file has other users than PostgreSQL"
    return 1
  }
  [ -n "$(psql_value "select id from users where sub = '$MARKER_SUB'")" ] || {
    echo "::error::PostgreSQL lost the user written before the update"
    return 1
  }
  echo "PostgreSQL still has the user written before the update"
}

check_data() {
  local id token body
  id=$(sqlite_value "select id from users where sub = '$MARKER_SUB'")
  [ -n "$id" ] || {
    echo "::error::The user written before the update is gone"
    return 1
  }
  echo "user $id is still in the database"

  # Signed the way a sign-in signs it, so the backend reads the user through port 8080
  token=$(curio_python "from app.core.auth import create_access_token; print(create_access_token({'sub': $id}))")
  body=$(curl -fsS -H "Authorization: Bearer $token" "$URL/api/auth/me")
  grep -q '"compose-ci@example.com"' <<<"$body" || {
    echo "::error::$URL/api/auth/me does not return the user written before the update"
    echo "$body"
    return 1
  }
  echo "$URL/api/auth/me returns that user"

  body=$(curl -fsS "$URL/media/$MARKER_FILE")
  [ "$body" = "$MARKER_TEXT" ] || {
    echo "::error::The image volume lost the file written before the update"
    return 1
  }
  echo "$URL/media/$MARKER_FILE is still there"
}

check_single_user() {
  # Read the log first: grep -q ends early, and with pipefail the writer's
  # SIGPIPE would make a found line count as missing
  local log
  log=$(docker compose logs --no-color curio)
  if ! grep -q "SINGLE-USER MODE" <<<"$log"; then
    echo "::error::The log does not warn that Curio runs without sign-in"
    return 1
  fi
  local body code
  body=$(curl -fsS "$URL/")
  grep -q '<div id="root">' <<<"$body" || {
    echo "::error::$URL/ is not Curio's web app"
    return 1
  }
  echo "$URL/ serves the web app"

  # No cookie, a LAN-style address over plain HTTP: the one reader answers
  body=$(curl -fsS "$URL/api/auth/me")
  grep -q '"single_user":true' <<<"$body" || {
    echo "::error::$URL/api/auth/me without a session does not answer as the reader"
    echo "$body"
    return 1
  }
  echo "$URL/api/auth/me without a session: the reader"

  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST \
    -H 'Origin: https://evil.example' -H 'Sec-Fetch-Site: cross-site' \
    -H 'Content-Type: application/json' -d '{"name":"Evil","slug":"evil"}' \
    "$URL/api/categories/")
  echo "cross-site POST: $code"
  [ "$code" = 403 ] || {
    echo "::error::A request of another website was not refused"
    return 1
  }
}

logs() {
  docker compose ps -a || true
  docker compose logs --no-color || true
}

case ${1:-} in
  wait) wait_healthy ;;
  check) check ;;
  check-1x) check_1x ;;
  version) version ;;
  write-data) write_data ;;
  write-data-1x) write_data_1x ;;
  check-copy) check_copy ;;
  check-data) check_data ;;
  check-single-user) check_single_user ;;
  logs) logs ;;
  *)
    sed -n '2,14p' "$0"
    exit 2
    ;;
esac
