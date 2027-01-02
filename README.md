# Curio - Your AI-Powered Personal Newspaper

<div align="center">

<img src="assets/curio-logo.png" alt="Curio Logo" width="200"/>

**Turn your RSS feeds into a personal newspaper**

[![Docker](https://img.shields.io/badge/Docker-Ready-blue?logo=docker)](https://www.docker.com/)
[![Unraid](https://img.shields.io/badge/Unraid-Compatible-orange)](https://unraid.net/)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

</div>

## What is Curio?

Curio is a self-hosted news aggregator that brings back the joy of reading a morning newspaper. It collects articles from your favorite RSS feeds, uses AI to rate them against your interests, and lays them out like a newspaper front page. A glance at the headlines shows what deserves your time; an article opens on the publisher's own site.

**Perfect for:** News enthusiasts, researchers, professionals who want to stay informed, or anyone tired of endless scrolling through cluttered news apps.

## ✨ Features

### 📰 A Front Page That Is Alive

- **Newspaper-style front page** with columns and headlines sized by importance
- **One subject, one story** - articles about the same subject from several sources and languages are grouped into one story, with the other sources listed under it
- **Updates** - a story that develops comes back as an update
- **Paywall marks** - see before you click whether an article is behind a paywall
- **Beside your interests** - a few loosely related stories widen your view (you choose how many)
- **Calm** - the page holds still while you read and rearranges when you come back; articles you have opened or dismissed make room for new ones, and you can still look them up in their section and in **All**
- **Responsive design** - looks great on desktop, tablet, and mobile

### 🤖 AI-Powered Curation

- **Relevance scoring** - articles are rated against your interests and sorted into your categories
- **Enhanced titles & summaries** - AI-generated titles and concise summaries
- **Full text of short articles** - when a feed only sends a teaser, Curio reads the article's page so the AI has the text to rate
- **Your AI provider** - OpenAI by default, or any OpenAI-compatible provider

### 🧠 Learning

- **Learns from what you open and vote down** - subjects you read more of, sources you prefer, subjects you do not want
- **Visible and correctable** - see and correct everything Curio learned in **Settings → What Curio learned**
- **Subscriptions** - tell Curio which paid sources you subscribe to

### 👪 Several Readers

- **Several readers on one instance** - each with their own feeds, interests, categories and newspaper
- **Administrators** - approve, deactivate or delete users and keep an eye on the instance
- **Sign-in with your own OpenID provider** - no accounts stored in Curio

### 📂 Organization & Sources

- **Categories** - organize feeds into sections (Tech, Science, Business, etc.)
- **Saved articles** - keep articles for later in **Saved**
- **Finding feeds** - type a site's address and Curio looks for its feeds
- **Custom newspaper title** and the story language of your choice

## Screenshots

<div align="center">

### The Front Page

<img src="assets/screenshot-front-page.png" alt="The front page, Today, under the masthead The Daily Curio: the menu bar with the sections, and a large lead story with a drawn picture of a bridge at sunset, its headline, summary and the other sources that cover it" width="800"/>

*Today: the newspaper's title and menu on top, then the day's stories sized by importance. The lead story lists the other sources that cover the same subject under it.*

### The Stories

<img src="assets/screenshot-stories.png" alt="The front page further down: two large stories with drawn pictures of a whale and a car battery, and a row of four smaller stories with a tram, a comet, a library and a market" width="800"/>

*Further down, the columns get narrower as the stories matter less. Each story shows its source, its age, a NEW mark and what the AI thinks of it.*

### On the Phone

<img src="assets/screenshot-phone.png" alt="Curio on a phone: the masthead, a compact menu bar with a More entry, and the first story with its drawn whale picture" width="300"/>

*The same newspaper on a small screen: one column, with the menu folded into a compact bar.*

### Settings

<img src="assets/screenshot-settings-feeds.png" alt="Settings, the RSS Feeds tab: an Add Source button and the list of sources with their addresses and when each was last fetched; tabs for categories, AI, appearance, what Curio learned and users" width="800"/>

*Settings: the sources of your newspaper, with the other tabs for categories, the AI, your taste, what Curio learned and the users.*

*The pictures show made-up news sites, made-up stories and drawn illustrations.*

</div>

## 🚀 Installation

You need:

- **Docker** (with Docker Compose), or Unraid
- **An API key of an AI provider** - OpenAI by default ([get one here](https://platform.openai.com/api-keys))
- **One of two ways in:**
  - **For several readers:** an OpenID Connect login provider and a host name with HTTPS, normally a reverse proxy in front of port 8080 (see [Sign-in provider](#-sign-in-provider)). Curio has no accounts of its own.
  - **For yourself alone, at home:** [single-user mode](#single-user-mode), without a login provider and without HTTPS. Read what it means before you choose it.

Curio is the image `ghcr.io/cyberdns/curio`: the web app, the backend and the database in one container. It needs no database server; it keeps its data in a file in the folder `/app/data`. Map that folder to a folder on a **local disk** of your server (not a network share such as NFS or SMB): otherwise the data is lost with the next update, or the database may break.

Updating from Curio 1.x? See [Moving from Curio 1.x](#-moving-from-curio-1x).

### Option 1: Docker Compose (Recommended)

1. **Download the compose file** into a new directory:

   ```bash
   mkdir curio && cd curio
   curl -fsSLO https://raw.githubusercontent.com/CyberDNS/curio/main/compose.yaml
   ```

   This is the whole file. It starts Curio and keeps its database and the downloaded images in two volumes, `curio-data` and `curio-media`. Nothing secret is in it:

   ```yaml
   # Curio: one container. Its database is a file in the data folder.
   # Secrets and settings live in a .env file next to this file (see README.md).
   services:
     curio:
       image: ${CURIO_IMAGE:-ghcr.io/cyberdns/curio:2}
       restart: unless-stopped
       env_file: .env
       ports:
         - "8080:8080"
       volumes:
         - curio-data:/app/data
         - curio-media:/app/media
       healthcheck:
         test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
         interval: 10s
         timeout: 5s
         start_period: 60s
         retries: 6

   volumes:
     curio-data:
     curio-media:
   ```

2. **Create a `.env` file** next to it with your secrets. Every value below is a placeholder: replace each one with your own.

   ```bash
   # The key that signs sessions
   SECRET_KEY=the-output-of-openssl-rand-hex-32

   # Your AI provider (OpenAI by default)
   OPENAI_API_KEY=sk-your-api-key

   # Your login provider, see "Sign-in provider" below
   OAUTH_CLIENT_ID=your-client-id
   OAUTH_CLIENT_SECRET=your-client-secret
   OAUTH_SERVER_METADATA_URL=https://id.example.com/.well-known/openid-configuration
   OAUTH_REDIRECT_URI=https://curio.example.com/api/auth/callback

   # The address you open Curio at: same host as OAUTH_REDIRECT_URI, no trailing slash.
   # Curio sends you back here after signing in.
   CORS_ORIGINS=https://curio.example.com

   # Administrators: the email addresses of the people who manage this instance
   OPERATOR_EMAILS=you@example.com
   ```

   Generate the key with `openssl rand -hex 32`. Keep `.env` private; it holds your secrets.

   **Only for yourself, in your home network?** Then leave out the login provider lines, `CORS_ORIGINS` and `OPERATOR_EMAILS`, and add this line instead. First read [Single-user mode](#single-user-mode): without sign-in, everybody who can reach Curio can read and change everything.

   ```bash
   SINGLE_USER_MODE=true
   ```

   `OPERATOR_EMAILS` is a comma-separated list of the email addresses of the administrators. While it is empty, the oldest active user is the administrator. Whether new users may sign up freely or need approval is set in **Settings → Users**.

3. **Start Curio:**

   ```bash
   docker compose up -d
   ```

   Curio creates its database when the container starts for the first time. Follow it with `docker compose logs -f curio`.

4. **Open Curio** at your host name. You should see the sign-in page. In single-user mode open it at the address of the machine, e.g. `http://192.168.1.10:8080`, and you see your newspaper right away.

   **Only trying it on this computer, without HTTPS?** Then open Curio at `http://localhost:8080`. Change these three lines in `.env`, register the same redirect URI with your login provider, and run `docker compose up -d` again:

   ```bash
   OAUTH_REDIRECT_URI=http://localhost:8080/api/auth/callback
   CORS_ORIGINS=http://localhost:8080
   COOKIE_SECURE=false
   ```

   `COOKIE_SECURE=false` lets the browser keep the sign-in cookie over plain HTTP. Use it only on your own network, see [Cookies and HTTPS](#cookies-and-https).

### Option 2: Unraid

1. **Prepare a folder on a local disk** for the database, e.g. `/mnt/cache/appdata/curio`. On Unraid, `/mnt/user/...` is a user share that goes through a layer the database should not sit on: use a pool path such as `/mnt/cache/appdata/...`, or an `appdata` share that is exclusive to one pool. (Curio's Unraid template has to start its folders with `/mnt/user/appdata/...`, a rule for Community Applications templates, and Unraid then fills in your own appdata folder; the pool path below is what you should end up with.)

2. **Add the Curio container:**

   - **Repository:** `ghcr.io/cyberdns/curio:2` (see [Updating](#-updating) for the tags)
   - **Port:** `8080` → `8080` (WebUI)
   - **Path:** `/mnt/cache/appdata/curio/data` → `/app/data` (the database)
   - **Path:** `/mnt/cache/appdata/curio/media` → `/app/media` (downloaded images)

3. **Add these variables to the Curio container:**

   | Variable | Value |
   | -------- | ----- |
   | `SECRET_KEY` | A random string, e.g. the output of `openssl rand -hex 32` |
   | `OPENAI_API_KEY` | Your AI provider's API key |
   | `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET` | From your login provider |
   | `OAUTH_SERVER_METADATA_URL` | The provider's discovery URL |
   | `OAUTH_REDIRECT_URI` | `https://<your-host>/api/auth/callback` |
   | `CORS_ORIGINS` | `https://<your-host>`, the address you open Curio at, no trailing slash |
   | `OPERATOR_EMAILS` | Email addresses of the administrators (empty: the oldest active user is the administrator) |

   For yourself alone, in your home network, leave out the `OAUTH_*`, `CORS_ORIGINS` and `OPERATOR_EMAILS` variables and set `SINGLE_USER_MODE` = `true` instead, after reading [Single-user mode](#single-user-mode).

4. **Apply**, then open Curio at your host name. See [Sign-in provider](#-sign-in-provider) for HTTPS. In single-user mode open the WebUI, e.g. `http://192.168.1.10:8080`.

## 🔐 Sign-in provider

Curio lets readers in one of two ways: through a login provider (below), or, for one reader at home, in [single-user mode](#single-user-mode). Without either, Curio does not start and its log names both choices.

Curio signs users in through an OpenID Connect provider that you run or use: Pocket ID, Authentik, Authelia, Keycloak and Google all work. The steps are the same everywhere:

1. In the provider, register a new OpenID client (an "application") for Curio.
2. As redirect URI (callback URL) enter `https://<your-host>/api/auth/callback`, with the host name you open Curio at.
3. Copy the client id and the client secret into `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET`.
4. Set `OAUTH_SERVER_METADATA_URL` to the provider's discovery URL (it ends in `/.well-known/openid-configuration`) and `OAUTH_REDIRECT_URI` to the redirect URI from step 2. The two must match exactly. Also set `CORS_ORIGINS` to the address you open Curio at (`https://<your-host>`, no trailing slash): after signing in, Curio sends you back to it.

**Example with Pocket ID:** in Pocket ID go to *OIDC Clients* → *Add OIDC Client*, name it "Curio" and enter the redirect URI. Pocket ID then shows the client id and secret. The discovery URL is `https://<your-pocket-id-host>/.well-known/openid-configuration`.

### Cookies and HTTPS

Curio's sign-in cookies are only sent over HTTPS, so put a reverse proxy with a certificate (Caddy, Traefik, nginx Proxy Manager, ...) in front of port 8080 and forward your host name to it. Do not expose port 8080 to the internet directly.

`COOKIE_SECURE=false` lets you sign in over plain HTTP. Use it only to try Curio on your own network, never on the internet. For such a trial also set `CORS_ORIGINS=http://localhost:8080` (or the matching LAN address, e.g. `http://192.168.1.10:8080`).

### Single-user mode

`SINGLE_USER_MODE=true` runs Curio for one reader without a login provider. Opening Curio shows the newspaper right away; there is no sign-in and no sign-out. You are the administrator, and **Settings → Users** shows only the daily AI limit and the actions for the whole instance. It works over plain HTTP at the address of your machine, e.g. `http://192.168.1.10:8080`, without `COOKIE_SECURE`, `CORS_ORIGINS` or HTTPS.

**What it means:** everybody who can reach this address can read and change everything in Curio, including your personal feed and newsletter addresses and your settings, and can cause AI costs on your key. Use it only in your home network, or behind a reverse proxy that does its own sign-in. Never make it reachable directly from the internet.

- Other websites open in the same browser cannot change or read anything: Curio refuses requests that come from another site.
- Behind a reverse proxy, open Curio at a host name and add that address to `CORS_ORIGINS` (e.g. `CORS_ORIGINS=https://news.example.org`). Curio refuses public host names it does not know, so that no website on the internet can point its own name at your network. Addresses like `192.168.1.10`, `nas` or `curio.local` need no setting.
- When a login provider is configured as well, sign-in wins and the log says that single-user mode is ignored. If the provider settings are incomplete, Curio does not start.
- Single-user mode refuses to start on an instance that already has several users, so that nobody reads somebody else's newspaper. Keep the login provider, or delete the other users in **Settings → Users** first. A single existing user becomes the one reader, with all their data.

**Moving to a login provider later:** set `OPERATOR_EMAILS` to your email address, configure the provider as described above, remove `SINGLE_USER_MODE` and restart. The first administrator who signs in (someone in `OPERATOR_EMAILS`, or the first person to sign in when it is empty) takes over the newspaper with its feeds, interests, saved articles and everything Curio learned. Anybody else gets a new account of their own.

## 🤖 AI provider

The compose file uses OpenAI: set `OPENAI_API_KEY` and you are done. The default model is `gpt-6-luna` (`LLM_MODEL` changes it) and embeddings use `text-embedding-3-small`.

To use another provider, or a separate one for embeddings, or none, see [Using Another LLM Provider](#using-another-llm-provider) below. All of it is set in `.env`.

## 📖 Getting Started

Sign in (in single-user mode just open Curio), then set up your newspaper in **Settings** (the gear in the header):

### 1. Configure Your Interests

Go to **Settings → AI Settings** and describe what topics interest you in **Your Interests & Preferences**:

```
I'm interested in:
- Technology and software development
- AI and machine learning breakthroughs
- Science discoveries and space exploration

Please avoid:
- Celebrity news
- Sports
```

### 2. Add Sources

Go to **Settings → RSS Feeds**. Under **Add a Source** type a site's address (`example.com`) or a feed address, and click **Find sources**: Curio looks for the site's feeds and you pick the ones to add with **Add source**.

**Popular feeds to get started:**

- Hacker News: `https://news.ycombinator.com/rss`
- Ars Technica: `https://feeds.arstechnica.com/arstechnica/index`
- The Verge: `https://www.theverge.com/rss/index.xml`

### 3. Create Categories

Go to **Settings → Categories** to create the sections of your newspaper, such as "Technology", "Science" or "Business". Each section appears in the menu under the masthead.

### 4. Read

Curio fetches feeds by itself (`RSS_FETCH_INTERVAL`, every 60 minutes by default) and the AI rates the new articles for you. To get the first articles sooner, use the fetch icon on a feed in **Settings → RSS Feeds**; administrators can also use **Fetch and process all feeds now** in **Settings → Users**. Then open **Today**: each subject appears once as a story, with its other sources listed under it. Opening or dismissing an article takes it off the front page; you find it again in its section or in **All**. Keep articles for later in **Saved**.

The more you open and vote down, the better the front page fits you. **Settings → What Curio learned** shows what Curio has learned about you and lets you correct it, and is where you enter the paid sources you subscribe to. **Settings → Appearance** sets your newspaper title, your story language and how many **Beside your interests** stories you see (Off, Few or More).

## ⚙️ Configuration

### Environment Variables

| Variable                 | Required | Default                  | Description                                                                      |
| ------------------------ | -------- | ------------------------ | -------------------------------------------------------------------------------- |
| `OPENAI_API_KEY`         | Yes      | -                        | API key of your LLM provider                                                     |
| `OPENAI_BASE_URL`        | No       | OpenAI                   | URL of another OpenAI-compatible API                                             |
| `LLM_MODEL`              | No       | `gpt-6-luna`             | Model to use                                                                     |
| `EMBEDDING_MODEL`        | No       | `text-embedding-3-small` | Embedding model; empty turns embeddings off                                      |
| `EMBEDDING_BASE_URL`     | No       | `OPENAI_BASE_URL`        | Separate API URL for embeddings                                                  |
| `EMBEDDING_API_KEY`      | No       | `OPENAI_API_KEY`         | Separate API key for embeddings                                                  |
| `SECRET_KEY`             | Yes      | -                        | Random string for JWT tokens (min 32 chars)                                      |
| `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, `OAUTH_SERVER_METADATA_URL`, `OAUTH_REDIRECT_URI` | Yes, unless single-user mode | - | Your OpenID login provider, see [Sign-in provider](#-sign-in-provider) |
| `SINGLE_USER_MODE`       | No       | `false`                  | `true`: one reader without sign-in; everybody who can reach Curio can read and change everything, see [Single-user mode](#single-user-mode) |
| `CORS_ORIGINS`           | Yes, for sign-in | `http://localhost:3000` | The address you open Curio at, e.g. `https://curio.example.com`, no trailing slash; one URL or a comma-separated list (the first one is where sign-in sends you back) |
| `COOKIE_SECURE`          | No       | `true`                   | `false` only to try Curio over plain HTTP on your own network                    |
| `OPERATOR_EMAILS`        | No       | -                        | Emails of the administrators; without it, the oldest active user                    |
| `RSS_FETCH_INTERVAL`     | No       | `60`                     | Minutes between automatic feed updates                                           |
| `FEED_FETCH_CONCURRENCY` | No       | `5`                      | Feeds fetched at the same time                                                   |
| `ALLOWED_INTERNAL_HOSTS` | No       | -                        | Hosts on your own network that feeds may use, e.g. a self-hosted RSSHub          |
| `NEWSLETTER_IMAP_HOST`, `NEWSLETTER_IMAP_PORT`, `NEWSLETTER_IMAP_USER`, `NEWSLETTER_IMAP_PASSWORD`, `NEWSLETTER_IMAP_FOLDER` | No | port `993`, folder `INBOX` | The mailbox newsletters arrive in, see [Newsletters](#newsletters) |
| `NEWSLETTER_ADDRESS`     | No       | -                        | The readers' personal addresses, with `{token}`, e.g. `curio+{token}@example.org` |
| `NEWSLETTER_CHECK_INTERVAL` | No    | `5`                      | Minutes between two checks of the newsletter mailbox                             |
| `TOPIC_SEARCH_SERVICE`   | No       | `bing`, or `searxng` with `SEARXNG_URL` | News search for topics: `bing`, `searxng` or `off`, see [Topics](#topics) |
| `SEARXNG_URL`            | No       | -                        | Address of your SearXNG instance, e.g. `http://searxng:8080`; topics then use it |
| `TOPIC_DAILY_ARTICLES`   | No       | `20`                     | New articles each topic takes per day (UTC), before the AI rates them            |
| `MAX_TOTAL_STORAGE`      | No       | `1073741824` (1 GB)      | Image folder limit in bytes; old images that saved articles don't need make room |
| `MAX_IMAGE_SIZE`         | No       | `10485760` (10 MB)       | Largest image downloaded, in bytes                                               |

### Administrators and Users

Administrators manage the users of an instance in **Settings → Users**: they see
everyone with their last sign-in, approve, deactivate, reactivate or delete users
(deleting removes all of a user's data), choose who may sign up (everyone the
login provider accepts, or only users they approve), and start cleanup and feed
updates for the whole instance. A deactivated user loses access at once.

The administrators are the users listed in `OPERATOR_EMAILS`. Without that list,
the user who signed up first (the oldest account that is still active) is the
administrator, so an existing single-user instance keeps working without changes.

### Feeds on Your Own Network

Curio refuses feed addresses on internal networks (private or loopback
addresses), also when a feed redirects there, unless the host is listed in
`ALLOWED_INTERNAL_HOSTS`. This keeps users from making the server read its own
network.

**Upgrading:** feeds on internal addresses (for example a self-hosted RSSHub)
used to work for every user. After the update they show as failing, with an
error naming `ALLOWED_INTERNAL_HOSTS`, until you add their host there, e.g.
`ALLOWED_INTERNAL_HOSTS=rsshub.home.arpa`.

### Newsletters

Readers can receive newsletters in Curio. Each reader gets a personal, secret
address under **Settings → Feeds**; they subscribe with it, read the
confirmation email in Curio and approve the sender. Its issues are then rated
and shown like any other article. Curio reads one mailbox for the whole
instance over IMAP, every few minutes; without these settings the feature is
hidden.

> ⚠️ **Use a dedicated mailbox.** Curio deletes every email addressed to a
> personal address from the mailbox once it has stored it. Emails to other
> addresses are left alone, but don't point Curio at your own inbox.

Pick the address form your mail provider supports:

- **Plus addressing** (one mailbox, `name+anything@domain` arrives in it):
  `NEWSLETTER_ADDRESS=curio+{token}@example.org`
- **Catch-all domain** (every address of a domain arrives in the mailbox):
  `NEWSLETTER_ADDRESS={token}@news.example.org`

```
NEWSLETTER_IMAP_HOST=imap.example.org
NEWSLETTER_IMAP_PORT=993            # 993: TLS; 143: STARTTLS (required)
NEWSLETTER_IMAP_USER=curio@example.org
NEWSLETTER_IMAP_PASSWORD=change-me
NEWSLETTER_IMAP_FOLDER=INBOX
NEWSLETTER_ADDRESS=curio+{token}@example.org
```

Curio only connects with encryption. Emails from senders a reader has not
approved wait for 14 days. When the mailbox cannot be read (password refused,
server unreachable, folder missing, encryption failed), administrators see a
notice in Curio until the next successful check.

### Topics

A topic is a source that is a news search: search words, a language, a region
and a site, instead of a feed. Curio sends these to a news search service once
per update (once for all readers who follow the same topic) and keeps the
articles it finds under their publisher's own name and address.

- **Bing News** (default) needs no key and no setup: the search words,
  language, region and site go to Microsoft's Bing News, which answers with
  an RSS feed of recent news. Curio keeps each article's own address and
  reads its page for the text and the picture.
- **SearXNG** is used instead when you set `SEARXNG_URL` to an instance you
  run (or `TOPIC_SEARCH_SERVICE=searxng`). Its `search.formats` setting must
  include `json`; otherwise topics show as failing with a reason saying so.
- `TOPIC_SEARCH_SERVICE=off` switches topics off: no search words leave the
  server.

Only results that contain every search word in their headline or short
text are kept (case and accents do not matter, a word also counts at the
start of a longer one, words in quotes count as one phrase), and none older
than a week; with a language chosen, results in another script are dropped.
This happens before anything is stored or rated. A search that fails shows
with its reason under the topic, and the next update tries again.

Switching the service keeps every topic as it is. Each topic takes at most
`TOPIC_DAILY_ARTICLES` new articles a day, newest first, after dropping
articles the reader already has (same address or almost the same headline);
the reader's daily AI limit applies on top.

### Using Another LLM Provider

Curio works with OpenAI-compatible APIs whose model supports JSON output. For example, DeepSeek for the articles and OpenAI for the embeddings:

```
OPENAI_BASE_URL=https://api.deepseek.com
OPENAI_API_KEY=your-deepseek-key
LLM_MODEL=deepseek-flash
EMBEDDING_BASE_URL=https://api.openai.com/v1
EMBEDDING_API_KEY=your-openai-key
```

Duplicate detection and downvote filtering need embeddings. If you have no provider for them, set `EMBEDDING_MODEL=` (empty) to turn both off.

### Customizing Your Newspaper

Go to **Settings → Appearance** to:

- Set a custom newspaper title
- Preview how your header will look

## 🔄 Updating

With Docker Compose, in the directory with `compose.yaml`:

```bash
docker compose pull
docker compose up -d
```

On Unraid, force-update the Curio container (or "Check for updates" and apply). Your data stays in the data folder and the image folder.

**Migrations run by themselves.** When the container starts, Curio brings the database to the latest version before the app starts. If a migration fails, the app does not start and the error is in the log (`docker compose logs curio`). Fix the cause or go back to the earlier image; do not delete the database file.

**Which tag.** `ghcr.io/cyberdns/curio:2` follows the stable releases of version 2 (new features and fixes, no breaking changes) and is what `compose.yaml` uses. `:1` stays on the last release of version 1. `:latest` follows every stable release, so it also moves to the next major version when there is one. `:2.0` and similar tags pin a minor version, and `2.0.0` an exact one. `:edge` (a tagged release before its notes are written) and `:dev` (every change on `main`) are for testing only. See [DOCKER.md](DOCKER.md#image-tags) and [RELEASE.md](RELEASE.md).

**Before a major version** (`:3` and later), make a [backup](#-backup) first.

## 🚚 Moving from Curio 1.x

Curio 1.x kept its data in a PostgreSQL database; Curio 2.0 keeps it in a file and needs no database container. On its first start, Curio 2.0 copies everything from PostgreSQL into the file by itself: users, feeds, articles, saved articles, settings and the rest. PostgreSQL is only read, never changed, so the last 1.x image can always start again on it.

1. **Update to the last 1.x release first**, if you have not: `docker compose pull` and `docker compose up -d` with `:1`. Curio 2.0 only copies the database of the last 1.x release and says so otherwise.

2. **Add the data folder and change the tag** in your `compose.yaml`: the image becomes `ghcr.io/cyberdns/curio:2`, and Curio gets the volume `curio-data:/app/data`. Keep the `db` service and your `.env` as they are: Curio needs them for the copy. With the compose file of 1.x, it then looks like this:

   ```yaml
   # Curio while moving from 1.x: version 2 with its data folder, and the
   # PostgreSQL database of 1.x, which Curio copies once and then leaves alone.
   services:
     db:
       image: pgvector/pgvector:pg17
       restart: unless-stopped
       environment:
         POSTGRES_USER: curio
         POSTGRES_DB: curio
         POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}
       volumes:
         - db-data:/var/lib/postgresql/data
       healthcheck:
         test: ["CMD-SHELL", "pg_isready -U curio -d curio"]
         interval: 5s
         timeout: 5s
         retries: 20

     curio:
       image: ${CURIO_IMAGE:-ghcr.io/cyberdns/curio:2}
       restart: unless-stopped
       depends_on:
         db:
           condition: service_healthy
       env_file: .env
       environment:
         POSTGRES_HOST: db
       ports:
         - "8080:8080"
       volumes:
         - curio-data:/app/data
         - curio-media:/app/media
       healthcheck:
         test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
         interval: 10s
         timeout: 5s
         start_period: 60s
         retries: 6

   volumes:
     db-data:
     curio-data:
     curio-media:
   ```

3. **Start Curio 2.0** and watch the copy:

   ```bash
   docker compose pull
   docker compose up -d
   docker compose logs -f curio
   ```

   The log lists every table with its rows in PostgreSQL and in the copy, and ends with `every table has as many rows as in PostgreSQL`. If anything goes wrong, Curio leaves no half copy behind, does not start, and the log says why and what to do; start it again once that is fixed. A warning that `/app/data` is not mapped means the copy would be lost with the next update: stop and map the folder first.

4. **Once the copy is done**, PostgreSQL is no longer used. Replace `compose.yaml` with the one in [Option 1](#option-1-docker-compose-recommended), take the `POSTGRES_` lines out of `.env`, and start again:

   ```bash
   docker compose up -d --remove-orphans
   ```

   The volume with the PostgreSQL data (`curio_db-data`, named after your directory) stays until you remove it with `docker volume rm`. Keep it while you may want to go back.

**On Unraid:** add the path for `/app/data` (step 1 of [Option 2](#option-2-unraid)) to the Curio container, change its repository to `ghcr.io/cyberdns/curio:2` and apply; keep the database container and the `POSTGRES_` variables for this first start. Once the log shows the copy, remove the `POSTGRES_` variables and the database container.

**The way back:** start the last 1.x image again with the compose file of 1.x (`ghcr.io/cyberdns/curio:1`). It uses the PostgreSQL data as it was when Curio 2.0 copied it; what changed in 2.0 since is not in it.

## 💾 Backup

Everything Curio stores is in two folders: `/app/data` (the database) and `/app/media` (downloaded images, which Curio can download again). To back up the database while Curio runs, let SQLite write a consistent copy next to it, then copy that file away:

```bash
docker compose exec curio python -c "import sqlite3; sqlite3.connect('/app/data/curio.db').backup(sqlite3.connect('/app/data/curio-backup.db'))"
docker compose cp curio:/app/data/curio-backup.db ./curio-backup.db
```

Do not copy `curio.db` itself while Curio runs: it may be in the middle of a write, and the files `curio.db-wal` and `curio.db-shm` belong to it. Stopping the container first (`docker compose stop`) and copying the whole folder is just as good. To restore, stop Curio, put the backup in place as `curio.db` (without `-wal` and `-shm` files next to it) and start Curio again.

## ❓ Troubleshooting

### Articles not appearing?

1. Make sure you've added feeds in **Settings → RSS Feeds** and that they are not marked as failing
2. Use the fetch icon on a feed there to fetch it at once (administrators: **Fetch and process all feeds now** in **Settings → Users**)
3. Describe your interests in **Settings → AI Settings**; articles are rated against them
4. Look for `LLM API error` in the log: providers retire models, then change `LLM_MODEL`

### AI features not working?

1. Verify your `OPENAI_API_KEY` is set correctly
2. Check you have credit with your AI provider
3. Administrators see AI and storage problems as a bar at the top of the front page

### Container won't start?

1. Ensure all required environment variables are set: `SECRET_KEY`, `OPENAI_API_KEY`, and either the four `OAUTH_*` values or `SINGLE_USER_MODE=true`. The log says which one is missing
2. Check `docker compose logs curio`; a failed migration or a failed copy from Curio 1.x is reported there
3. Check that port 8080 isn't in use by another application
4. Curio says in its log that it is copying the data of Curio 1.x and does not start until that works: see [Moving from Curio 1.x](#-moving-from-curio-1x). For a new installation, take the lines of the old database out of `.env`
5. The database file must be on a local disk; on a network share (NFS, SMB) SQLite may report `database is locked` or a damaged database

### Warning that the data folder is not mapped?

The log, and a bar for administrators, say that `/app/data` is not mapped: the database is inside the container and is lost when the container is replaced, e.g. by an update. Map `/app/data` to a volume or a folder of your server (see [Installation](#-installation)). To keep what is already there, first copy it out with `docker compose cp curio:/app/data ./data`, then put it into the mapped folder.

### Can't sign in?

1. The redirect URI in your login provider and `OAUTH_REDIRECT_URI` must be identical
2. Behind plain HTTP the cookies are refused: use HTTPS, see [Cookies and HTTPS](#cookies-and-https)
3. "Waiting for approval" or "deactivated" on the sign-in page means an administrator has to approve or reactivate you in **Settings → Users**

## 💰 Cost Considerations

The AI provider charges for the articles it rates. What it costs depends on the provider, the model and how many feeds you follow. `OPENAI_BASE_URL` lets you use another provider, for example OpenRouter (see `.env.example`). Check your usage with your provider.

## 🤝 Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

## 📄 License

MIT License - see [LICENSE](LICENSE) for details.

## 🙏 Acknowledgments

- Inspired by the timeless design of classic newspapers
- AI curation powered by OpenAI

---

<div align="center">

**Made with ☕ for news lovers everywhere**

[Report Bug](https://github.com/CyberDNS/curio/issues) · [Request Feature](https://github.com/CyberDNS/curio/issues)

</div>
