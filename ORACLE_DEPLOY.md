# M.I.K.E. — Oracle Cloud (OCI) deployment runbook

**Decisions recorded for this runbook**

- Host: one OCI VM, x86 flex shape (`VM.Standard.E5.Flex`), 4 OCPU / 24 GB RAM, 100 GB boot volume.
- TLS: option B. The OCI Load Balancer terminates TLS on 443 and forwards HTTPS to Caddy on 8443.
- The stack stays a single Docker Compose deployment. OKE is out of scope.
- No application code changes. This is an environment choice; the Compose file, Caddyfile and ports stay as they are.

**Why these sizes**

- `BUILD_VERIFICATION.md` §0 asks for ≥ 4 CPU cores and ≥ 8 GB free disk for the build.
- `OLLAMA_MODEL=llama3.1:8b` and `MIKE_BUILDER_LLM_MODEL=qwen2.5-coder:7b` need about 5 GB each. Ollama keeps one model loaded (`OLLAMA_MAX_LOADED_MODELS=1`), so 24 GB leaves headroom for Postgres, Chroma, n8n and the 16 API services.
- 100 GB holds the images, the model weights and the `/mike/data` tree.

**What this runbook assumes**

- You own a domain name, for example `mike.example.com`.
- You have an OCI tenancy and a compartment where you may create network and compute resources.
- You can reach the VM over SSH from your workstation.
- The repo is cloned from `https://github.com/Motteo1/M.I.K.E.`.

---

## 0. Console layout used below

| Console path | What you create |
|---|---|
| Networking → Virtual Cloud Networks | VCN, subnets, gateways, route tables, security lists |
| Compute → Instances | the VM |
| Networking → Load Balancers | the public load balancer |
| Networking → DNS zones (or your registrar) | the `A` record |

---

## 1. Network

Create one VCN with the wizard, then adjust:

| Item | Value |
|---|---|
| VCN CIDR | `10.0.0.0/16` |
| Public subnet | `mike-public`, `10.0.1.0/24`, regional |
| Internet gateway | `mike-igw`, attached to the VCN |
| Route table `mike-public-rt` | `0.0.0.0/0` → `mike-igw` |
| NAT gateway | not needed with this layout |

The VM sits in the public subnet but gets **no inbound traffic except SSH and the LB**.

The stricter alternative is a private subnet with a NAT gateway and a bastion. It adds steps and does not change the TLS design. This runbook uses the public subnet with tight rules.

### 1.1 Security list `sl-lb`

| Direction | Source / destination | Protocol / port | Why |
|---|---|---|---|
| Ingress | `0.0.0.0/0` | TCP 443 | public HTTPS |
| Egress | `10.0.1.0/24` | TCP 8443 | health checks and traffic to the VM |

### 1.2 Security list `sl-vm`

| Direction | Source / destination | Protocol / port | Why |
|---|---|---|---|
| Ingress | `<your-public-ip>/32` | TCP 22 | SSH only from you |
| Ingress | `10.0.1.0/24` | TCP 8443 | Caddy, reached only from inside the subnet |
| Ingress | `10.0.1.0/24` | ICMP 3,4 | path MTU (optional, helps large uploads) |
| Egress | `0.0.0.0/0` | all | image pulls, package installs, `api.telegram.org` |

Do not add an ingress rule for 8443 from `0.0.0.0/0`. That would bypass the load balancer.

`docker` publishes 8443 on all host interfaces and writes its own iptables rules. The security list is the real boundary here. If you also want a host firewall, add the rule in the `DOCKER-USER` chain, not in `ufw` alone:

```bash
sudo iptables -I DOCKER-USER -p tcp --dport 8443 ! -s 10.0.1.0/24 -j DROP
sudo apt install -y iptables-persistent
sudo netfilter-persistent save
```

---

## 2. Compute instance

Create the instance:

| Field | Value |
|---|---|
| Image | Canonical Ubuntu 24.04 (x86_64) |
| Shape | `VM.Standard.E5.Flex` |
| OCPUs | 4 |
| Memory | 24 GB |
| Boot volume | 100 GB, default VPUs |
| Subnet | `mike-public` |
| Public IPv4 | assign one, keep it (reserve it if you plan to reuse the IP) |
| SSH key | your public key |

After it boots, log in:

```bash
ssh ubuntu@<vm-public-ip>
```

