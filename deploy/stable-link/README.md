# One link that does not change

The portal on the college hub is reached through a Cloudflare quick tunnel. A quick tunnel
needs no account and no domain. But each time `cloudflared` starts, it picks a new random
address (`https://<words>.trycloudflare.com`). Every time the hub restarts, the link has to
be sent to everyone again.

This folder holds a small Cloudflare Worker that fixes that. It gives one address that never
changes:

```
https://edurev-link.<your-subdomain>.workers.dev
```

Anyone who opens that address is sent on to the tunnel that is running now. On the hub,
`scripts/stable_link.py run` starts the tunnel. Each time the tunnel gets a new address, the
script tells the Worker.

```
visitor ──> edurev-link.<sub>.workers.dev ──302──> <words>.trycloudflare.com ──> serve.py on the hub
                        ^                                                          |
                        └─────── signed "the portal is now at ..." ────────────────┘
                                     (scripts/stable_link.py run)
```

It costs nothing. Cloudflare's free plan covers it, and no card is needed.

## One-time setup (on the laptop, about 10 minutes)

You need a free Cloudflare account (https://dash.cloudflare.com/sign-up) and Node.js, which
is already installed for the frontend. Run these in a terminal at the repository root.

1. **Make the shared key.** This writes `~/.edurev-link` (on Windows,
   `C:\Users\<you>\.edurev-link`). Only you can read it.

   ```
   python scripts/stable_link.py new-key
   ```

2. **Sign in to Cloudflare and make the storage for the current address.**

   ```
   cd deploy/stable-link
   npx wrangler login
   npx wrangler kv namespace create LINK
   ```

   The last command prints an `id`. Copy it into `wrangler.toml` in place of
   `REPLACE_WITH_KV_NAMESPACE_ID`.

3. **Deploy the Worker.** On the first deploy, wrangler may ask you to choose a
   `workers.dev` subdomain. It prints the Worker's address at the end.

   ```
   npx wrangler deploy
   ```

4. **Give the Worker the key.** The key goes through the pipe and is never shown on screen.

   ```
   python ../../scripts/stable_link.py show-key | npx wrangler secret put LINK_KEY
   ```

5. **Save the Worker's address in the key file.**

   ```
   python ../../scripts/stable_link.py set-url https://edurev-link.<your-subdomain>.workers.dev
   ```

6. **Put the key file and the script on the hub.**
   - Upload `scripts/stable_link.py` to `~/edurev-nomination/scripts/`.
   - Upload `.edurev-link` from your user folder. The Jupyter file browser hides names that
     start with a dot, so upload it as `edurev-link.txt`. Then, in a hub terminal:

     ```
     mv ~/edurev-link.txt ~/.edurev-link && chmod 600 ~/.edurev-link
     ```

   Do not commit this file and do not send it to anyone. Anyone who has it can point the
   link at a tunnel of their own.

## Every time the hub starts

This replaces the terminal where `./cloudflared tunnel ...` used to run:

```
cd ~/edurev-nomination && python scripts/stable_link.py run --cloudflared ~/cloudflared
```

Start `serve.py` as before, with `--allowed-host "*.trycloudflare.com"`. Nothing in the portal
changes.

When you see `The stable link now leads to https://...`, the link works. Cloudflare can take
up to a minute to send everyone to the new address. Until then, visitors see a page that
says the portal is starting, and that page tries again by itself every 20 seconds.

If cloudflared stops on its own, the script starts it again and sends the new address. To
stop it, press Ctrl+C. The link then keeps the last address until the next `run`.

## What to tell people

- Share only `https://edurev-link.<your-subdomain>.workers.dev`. The address bar then shows a
  `trycloudflare.com` address. A bookmark of that address stops working at the next restart,
  so people should bookmark the `workers.dev` link instead.
- After a restart, people sign in again. The browser treats the new tunnel address as a
  different site, so it does not carry the old sign-in over.

## Limits

- The quick tunnel's own limits stay the same: at most 200 requests in flight at once, and
  Cloudflare gives no uptime guarantee. For the final deployment, the right answer is a
  University domain or the University's own server, not this.
- The Worker is used only for the first request of each visit. Everything after that goes
  straight to the tunnel. So the free plan's 100,000 Worker requests a day are far more than
  enough. Each restart uses one of the 1,000 free storage writes a day.

## If something goes wrong

| Message from `run` | Meaning | Fix |
|---|---|---|
| `No Worker address in ... yet` | Step 5 was skipped | Run `set-url` |
| `... is readable by other users` | The key file is open to others | `chmod 600 ~/.edurev-link` |
| `The Worker refused the signature` | The key on the hub differs from the Worker's, or the hub clock is more than 5 minutes off | Repeat step 4 from the laptop with the same file, and check `date` on the hub |
| `Could not reach the Worker` | Network trouble; the script keeps trying for 5 minutes | Check the hub's internet |
| `The network re-signed the connection` | The college firewall replaced the certificate; the script tries a fresh connection | Nothing; it usually passes on the next try |

How each attack is stopped: `docs/security.md`, "The stable link".
