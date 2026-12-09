# homelab repo
fooling around with homelab stuff

Everything runs with Docker Compose from the **repo root**. The root
`compose.yaml` pulls in each module's own compose file:

| module | what it is | URL |
| --- | --- | --- |
| `pihole/` | network-wide ad blocking (DNS) | http://<VM-IP>:8080/admin |
| `dashboard/` | Flask page showing VM stats and containers | http://<VM-IP>:5002 |
| `clipboard/` | share text / files on the home network for 24h | http://<VM-IP>:5001 |
| `tailscale/` | gateway: puts sites on your tailnet or the internet | https://clipboard.<tailnet>.ts.net |

## Quick start
From the repo root:

1. Write `pihole/.env` from the example, then set `TZ` and `PIHOLE_PASSWORD`:
   ```
   cp pihole/env.example pihole/.env
   ```
2. Check the values (prints only ok / not ok, never the password):
   ```
   ./pihole/check-env.sh
   ```
3. Check that Docker Compose accepts the configuration. It stops with a clear
   error if `pihole/.env` or the password is missing:
   ```
   docker compose config -q
   ```
4. Start everything:
   ```
   docker compose up -d --build
   ```
5. Check with `docker compose ps`, then open the Pi-hole admin page at
   http://<VM-IP>:8080/admin.

To change the password later, edit `pihole/.env` and run
`docker compose up -d pihole` to recreate the container.

### If port 53 is already in use
Some distros run their own DNS stub on port 53 (`systemd-resolved` on Ubuntu).
Check with `sudo ss -lunp 'sport = :53'`. If something is there, disable its
stub listener (`DNSStubListener=no` in `/etc/systemd/resolved.conf`, then
`sudo systemctl restart systemd-resolved`).

## Ad blocking for the whole home network
1. Give the VM a fixed IP: add a DHCP reservation for it in your router, so
   its address never changes. Find the IP with `ip a`.
2. Go to your router admin page (often http://192.168.0.1) and open its
   DHCP / DNS settings.
3. Set **primary DNS** to the VM's IP.
4. Set **secondary DNS** to your router's IP or a public resolver such as
   `1.1.1.1`. Do **not** use `0.0.0.0`: if the VM reboots or Pi-hole is
   stopped, nothing in the house can resolve names. A real secondary means a
   few ads may slip through, but the internet keeps working.
5. Reconnect a device (or renew its DHCP lease) and check that queries show
   up in the Pi-hole admin page.

## Dashboard
Shows CPU, memory, disk and uptime, and lets you start / stop / restart
containers. It mounts the Docker socket, which is root-level access to the
VM, and has no login: keep it on your home network only.

## Clipboard
Drop a bit of text or a file at http://<VM-IP>:5001 and anyone on the home
network can open the page and copy or download it. Every item deletes itself
after 24 hours (`CLIPBOARD_TTL_HOURS`), and uploads are capped at 100 MB
(`CLIPBOARD_MAX_UPLOAD_MB`); both are set in `clipboard/compose.yaml`.
Items are stored in the `clipboard-data` Docker volume, so they survive restarts.

**Photos from a phone:** tap **Photos** and pick from your photo library or
camera roll (several at once is fine). JPEG, PNG, GIF and WebP photos show a
preview; on an iPhone, long-press a preview and choose *Save to Photos* to
put it in your camera roll. iPhones normally convert HEIC photos to JPEG when
uploading; any that arrive as HEIC are kept as a normal download without a preview.
The 100 MB limit is per upload, so pick fewer photos at once if you hit it.

There is no login: don't expose port 5001 to the internet, and keep
`AllowFunnel` set to `false` in `tailscale/serve/clipboard.json`. It also works from
a terminal:
```
curl --form-string text='hello' http://<VM-IP>:5001/text
curl -F file=@photo.jpg http://<VM-IP>:5001/file
```

## Tailscale gateway (reaching sites from anywhere)
Each site gets a small Tailscale container that joins your tailnet as its own
machine, with its own HTTPS address. No router ports are opened and your home
IP stays hidden. Each site has a file in `tailscale/serve/` that decides who
can reach it:

- `"AllowFunnel": ... false`: **private**. Only devices logged in to your
  Tailscale account can open it, from anywhere. The clipboard uses this.
- `"AllowFunnel": ... true`: **public (Funnel)**. Anyone on the internet can
  open it. Only use this for a site that is safe for strangers, or has its
  own login.

### One-time setup
1. Make a free account at https://login.tailscale.com and install Tailscale
   on your phone / laptop, so they're on the tailnet.
2. In the admin console, open **DNS** and turn on **MagicDNS** and
   **HTTPS Certificates**.
3. Open **Access controls** and add these to the policy file (merge them
   into the existing sections):
   ```
   "tagOwners": { "tag:web": ["autogroup:admin"] },
   "nodeAttrs": [ { "target": ["tag:web"], "attr": ["funnel"] } ],
   ```
   `tagOwners` lets the sidecars use the `tag:web` tag. `nodeAttrs` lets them
   use Funnel; a site is still only public if its serve file says so.
4. Open **Settings → Keys**, make an auth key that is **Reusable** with the
   tag **tag:web**, then:
   ```
   cp tailscale/env.example tailscale/.env
   ```
   and paste the key into `tailscale/.env`. Never commit that file.
5. `docker compose up -d`, then check `docker compose logs ts-clipboard`.
   The clipboard is at `https://clipboard.<your-tailnet>.ts.net` (the full
   name is in the admin console's Machines list). The first visit can take a
   few seconds while the HTTPS certificate is issued.

### Adding another site
Copy the `ts-clipboard` block in `tailscale/compose.yaml` (rename `TS_HOSTNAME`,
the container and the volume), and copy `serve/clipboard.json` with
`Proxy` pointing at the new site's container name and port. Funnel only
works on port 443, 8443 or 10000.

### Moving to another machine
Copy the repo and `tailscale/.env`, run `docker compose up -d` there, and
stop it here. Remove the old machines in the admin console first, so the new
ones get the same names.

## Development
Each Python module has its own tests:
```
cd dashboard   # or clipboard
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pytest
```
GitHub Actions runs the tests and `docker compose config` on every push and
pull request (`.github/workflows/ci.yml`).