Add swap. The image build is the memory peak:

```bash
sudo fallocate -l 8G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

Check the clock and the kernel:

```bash
timedatectl
uname -m          # must print x86_64
```

---

## 3. Host packages

### 3.1 Docker Engine and the Compose plugin

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu
```

Log out and back in, then check:

```bash
docker version
docker compose version      # v2.x
docker info >/dev/null && echo docker-ok
```

### 3.2 Tools the scripts use

```bash
sudo apt-get install -y git bash openssl make python3 curl
```

`uv` and the Python packages come from the project bootstrap in step 5.

---

## 4. Repository and dependencies

```bash
sudo mkdir -p /opt/mike
sudo chown ubuntu:ubuntu /opt/mike
git clone https://github.com/Motteo1/M.I.K.E..git /opt/mike
cd /opt/mike
```

Run the bootstrap **without** the stack step. The stack needs the secrets from step 6 first:

```bash
SKIP_DOCKER=1 ./scripts/bootstrap.sh
```

What this does:

1. installs missing system packages,
2. installs `uv` into `~/.local/bin` if absent,
3. runs `uv sync --frozen --extra dev --extra docker` (creates `.venv/`),
4. runs the no-Docker test suite as a self-check.

Expected end state: `.venv/bin/python -c "import mike_common"` exits 0.

If you prefer to do it by hand:

```bash
uv sync --frozen --extra dev --extra docker
```

---

## 5. Secrets, environment, database and admin user

### 5.1 Create the secrets and the data tree

```bash
cd /opt/mike
sudo bash setup.sh
```

`setup.sh` must run as root (it checks `EUID`). It does this:

1. creates the system users `kbuser` (10002) and `mikebuild` (10003),
2. creates `/mike/data/*` and `/mike/builder-workspace` with the modes from `ARCHITECTURE.md` §1.4/§4.6,
3. copies `env.example` to `env.runtime` (only if absent),
4. writes 17 Docker secret files under `docker/secrets/`, mode 0600, never echoing values:
   `postgres_password`, `postgres_app_user_password`, `database_url`, `internal_service_hmac_key`, `mike_automation_token`, `builder_api_shared_secret`, `docker_proxy_token_secret`, `search_api_keys_tavily`, `search_api_keys_newsapi`, `weather_api_key`, `telegram_bot_token`, `google_calendar_client_secret`, `smtp_host`, `smtp_port`, `search_transport_url`, `n8n_encryption_key`, plus the JWT RS4096 pair and the Caddy TLS pair,
5. starts `db` and `chroma`, waits for `pg_isready`, and runs `alembic upgrade head` against the `database_url` secret,
6. prompts for an admin username and a password of at least 12 characters, hashes it with Argon2id, and enrols TOTP.

Save the TOTP provisioning output (ASCII QR and `admin-totp.png`) off the host. You need it to log in.

Check the result:

```bash
sudo ls -l /opt/mike/docker/secrets | head -25
sudo stat -c '%a %n' /opt/mike/docker/secrets/* | sort | uniq -c
```

Every secret file must be `600`. The directory must be `700`.

### 5.2 Fill the operator-supplied secrets

`setup.sh` creates empty stubs on purpose. The stack starts without them, but some features stay off.

The Telegram token is **required for the smoke check to pass**. `smoke.sh` runs `up --wait`; the bot is unhealthy while the token is a placeholder (`GREEN_LIGHT_CHECKLIST.md` item 7).

```bash
cd /opt/mike
read -rsp 'Telegram bot token: ' TG; printf '%s' "$TG" \
  | sudo tee docker/secrets/telegram_bot_token >/dev/null; unset TG
sudo chmod 600 docker/secrets/telegram_bot_token
sudo test -s docker/secrets/telegram_bot_token && echo telegram-token-set
```

Repeat the same pattern for any of these you use:

| Secret file | Service |
|---|---|
| `search_api_keys_tavily` | web search |
| `search_api_keys_newsapi` | news digest |
| `weather_api_key` | weather digest |
| `google_calendar_client_secret` | calendar sync (OAuth client JSON) |

Example:

```bash
read -rsp 'Tavily key: ' K; printf '%s' "$K" | sudo tee docker/secrets/search_api_keys_tavily >/dev/null; unset K
sudo chmod 600 docker/secrets/search_api_keys_tavily
```

