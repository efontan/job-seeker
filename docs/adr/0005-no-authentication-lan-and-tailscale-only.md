# No authentication; access is limited to LAN and Tailscale

The dashboard and API have no login. The app runs on a home server (deployed with Coolify) and is reachable only from the home LAN and the owner's Tailscale network, never exposed to the internet. The Telegram bot only acts on messages from the owner's Telegram user id. If the app is ever exposed publicly, authentication must be added first.

Being unreachable from the internet does not stop web pages the owner opens, which run inside the network. So the API only answers to localhost, IP addresses and the host names in `ALLOWED_HOSTS` (against DNS rebinding), and refuses changes requested by other origins (against cross-site requests).
