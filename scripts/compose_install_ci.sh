#!/usr/bin/env bash
# Checks of the CI job "Compose install" (.github/workflows/ci-cd.yml). Run in the
# directory with compose.yaml and .env, as the README's install leaves it.
#
#   compose_install_ci.sh wait              until Curio's container is healthy
#   compose_install_ci.sh check             migrated, sign-in page and backend on port 8080
#   compose_install_ci.sh version           the version Curio reports
#   compose_install_ci.sh write-data        a user row and an image file, before an update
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

check() {
  if docker compose logs --no-color curio | grep -q "Database migration failed"; then
    echo "::error::The database migration failed"
    return 1
  fi
  if docker compose logs --no-color curio | grep -q "OAuth is not configured"; then
    echo "::error::Curio takes the README's login provider settings as not configured"
    return 1
  fi
  local revision head
  revision=$(psql_value "select version_num from alembic_version")
  head=$(docker compose exec -T curio alembic heads | awk '{print $1}')
  echo "database at revision '$revision', the image's newest migration is '$head'"
  [ -n "$revision" ] && [ "$revision" = "$head" ] || {
    echo "::error::The database is not at the image's newest migration"
    return 1
  }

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

write_data() {
  psql_value "insert into users (sub, email, name) values ('$MARKER_SUB', 'compose-ci@example.com', 'Compose CI') returning id"
  docker compose exec -T curio sh -c "echo $MARKER_TEXT > /app/media/$MARKER_FILE"
  curl -fsS "$URL/media/$MARKER_FILE"
}

check_data() {
  local id token body
  id=$(psql_value "select id from users where sub = '$MARKER_SUB'")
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
  if ! docker compose logs --no-color curio | grep -q "SINGLE-USER MODE"; then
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
  version) version ;;
  write-data) write_data ;;
  check-data) check_data ;;
  check-single-user) check_single_user ;;
  logs) logs ;;
  *)
    sed -n '2,11p' "$0"
    exit 2
    ;;
esac