### 5.3 Check `env.runtime`

Open `/opt/mike/env.runtime` and confirm:

| Key | Expected |
|---|---|
| `MIKE_API_PUBLIC_PORT` | `8443` |
| `MIKE_ALLOW_REGISTRATION` | `false` |
| `MIKE_DIAG_AUTOFIX` | `false` |
| `TZ` | your zone, for example `Europe/Berlin` |
| `N8N_HOST` | `mike.example.com` |
| `N8N_WEBHOOK_URL` | `https://mike.example.com/` |

`N8N_WEBHOOK_URL` is used for links inside the product, not for ingress. Set it to the address a user can open: the public 443 URL. Port 8443 stays inside the VCN.

Do not put secret values in `env.runtime`. Secrets live only in `docker/secrets/` (`ARCHITECTURE.md` §4.8).

---

## 6. Build and start the stack

Before the build, run the preflight check. It reads the host shape, the tools, the repository, `env.runtime`, the Docker secret files and the rendered Compose file. It changes nothing:

```bash
cd /opt/mike
bash scripts/oci_preflight.sh
```

Pass: the last line starts with `READY`. Each `FAIL` line names the runbook step to fix. A `WARN` line does not block the build.

Run the build inside `tmux` or `screen`. The first build takes a long time on 4 OCPUs:

```bash
sudo apt-get install -y tmux
tmux new -s mike
cd /opt/mike
bash scripts/smoke.sh
```

`scripts/smoke.sh` does the whole gate in order:

1. starts the local registry and waits for `/v2/`,
2. builds `mike-base:local` and every image under `docker/services/*/`,
3. runs `docker compose up -d --wait --wait-timeout 600`,
4. probes `GET /startup` on all 16 `mike/*` Python services,
5. probes Caddy `/health`, n8n `/healthz` and the registry `/v2/`,
6. tags and pushes `mike-base:local` to `localhost:5000` and checks the catalog.

Expected last line: `SMOKE PASS — every container healthy; registry round-trip OK`.

If the wait times out, read the reason before retrying:

```bash
docker compose ps -a
docker compose logs --tail 60 telegram-bot
docker compose logs --tail 60 api-gateway
```

The usual cause on a fresh host is a missing or placeholder secret, and the next cause is a slow image pull.

For later restarts, use:

```bash
docker compose up -d --wait         # start
docker compose ps                   # state
docker compose down                 # stop, volumes kept
```

Do not use `down -v` unless you mean to delete the database.

---

## 7. Certificate for the public hostname

The load balancer needs a CA-issued certificate. Caddy keeps its self-signed pair for the internal hop.

Get a certificate with a DNS challenge. Run this on your workstation, not on the VM, so the DNS record stays under your control:

```bash
sudo apt-get install -y certbot        # or brew install certbot
sudo certbot certonly --manual --preferred-challenges dns -d mike.example.com
```

Add the TXT record certbot prints. When it finishes, you have:

| File | Use |
|---|---|
| `/etc/letsencrypt/live/mike.example.com/fullchain.pem` | certificate chain → LB "SSL certificate" |
| `/etc/letsencrypt/live/mike.example.com/privkey.pem` | private key → LB "Private key" |

Copy them to your workstation with `scp` if you ran certbot elsewhere. Renewal is manual with this method; set a calendar reminder at 60 days and repeat this section, then update the LB certificate.

---

## 8. Load balancer

### 8.1 Create it

| Field | Value |
|---|---|
| Name | `mike-lb` |
| Visibility | Public |
| Shape | Flexible, minimum 10 Mbps, maximum 10 Mbps |
| Subnet | `mike-public` |
| Public IP | reserve one |
| Security list | `sl-lb` |

The flexible load balancer is billed hourly. Check the current price list for your region before you create it.

### 8.2 Add the certificate

Load balancer → **Certificates** → **Add certificate**:

| Field | Value |
|---|---|
| Certificate name | `mike-public-cert` |
| SSL certificate | paste `fullchain.pem` |
| Private key | paste `privkey.pem` |
| CA certificate | paste `chain.pem` if your CA provides it separately; otherwise leave blank |

### 8.3 Backend set

Load balancer → **Backend sets** → **Create backend set**:

