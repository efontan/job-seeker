# No authentication; access is limited to LAN and Tailscale

The dashboard and API have no login. The app runs on a home server (deployed with Coolify) and is reachable only from the home LAN and the owner's Tailscale network, never exposed to the internet. The Telegram bot only acts on messages from the owner's Telegram user id. If the app is ever exposed publicly, authentication must be added first.
