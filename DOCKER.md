# Docker Deployment Guide

The quickest install, the all-in-one image with its database in one compose file, is in the [README](README.md#option-1-docker-compose-recommended). This guide explains how to deploy Curio using Docker images from GitHub Container Registry.

## Available Images

All images are published to GitHub Container Registry (ghcr.io), for `linux/amd64`:

- **Unraid (All-in-One)**: `ghcr.io/cyberdns/curio`
- **Backend**: `ghcr.io/cyberdns/curio-backend`
- **Frontend**: `ghcr.io/cyberdns/curio-frontend`

Use the stable tags (`latest`, `1` or `1.10`) unless you want to test unreleased builds; see [Image Tags](#image-tags).

The backend and the all-in-one image migrate the database before the app starts; if the migration fails, the app does not start.

## Quick Start

### Option 1: Docker Compose

Create a `docker-compose.yml` file:

```yaml
version: "3.8"

services:
  backend:
    image: ghcr.io/cyberdns/curio-backend:latest
    environment:
      # Security
      SECRET_KEY: ${SECRET_KEY}

      # OAuth (or DEV_MODE)
      OAUTH_CLIENT_ID: ${OAUTH_CLIENT_ID}
      OAUTH_CLIENT_SECRET: ${OAUTH_CLIENT_SECRET}
      OAUTH_SERVER_METADATA_URL: ${OAUTH_SERVER_METADATA_URL}
      OAUTH_REDIRECT_URI: ${OAUTH_REDIRECT_URI}

      # Or for development
      # DEV_MODE: "true"

      # OpenAI
      OPENAI_API_KEY: ${OPENAI_API_KEY}
    volumes:
      - curio-data:/app/data
      - curio-media:/app/media
    restart: unless-stopped

  frontend:
    image: ghcr.io/cyberdns/curio-frontend:latest
    ports:
      - "3000:80"
    depends_on:
      - backend
    restart: unless-stopped

volumes:
  curio-data:
  curio-media:
```

The database is the file `curio.db` in the folder `/app/data`; no database container is needed. Map `/app/data` to a volume or to a folder on a local disk, not a network share such as NFS or SMB.

Create a `.env` file:

```bash
# Security
SECRET_KEY=your_secret_key_min_32_chars

# OAuth Configuration
OAUTH_CLIENT_ID=your_oauth_client_id
OAUTH_CLIENT_SECRET=your_oauth_client_secret
OAUTH_SERVER_METADATA_URL=https://your-oauth-provider/.well-known/openid-configuration
OAUTH_REDIRECT_URI=http://localhost:3000/api/auth/callback

# OpenAI
OPENAI_API_KEY=sk-your-openai-api-key
```

Start the stack:

```bash
docker-compose up -d
```

### Option 2: Unraid All-in-One Container

For Unraid or single-container deployments:

```bash
docker run -d \
  --name curio \
  -p 3000:80 \
  -e SECRET_KEY=your_secret_key \
  -e OPENAI_API_KEY=your_openai_key \
  -e DEV_MODE=true \
  -v curio-data:/app/data \
  -v curio-media:/app/media \
  ghcr.io/cyberdns/curio:latest
```

## Image Tags

All three images carry the same tags. Tags have no `v`.

| Channel    | Tags                          | Moves when                                     |
| ---------- | ----------------------------- | ---------------------------------------------- |
| **stable** | `latest`, `1`, `1.10`         | a release is published on GitHub, with notes   |
| **edge**   | `edge`, `1.10.0`              | a version is tagged, before its release notes  |
| **dev**    | `dev`, `1.10.1-dev.<time>`    | every change merged to `main`                  |

- `latest` and `1` follow the newest stable release; `1.10` stays on the newest
  `1.10.x`. Publishing an older release never moves them back.
- `1.10.0` is one exact version and never changes.
- `edge` and `dev` are for testing: they can reach you before anything explains
  them.
- The old `main` and `sha-…` tags are no longer updated; use `dev`.

The version a container runs is shown in the web interface and in `GET /api/status`.
See [RELEASE.md](RELEASE.md) for how releases are made.

### Pull Specific Version

```bash
# Latest stable
docker pull ghcr.io/cyberdns/curio-backend:latest

# Specific version
docker pull ghcr.io/cyberdns/curio-backend:1.10.0

# Latest build from main
docker pull ghcr.io/cyberdns/curio-backend:dev
```

## Environment Variables

### Required

| Variable            | Description                | Example                |
| ------------------- | -------------------------- | ---------------------- |
| `SECRET_KEY`        | JWT secret key (32+ chars) | `your-secret-key-here` |
| `OPENAI_API_KEY`    | OpenAI API key             | `sk-...`               |

### Authentication (Choose One)

**Option A: OAuth (Production)**

| Variable                    | Description         |
| --------------------------- | ------------------- |
| `OAUTH_CLIENT_ID`           | OAuth client ID     |
| `OAUTH_CLIENT_SECRET`       | OAuth client secret |
| `OAUTH_SERVER_METADATA_URL` | OAuth discovery URL |
| `OAUTH_REDIRECT_URI`        | OAuth callback URL  |

**Option B: Dev Mode (Development Only)**

| Variable   | Description                  |
| ---------- | ---------------------------- |
| `DEV_MODE` | Set to `true` to bypass auth |

### Optional

| Variable        | Default                 | Description        |
| --------------- | ----------------------- | ------------------ |
| `COOKIE_SECURE` | `true`                  | Use secure cookies |
| `FRONTEND_URL`  | `http://localhost:3000` | Frontend URL       |
| `BACKEND_URL`   | `http://localhost:8000` | Backend URL        |

## Health Checks

### Backend

```bash
curl http://localhost:8000/api/health
```

### Frontend

```bash
curl http://localhost:3000
```

## Logs

### View logs

```bash
# All services
docker-compose logs -f

# Specific service
docker-compose logs -f backend
docker-compose logs -f frontend
```

## Updates

### Pull Latest Images

```bash
docker-compose pull
docker-compose up -d
```

### Update to Specific Version

```bash
# Edit docker-compose.yml to use specific version tag
# Then:
docker-compose pull
docker-compose up -d
```

## Backup

### Database Backup

Let SQLite write a consistent copy next to the database while Curio runs, then copy that file away:

```bash
docker-compose exec backend python -c "import sqlite3; sqlite3.connect('/app/data/curio.db').backup(sqlite3.connect('/app/data/curio-backup.db'))"
docker-compose cp backend:/app/data/curio-backup.db ./curio-backup.db
```

Or stop the containers and copy the whole data folder. See [Backup](README.md#-backup) in the README.

### Restore Database

Stop Curio, put the backup in place as `curio.db` (without `-wal` and `-shm` files next to it) and start Curio again.

## Troubleshooting

### Check Container Status

```bash
docker-compose ps
```

### View Container Logs

```bash
docker-compose logs backend
docker-compose logs frontend
```

### Restart Services

```bash
docker-compose restart
```

### Database Issues

The database file must be on a local disk. On a network share (NFS, SMB), SQLite may report `database is locked` or a damaged database. A failed migration is reported in the backend log.

### Permission Issues

The backend runs as user `1000` and must be able to write to `/app/data` and `/app/media`. If you map folders of your server, give them to that user:

```bash
sudo chown -R 1000:1000 ./data ./media
```

## Security Notes

1. **Never use DEV_MODE in production** - Always configure OAuth
2. **Use strong SECRET_KEY** - Generate with: `openssl rand -hex 32`
3. **Secure your .env file** - Never commit it to version control
4. **Use HTTPS in production** - Set `COOKIE_SECURE=true`
5. **Regular updates** - Pull latest images regularly for security patches

## Production Deployment

### Using Nginx Reverse Proxy

```nginx
server {
    listen 80;
    server_name curio.example.com;

    location / {
        proxy_pass http://localhost:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    location /api {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### Using Traefik

```yaml
services:
  frontend:
    image: ghcr.io/cyberdns/curio-frontend:latest
    labels:
      - "traefik.enable=true"
      - "traefik.http.routers.curio.rule=Host(`curio.example.com`)"
      - "traefik.http.routers.curio.entrypoints=websecure"
      - "traefik.http.routers.curio.tls.certresolver=letsencrypt"
```

## CI/CD Integration

Images are built and published by GitHub Actions, only after the tests pass:

- A push to `main` publishes `dev`
- A version tag (e.g. `v1.10.0`) publishes `edge` and `1.10.0`, and drafts a GitHub release
- Publishing that release moves `latest`, `1` and `1.10` to the `1.10.0` images (no rebuild)
- Pull requests build the images without publishing them

### View Published Images

Visit: https://github.com/CyberDNS/curio/pkgs/container/curio

## Support

For issues or questions:

- GitHub Issues: https://github.com/CyberDNS/curio/issues
- Documentation: See project README.md