| Field | Value |
|---|---|
| Name | `mike-backends` |
| Policy | Weighted Round Robin |
| Health check protocol | HTTPS |
| Health check port | 8443 |
| URL path | `/health` |
| Expected status | 200 |
| Interval / timeout / retries | 10000 ms / 3000 ms / 3 |
| **Use SSL** | on |
| Certificate | `mike-public-cert` (the LB presents it as a client certificate; Caddy ignores it) |
| Verify peer certificate | **off** |
| Protocol | TLSv1.2 and TLSv1.3 |

Why verification is off: Caddy presents the self-signed `CN=mike.local` pair that `setup.sh` generates (`SAN=mike.local,localhost,127.0.0.1`). The hop never leaves the VCN. If you want strict verification, upload `docker/secrets/caddy/cert.pem` as a second LB certificate and use it as the CA, then turn verification on. The certificate has no SAN for the VM IP, so a hostname mismatch can still fail. Off is the supported path for this project.

Add the backend:

| Field | Value |
|---|---|
| Backend name | `mike-vm` |
| IP address | the VM private IP (`10.0.1.x`) |
| Port | 8443 |
| Weight | 1 |

### 8.4 Listener

Load balancer → **Listeners** → **Create listener**:

| Field | Value |
|---|---|
| Name | `mike-https` |
| Protocol | HTTPS |
| Port | 443 |
| Certificate | `mike-public-cert` |
| Backend set | `mike-backends` |
| SSL protocols | TLSv1.2, TLSv1.3 |
| Idle timeout | 1800 s (the maximum) |

Set the idle timeout to 1800 s. The chat sends one request and waits for the model answer. A short timeout can cut a long answer with a `504`.

Wait until the backend set shows **OK** for both health status and the listener shows **Active**.

---

## 9. DNS

Create an `A` record at your registrar or in OCI DNS:

| Name | Type | Value | TTL |
|---|---|---|---|
| `mike` | A | the LB reserved public IP | 300 |

Check propagation from your workstation:

```bash
dig +short mike.example.com
# must print the LB public IP
```

---

## 10. Checks that prove the stack is up

Run these in order. Stop at the first failure.

### 10.1 Containers

On the VM:

```bash
cd /opt/mike
docker compose ps --format 'table {{.Name}}\t{{.Status}}'
```

Pass: every row contains `Up` and, where a health check exists, `(healthy)`. No row says `Restarting`, `Exited` or `unhealthy`.

### 10.2 In-stack health probes

```bash
cd /opt/mike
bash scripts/smoke.sh --skip-build
```

Pass: exit code 0 and the final line `SMOKE PASS`. This re-probes all 16 `/startup` endpoints, Caddy `/health`, n8n `/healthz`, the registry and the registry round-trip.

### 10.3 Load balancer health

```bash
oci lb backend-set-health get \
  --load-balancer-id <lb-ocid> \
  --backend-set-name mike-backends \
  --query 'data."status"' --raw-output
```

Pass: `OK`. In the console the backend set shows **OK** and the listener shows **Active**.

### 10.4 Public HTTPS through the balancer

From your workstation:

```bash
curl -sS -o /dev/null -w 'health=%{http_code}\n' https://mike.example.com/health
# health=200

curl -sS https://mike.example.com/health
# ok
```

Pass: `200` and `ok`. A TLS error here means the LB certificate or the DNS record is wrong, not the app.

### 10.5 Certificate chain and dates

```bash
echo | openssl s_client -connect mike.example.com:443 -servername mike.example.com 2>/dev/null \
  | openssl x509 -noout -issuer -subject -dates
```

Pass: the issuer is your CA, the subject is `CN=mike.example.com`, and `notAfter` is in the future. No `verify error` line appears.

### 10.6 The UI is served and reaches the gateway

```bash
curl -sS https://mike.example.com/ | grep -c 'id="root"'
# 1

curl -sS -o /dev/null -w 'auth=%{http_code}\n' https://mike.example.com/auth/telegram
# auth=401

curl -sS -o /dev/null -w 'api=%{http_code}\n' https://mike.example.com/api/v1/tasks
# api=401
```

Pass: `1`, `auth=401` and `api=401`.

- `1` proves Caddy serves the built SPA.
- `401` proves Caddy forwarded the request to the gateway. A `200` would mean Caddy answered with the SPA file, and `404` would mean the gateway has no such route.
- `/auth/telegram` is the route the Settings → Telegram card calls. It lives at the gateway root, not under `/api`.

