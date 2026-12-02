# Tailscale private HTTPS setup

Goal: reach SARA AI over HTTPS from your own devices, with no domain purchase and no public
exposure. Caddy keeps listening on plain HTTP `:80`; Tailscale terminates TLS in front of it.

## 1. Install and sign in

Install Tailscale on the home server from <https://tailscale.com/download> and sign in.
Repeat on the phone/laptop you will use.

```bash
tailscale status
tailscale ip -4
```

## 2. Enable MagicDNS and HTTPS certificates

In the Tailscale admin console:

1. **DNS** → enable **MagicDNS**.
2. **DNS** → enable **HTTPS Certificates** for the tailnet.

Your machine's DNS name looks like `sara-pc.tail1234.ts.net`. Read it exactly:

```bash
tailscale status --json | grep -i dnsname
```

Do not invent a hostname — use the value Tailscale reports, lower-cased and without the
trailing dot.

## 3. Keep Caddy on HTTP

In `.env.production`:

```dotenv
CADDY_SITE_ADDRESS=:80
```

`docker compose --env-file .env.production up -d` after any change.

## 4. Serve HTTPS with Tailscale

```bash
# Proxy the tailnet HTTPS endpoint to Caddy on loopback.
tailscale serve --bg --https=443 http://127.0.0.1:80

# Confirm what is being served
tailscale serve status
```

Open `https://sara-pc.tail1234.ts.net` from another signed-in device. The certificate is
issued by Tailscale for the `*.ts.net` name.

> `tailscale serve` proxies only to this machine over the tailnet. To expose the service to
> the public internet you would use `tailscale funnel`, which is **not** recommended here.

## 5. Set the browser origin

The exact HTTPS origin must be allowed by the backend for CORS and cookie refresh:

```dotenv
PROD_CORS_ORIGINS=https://sara-pc.tail1234.ts.net
```

Restart the stack. Sign-in sets a `Secure` refresh cookie because the request arrives over
HTTPS (Caddy sees `X-Forwarded-Proto: https`).

## 6. Invite users

In the admin console, invite members to the tailnet, or share the machine if your plan
supports it. Each user then:

1. Installs Tailscale and signs in.
2. Opens the HTTPS URL.
3. Registers; the administrator approves the account in **Admin → Users**.

## 7. Verification

```bash
curl -fsS https://sara-pc.tail1234.ts.net/healthz
curl -fsS https://sara-pc.tail1234.ts.net/readyz
tailscale serve status
```

In a browser: sign in, send a streaming chat message, upload a file, reload the page and
confirm the conversation persists.

## Notes and troubleshooting

- If the URL does not resolve, confirm MagicDNS and HTTPS certificates are enabled and that
  the client is connected to the same tailnet.
- If refresh returns 403, `PROD_CORS_ORIGINS` does not exactly match the URL (scheme, host,
  port).
- `tailscale serve reset` removes the proxy if you need to reconfigure.
- Do not forward ports 80/443 on the router for Tailscale access; the tailnet is private.
  Firewall rules can restrict the host to the Tailscale interface.
- For a future public domain, set `CADDY_SITE_ADDRESS` to the domain and use Caddy's
  automatic HTTPS instead; the application needs no code changes, only `PROD_CORS_ORIGINS`.
