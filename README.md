# homelab repo
fooling around with homelab stuff

Everything runs with Docker Compose from the **repo root**. The root
`compose.yaml` pulls in each module's own compose file:

| module | what it is | URL |
| --- | --- | --- |
| `pihole/` | network-wide ad blocking (DNS) | http://<VM-IP>:8080/admin |
| `dashboard/` | Flask page showing VM stats and containers | http://<VM-IP>:5000 |
| `clipboard/` | share text / files on the home network for 24h | http://<VM-IP>:5001 |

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

There is no login: don't expose port 5001 to the internet. It also works from
a terminal:
```
curl --form-string text='hello' http://<VM-IP>:5001/text
curl -F file=@photo.jpg http://<VM-IP>:5001/file
```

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