The UI needs no build change for Oracle. `ui/src/api.ts` addresses every call as `/api/...` or `/auth/...` on the same origin, and Caddy serves the SPA and proxies both prefixes on the same port. A bundle built for `mike.local:8443` therefore works at `https://mike.example.com`.

Now use a browser at `https://mike.example.com/`:

1. The login page loads with no certificate warning.
2. Sign in. In DevTools → Network, the request to `/auth/login` is `https://mike.example.com/auth/login` with status `200`.
3. Settings → Telegram shows **Not linked**, and **Create link code** answers with a code.
4. The console shows no mixed-content warning.

Pass: all four steps succeed. A blocked request with `CORS` in the console means the page and the API are on different origins; on this design they must share one.

### 10.7 Authenticated API call

Use the admin account from step 5.1 and a current TOTP code:

```bash
TOKEN=$(curl -sS -X POST https://mike.example.com/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<password>","totp_code":"<6 digits>"}' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')

curl -sS -o /dev/null -w 'api=%{http_code}\n' \
  -H "Authorization: Bearer $TOKEN" \
  https://mike.example.com/api/v1/tasks
```

Pass: `api=200`. A `401` means the login step failed; a `502` means the LB reached nothing healthy.

### 10.8 The VM is not directly reachable

From your workstation:

```bash
curl -m 5 -sS -o /dev/null -w '%{http_code}\n' https://<vm-public-ip>:8443/health || echo blocked
```

Pass: the request times out or is refused. If it returns `200`, the `sl-vm` rule for 8443 is too open.

### 10.9 Telegram channel

In Telegram, open your bot and send `/status`. Pass: it answers with the linked state. Then open Settings → Telegram in the UI, create a link code, and send `/link <code>` to the bot. Pass: the UI shows **Linked** on the next refresh.

### 10.10 Optional: offline drill

```bash
cd /opt/mike
bash scripts/offline_drill.sh
```

Pass: exit 0, core-4 checks true, egress restored. This cuts egress through the compose networks, so the LB stays up but the app cannot reach the internet during the drill.

---

## 11. Operations

| Task | Command |
|---|---|
| Start | `docker compose up -d --wait` |
| Stop | `docker compose down` |
| State | `docker compose ps` |
| Logs | `docker compose logs -f api-gateway` |
| Rotate every generated credential | `sudo bash setup.sh rotate-secrets`, then `bash scripts/smoke.sh --skip-build` |
| Backup now | `sudo make backup` (writes to `/mike/data/backups`, age-encrypted and signed) |
| Restore | `sudo make restore GEN=<timestamp-dir>` |
| Migrate | `uv run --frozen alembic upgrade head` (runs against the `database_url` secret) |

Backups: keys live in `docker/secrets/` (`age_backup_private_key`, `backup_ed25519_key`). Copy them **off the host** and keep them safe. Without them a backup cannot be restored. Keep `/mike/data` on the boot volume, or move it to a separate block volume with `/etc/fstab`; snapshots of that volume are your second copy.

Reboot test once, before you call the deployment finished:

```bash
sudo reboot
# after it is back
docker compose ps
```

All services use `restart: unless-stopped` or an equivalent policy, so the stack must return on its own.

---

## 12. Known limits of this design

1. **One VM, no high availability.** The load balancer improves TLS handling, not uptime. A stopped VM is a full outage.
2. **Manual certificate renewal.** The DNS-challenge certificate does not renew itself. Repeat step 7 at 60 days.
3. **Load balancer cost.** The flexible LB is billed hourly even when idle.
4. **Placeholder Telegram token blocks `up --wait`.** Fill the token before the first `smoke.sh` run.
5. **e5.flex capacity.** If the shape is unavailable in your availability domain, try another AD or another x86 flex shape with the same OCPU and memory.
6. **Builder containers run on the host daemon.** The VM kernel must allow the hardened seccomp profile in `docker/security/builder-sandbox-profile.json`. Ubuntu 24.04 does.
7. **No IPv6.** The compose networks are IPv4 only.
8. **The audit log records the proxy address, not the browser address.** The gateway sees Caddy (`172.20.0.10`) as its peer, and it does not read `X-Forwarded-For` from the load balancer. Login and refresh records therefore show one address for all users. Do not use the login log to tell users apart by IP.
