# Remote access

Status: draft for release 0.3.0. Remote access isn't available in 0.2.0 or earlier. This page is written ahead of the code, as the plan the code is built to match, and is checked step by step against a real setup before 0.3.0 is released.

Remote access lets an AI agent that runs in the cloud, rather than on your Mac, use your mail tools through a web address. This is useful for agents that work while you're away from your Mac. If your AI app runs on this Mac, you don't need any of this: the [install guide](install.md) is enough.

## How it works

```text
AI agent in the cloud
        |  HTTPS, with a token from your identity provider
        v
Tunnel (Cloudflare Tunnel or Tailscale Funnel)
        |
        v
bridge-mail-mcp remote server on 127.0.0.1 (this Mac only)
        |
        v
Proton Mail Bridge on this Mac
```

- **The remote server** is the same bridge-mail-mcp with a web transport. It listens only on `127.0.0.1`, so nothing outside your Mac can reach it directly.
- **A tunnel** gives it a public `https://` address. You choose the tunnel and you can switch it off at any time.
- **An identity provider** signs you in and issues tokens. bridge-mail-mcp checks every request's token before doing anything. This guide uses Auth0; any OpenID Connect provider that issues signed JWT access tokens works.
- **Your settings still apply,** and remote callers have their own limit on top: by default they can only read. See [what a remote caller can do](#what-a-remote-caller-can-do).

Your Mac has to be on, awake, and running Bridge for remote access to work.

## Before you start

You need:

- bridge-mail-mcp 0.3.0 or later, installed and working locally by the [install guide](install.md). Check with `uv run bridge-mail-mcp check`.
- An AI agent that can connect to remote MCP servers by URL and supports the MCP authorization spec (OAuth).
- About 45 minutes.
- A free Auth0 account (step 2) and either a Cloudflare account with a domain on it, or a Tailscale account (step 1).

Read [what remote access exposes](#what-remote-access-exposes) first. A remote address that can read your whole mailbox deserves a careful setup.

## Step 1: choose a tunnel and get your public address

The remote server listens on port `8765` by default. Pick one tunnel. You'll need its public address, including the path `/mcp`, in step 2.

| | Cloudflare Tunnel | Tailscale Funnel |
|---|---|---|
| You need | A Cloudflare account and a domain managed by Cloudflare | A Tailscale account |
| Address | `https://mail.yourdomain.com/mcp` | `https://your-mac.your-tailnet.ts.net/mcp` |
| Who can read the traffic | Cloudflare decrypts it at its edge | Only your Mac; Tailscale relays it encrypted |
| Can block callers by address | Yes, with a rule at Cloudflare | No |

### Cloudflare Tunnel

1. Install `cloudflared`. Download it from Cloudflare's [cloudflared downloads page](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/), or with Homebrew run `brew install cloudflared`.
2. Sign in. This opens your browser; choose the domain to use:

   ```bash
   cloudflared tunnel login
   ```

3. Create the tunnel:

   ```bash
   cloudflared tunnel create bridge-mail-mcp
   ```

4. Give it a name in your domain. Replace `mail.yourdomain.com` with the name you want:

   ```bash
   cloudflared tunnel route dns bridge-mail-mcp mail.yourdomain.com
   ```

5. Point the tunnel at the remote server. Create the file `~/.cloudflared/config.yml` with this text, replacing the two placeholders:

   ```yaml
   tunnel: bridge-mail-mcp
   credentials-file: /Users/YOU/.cloudflared/TUNNEL-ID.json
   ingress:
     - hostname: mail.yourdomain.com
       service: http://127.0.0.1:8765
     - service: http_status:404
   ```

   `TUNNEL-ID` is the long ID `cloudflared tunnel create` printed. `YOU` is your Mac user name.

6. Start it, and keep it running:

   ```bash
   cloudflared tunnel run bridge-mail-mcp
   ```

   To run it at login instead, see Cloudflare's guide to [running cloudflared as a service on macOS](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/macos/).

Your public address is `https://mail.yourdomain.com/mcp`.

**Optional, recommended: only let your AI vendor's servers in.** Some AI vendors publish the addresses their servers connect from. If yours does, add a Cloudflare rule that blocks every other address. In the Cloudflare dashboard, open your domain, then **Security > WAF > Custom rules**, and create a rule that blocks requests where the hostname is `mail.yourdomain.com` and the source IP isn't in the vendor's published list. This stops strangers from even reaching the token check. Keep the list current when the vendor updates it.

### Tailscale Funnel

1. Install Tailscale from [tailscale.com/download](https://tailscale.com/download) and sign in.
2. Turn on HTTPS certificates and Funnel for your tailnet, as Tailscale's [Funnel guide](https://tailscale.com/kb/1223/funnel) describes.
3. Start the funnel in the background:

   ```bash
   tailscale funnel --bg 8765
   ```

4. It prints your address, such as `https://your-mac.your-tailnet.ts.net/`. Add `mcp` to the end.

Your public address is `https://your-mac.your-tailnet.ts.net/mcp`.

Tailscale without Funnel doesn't work: cloud agents aren't on your tailnet.

## Step 2: set up Auth0

Auth0 is a hosted identity provider. It signs you in and gives your AI agent a short-lived token that proves it's acting for you. bridge-mail-mcp never sees your Auth0 password.

### 2.1 Create a tenant

1. Go to [auth0.com](https://auth0.com) and sign up for a free account.
2. When asked, create a tenant. The tenant domain looks like `your-name.us.auth0.com`. Write it down.

Your **issuer** is `https://` plus the tenant domain plus `/`, for example `https://your-name.us.auth0.com/`. The trailing `/` matters.

### 2.2 Let tokens name your server

MCP agents say which server they want a token for with a setting called `resource`. Auth0 ignores it unless you turn on a compatibility setting.

1. In the Auth0 dashboard, click **Settings** in the left sidebar.
2. Click **Advanced** at the top right.
3. In the **Settings** section, turn on **Resource Parameter Compatibility Profile**.
4. Turn on **Include Issuer in Authorization Responses** too. It helps agents detect a class of sign-in attacks.
5. Click **Save**.

Without step 3, agents get the error in [troubleshooting](troubleshooting.md) for "The userinfo audience is not allowed".

### 2.3 Create an API for the server

1. Go to **Applications > APIs** and click **Create API**.
2. **Name:** `bridge-mail-mcp`.
3. **Identifier:** your public address from step 1, exactly, such as `https://mail.yourdomain.com/mcp`. This becomes the token's audience. It can't be changed later.
4. **JSON Web Token (JWT) Profile:** leave the default.
5. **JSON Web Token Signing Algorithm:** `RS256`.
6. Click **Create**.
7. Open the API's **Permissions** tab and add two permissions:
   - `mail:read`, description "Read mail"
   - `mail:organize`, description "Draft, move, and flag mail"
8. Open the API's **Settings** tab. Under **RBAC Settings**, turn on **Enable RBAC** and **Add Permissions in the Access Token**. Click **Save**.

### 2.4 Create your user and give it permissions

1. Go to **User Management > Users**. If you signed up with the same email you'll use, your user may already be there. Otherwise click **Create User**.
2. Open the user. Copy its **user_id**, which looks like `auth0|65f1...`. This is the **subject** bridge-mail-mcp allows.
3. Open the user's **Permissions** tab, click **Assign Permissions**, choose the `bridge-mail-mcp` API, and select `mail:read`. Add `mail:organize` only if you want remote agents to be able to draft, move, and flag mail, and set `remote.max_profile` to `organize` as well.
4. Turn on multi-factor authentication for the tenant under **Security > Multi-factor Auth**. Anyone who signs in as this user can read your mail.

### 2.5 Register your AI agent

Your agent needs a client ID from Auth0. Most agents accept one you create by hand:

1. Go to **Applications > Applications** and click **Create Application**.
2. Name it after your agent. Choose **Regular Web Applications**.
3. In its **Settings** tab, paste the callback URL your agent's documentation gives into **Allowed Callback URLs**. Click **Save**.
4. Note the **Client ID** and **Client Secret**. You'll give them to your agent in step 5.

If your agent can't take a client ID and only supports dynamic client registration, see [agents that register themselves](#agents-that-register-themselves).

## Step 3: tell bridge-mail-mcp about it

Run these from the server folder, replacing the example values with yours:

```bash
cd ~/bridge-mail-mcp/server
```

```bash
uv run bridge-mail-mcp settings remote url https://mail.yourdomain.com/mcp
```

```bash
uv run bridge-mail-mcp settings remote issuer https://your-name.us.auth0.com/
```

```bash
uv run bridge-mail-mcp settings remote allow-subject 'auth0|65f1...'
```

The single quotes around the subject matter, because `|` means something to the shell.

The remote ceiling starts at `read_only`. To let remote agents draft, move, and flag mail:

```bash
uv run bridge-mail-mcp settings remote max-profile organize
```

Changes to subjects, the ceiling, the issuer, and the on or off switch apply to the next request. If the remote server is already running when you change the address or the port, restart it (step 4) so it listens on the new ones. Until then it refuses requests for the new address.

## Step 4: start the remote server

Register it with macOS once. This records where bridge-mail-mcp is installed, so run it again if you move or reinstall bridge-mail-mcp:

```bash
uv run bridge-mail-mcp remote register
```

Then turn remote access on. In the [menu bar app](app.md), open the window and switch on **Remote access**. Or run the command below, which does the same thing: it sets `remote.enabled` to `true` and starts the server. Either one refuses until the address, issuer, and at least one subject from step 3 are set.

```bash
uv run bridge-mail-mcp remote start
```

Check it:

```bash
uv run bridge-mail-mcp remote status
```

It should say `Server: running` and `Listening on 127.0.0.1:8765`. In the [menu bar app](app.md#remote), the Remote line on the Status tab says **On, and the remote server is running**. From now on the remote server starts by itself when you log in to your Mac, as long as remote access is on. After `remote stop` it stays stopped. If the status says `not running`, the [troubleshooting](troubleshooting.md#server-not-running) entry says what to check. From any computer, opening your public address with no token should give an error 401. That's correct: it means the tunnel works and the server is refusing requests without a token. If you added the Cloudflare address rule in step 1, you'll get Cloudflare's block page (error 403) instead, which is also correct; check from your agent in step 5.

## Step 5: connect your AI agent

In your agent's settings, add a remote MCP server with:

- **URL:** your public address, such as `https://mail.yourdomain.com/mcp`
- **Client ID** and **Client Secret:** from step 2.5, if your agent asks for them

The agent opens an Auth0 sign-in page. Sign in as the user from step 2.4 and allow access. Then ask the agent to list your mail folders. The call shows up in the menu bar app's **Activity** tab with the transport `http` and your subject as the caller.

### Example: Claude

This section applies to Claude only. Other agents have their own screens.

In Claude, open **Settings > Connectors**, choose **Add custom connector**, paste your public address, and open **Advanced settings** to enter the client ID and secret from step 2.5. In step 2.5, use the callback URL Claude's connector documentation lists. Check that documentation if the screens differ from this description.

## What a remote caller can do

A remote call may use a tool only if all three allow it:

1. Your local settings: the profile and tool switches, the same as for local calls.
2. The remote ceiling, `remote.max_profile`: `read_only` (the default) or `organize`.
3. The token's permissions: `mail:read` for reading, `mail:organize` for drafting, moving, flagging, and marking read. A token without `mail:read` can do nothing.

Each refused call says which limit stopped it: your profile, or the remote limits. The assistant can call `get_permissions` to see what it may do; for a remote caller, the result includes `remote_limit`.

No remote caller can send or delete mail, move mail to Trash or Spam, or change settings. Those tools don't exist.

To stop all remote access at once, switch off **Remote access** in the app, or run `uv run bridge-mail-mcp settings remote off`. Calls are refused from that moment, even if the server is still running. `uv run bridge-mail-mcp pause` stops local and remote access together.

## Agents that register themselves

This section hasn't been checked against a live Auth0 tenant yet. That happens before release 0.3.0.

Some agents don't accept a client ID. They register themselves with Auth0 the first time you connect, which is called dynamic client registration. Auth0 has it off by default. To turn it on, go to **Settings > Advanced**, turn on **Dynamic Client Registration (DCR)**, and click **Save**.

Know what this means first: anyone on the internet can then create an application in your Auth0 tenant. That alone doesn't get them into your mail, because bridge-mail-mcp also requires a token for a subject on your allowed list, but it does let strangers use your tenant. Applications created this way are treated as third-party, so you also need to grant them permissions: open **Applications > APIs > bridge-mail-mcp > Settings**, find **Default Permissions for Third-Party Applications**, and authorize `mail:read` (and `mail:organize` if you want it). Check **Monitoring > Logs** now and then for registrations you didn't expect.

## Other identity providers

Any OpenID Connect provider works if it:

- Publishes `/.well-known/openid-configuration` at its issuer address over HTTPS
- Issues access tokens as JWTs signed with RS256, PS256, ES256, or EdDSA
- Puts your public address in the token's `aud` claim
- Puts a stable user ID in `sub`
- Can put `mail:read` and `mail:organize` in the token's `scope`, `scp`, or `permissions` claim
- Is reachable from the internet, because your agent's servers talk to it

Providers that issue opaque (non-JWT) access tokens don't work.

## What remote access exposes

- **An internet address that can read your mail.** The token check is what keeps strangers out. Keep your subject list short and your identity provider account protected with multi-factor authentication.
- **Your identity provider** can sign in as you and so can reach whatever your settings allow remotely.
- **Your tunnel provider.** Cloudflare decrypts traffic at its edge and could read it. Tailscale Funnel passes it to your Mac encrypted.
- **A stolen token** works until it expires, within your remote ceiling. That's why the ceiling starts at read-only.
- **Your AI vendor** receives what the agent reads, the same as when you use the agent locally.

The [threat model](threat-model.md) covers these in more detail.

## Turn remote access off

To stop it for now, switch off **Remote access** in the app, or run:

```bash
uv run bridge-mail-mcp remote stop
```

To remove it completely, also run `uv run bridge-mail-mcp remote unregister`, delete the tunnel (`cloudflared tunnel delete bridge-mail-mcp`, or `tailscale funnel reset`), and delete the API and application in Auth0.
