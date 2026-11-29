# LoogikaBot

Minimal Discord music bot skeleton using `discord.py`, `yt-dlp`, and `ffmpeg`.

## Setup

1. Install Python 3.11+.
2. Install `ffmpeg` and make sure `ffmpeg.exe` is available in `PATH`.
3. Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

4. Copy `.env.example` to `.env` and fill in:

```env
DISCORD_TOKEN=your_bot_token
DISCORD_GUILD_ID=your_test_server_id
```

5. Run:

```powershell
python bot.py
```

> [!IMPORTANT]
> **Silent voice / no audio with `discord.py 2.7.1`:** `requirements.txt` pins `davey>=0.1.0,<0.2.0`. Newer `davey>=0.2.0` releases have a DAVE E2EE key-transition issue with `discord.py 2.7.1` where the green speaking ring lights up in Discord, but listeners hear silence. Keep `davey` on `0.1.x` (tested with `0.1.7`).
>
> **YouTube `403 Forbidden` on VPS/datacenter IPs:** `yt-dlp` HTTP headers are forwarded to `ffmpeg`, and the fallback strategy automatically retries using `web_safari` / `android` YouTube player clients if the primary `opus` stream fails to start.

## Docker Compose

The runtime image contains Python, FFmpeg, Deno, and the yt-dlp EJS components.
This resolves the missing JavaScript runtime warning (`z2`) inside the container.

Build and start the bot:

```powershell
docker compose up --build -d
```

View logs:

```powershell
docker compose logs -f bot
```

Stop the bot:

```powershell
docker compose down
```

Grafana is available at [http://127.0.0.1:3000](http://127.0.0.1:3000).
The default username is `admin`; set `GRAFANA_ADMIN_PASSWORD` in `.env`.

The observability pipeline is:

```text
bot JSON stdout -> Docker logs -> Grafana Alloy -> Loki -> Grafana
```

Only containers with the `observability.logs=true` label are collected. Loki
keeps logs for seven days. Grafana, Loki, and Alloy data is persisted in Docker
volumes.

Useful Loki queries in Grafana Explore:

```logql
{compose_service="bot"}
{compose_service="bot", level="ERROR"}
{compose_service="bot", error_code="z4"}
{compose_service="bot", event="track.search.completed"} | json
```

On a VPS, port `3000` remains bound to localhost. Access it through an SSH
tunnel or place an authenticated HTTPS reverse proxy in front of Grafana.

Before VPS deployment, run the read-only audit script:

```bash
bash scripts/vps-audit.sh
```

The optional systemd unit in `deploy/loogikabot.service` starts the complete
Compose stack from `/opt/loogikabot` after reboot.

After cloning the repository and creating `.env`, deploy with:

```bash
bash scripts/vps-deploy.sh
```

The Dockerfile uses two stages:

- `builder` installs Python dependencies and downloads Deno
- `runtime` contains only the application runtime, FFmpeg, Deno, and certificates

The real `.env` file is passed by Compose at runtime and is excluded from the
Docker build context.

## Commands

- `/play query` - play a track or add it to the queue
- `/skip` - skip the current track
- `/pause` - pause playback
- `/resume` - resume playback
- `/stop` - stop playback and clear the queue
- `/effect preset` - set `normal`, `phone`, `crushed`, or `radio` for upcoming tracks
- `/queue` - show the current queue
- `/now-playing` - show the current track, requester, and status
- `/leave` - disconnect the bot

When a track starts playing, the bot posts a **Playing** embed showing who requested it and an interactive **Skip** button (usable by members in the same voice channel).

### Slash-command synchronization

- Set `DISCORD_GUILD_ID` for instant guild-scoped command updates during development or on a dedicated server.
- Leave `DISCORD_GUILD_ID` empty for global commands.
- `DISCORD_CLEAR_STALE_COMMANDS=true` (default) automatically clears stale commands from the opposite scope (global vs guild) so users do not see old or duplicate commands.
- The bot owner can also run `@LoogikaBot sync [auto|guild|global|clear]` to force a resync or wipe stale commands.

`query` can be a YouTube URL or search text. A direct URL is queued immediately.
Text search returns up to ten YouTube video candidates in an embed; the user
chooses one from the dropdown before the bot joins voice and queues it.

## Project structure

- `bot.py` - application entry point
- `loogika/bot.py` - bot lifecycle and extension loading
- `loogika/cogs/` - flat slash commands
- `loogika/music/` - track extraction, queues, and playback
- `Dockerfile` - two-stage production image
- `compose.yaml` - local and VPS container orchestration
- `observability/` - Alloy, Loki, and provisioned Grafana configuration
- `docs/known-issues.md` - stable descriptions of z1-z5
- `docs/yt-dlp-options.md` - yt-dlp option rationale and future candidates
- `scripts/vps-audit.sh` - compact read-only VPS environment report
- `scripts/vps-deploy.sh` - validate, build, and start the VPS Compose stack
- `deploy/loogikabot.service` - optional Compose autostart unit for VPS
- `docs/vps-deployment.md` - VPS deployment and verification runbook

## Discord Developer Portal

Enable these OAuth2 scopes when inviting the bot:

- `bot`
- `applications.commands`

Bot permissions needed for this skeleton:

- Connect
- Speak
