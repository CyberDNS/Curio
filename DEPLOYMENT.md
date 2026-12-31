# Deployment: Reverse Proxy

This is not an install guide. How to install Curio is explained in one place, the [README](README.md#-installation).

This page holds what the README does not cover: examples for a reverse proxy in front of Curio. Curio is one container that serves everything on port 8080, so a proxy forwards your host name to that one port, including the paths under `/api`. Use HTTPS (see [Cookies and HTTPS](README.md#cookies-and-https)), and set `OAUTH_REDIRECT_URI` and `CORS_ORIGINS` to the host name you open Curio at.

In the examples, replace `curio.yourdomain.com` with your host name, and `localhost` with the address of the machine Curio runs on, if the proxy runs elsewhere.

## Caddy

Caddy gets and renews the certificate by itself:

```
curio.yourdomain.com {
    reverse_proxy localhost:8080
}
```

## nginx

```nginx
server {
    listen 80;
    server_name curio.yourdomain.com;

    location / {
        proxy_pass http://localhost:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Add the certificate, for example with `certbot --nginx -d curio.yourdomain.com`.

## Traefik (Docker)

Add labels to the `curio` service of your `compose.yaml`:

```yaml
services:
  curio:
    labels:
      - "traefik.enable=true"
      - "traefik.http.routers.curio.rule=Host(`curio.yourdomain.com`)"
      - "traefik.http.routers.curio.entrypoints=websecure"
      - "traefik.http.routers.curio.tls.certresolver=letsencrypt"
      - "traefik.http.services.curio.loadbalancer.server.port=8080"
```
