# Remote access

Status: for release 0.3.0. Remote access isn't available in 0.2.0 or earlier. In December 2026 every step was checked against Auth0's, Cloudflare's, Tailscale's, and Anthropic's own documentation, and the Auth0, Cloudflare Tunnel, and Claude steps were followed on a real setup, with a new Auth0 account on the free plan. The Tailscale steps and [agents that register themselves](#agents-that-register-themselves) were checked against documentation only. Their screens change from time to time: if a name here doesn't match what you see, look for the nearest match, and please [open an issue](https://github.com/duaneoca/bridge-mail-mcp/issues) so the guide can be fixed.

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
- Every copy of bridge-mail-mcp on this Mac updated to 0.3.0 or later, including the one your AI app runs. The path in your AI app's MCP config shows which folder that is. Setting up remote access changes the settings file's format, and an older copy locks every tool until it's updated: see [every tool refuses after setting up remote access](troubleshooting.md#every-tool-refuses-after-setting-up-remote-access).
- An AI agent that can connect to remote MCP servers by URL and supports the MCP authorization spec (OAuth).
- About 45 minutes.
- An Auth0 account (step 2) and either a Cloudflare account with a domain on it, or a Tailscale account (step 1). Each has a free plan; see [what Auth0's free plan covers](#what-auth0s-free-plan-covers).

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

Cloudflare manages this tunnel from its dashboard. Its connector, `cloudflared`, runs on your Mac as a service and starts when the Mac does.

1. Sign in to the [Cloudflare dashboard](https://dash.cloudflare.com). Your domain must already be on Cloudflare.
2. Go to **Networking > Tunnels** and select **Create a tunnel**.
3. Enter a name, such as `bridge-mail-mcp`, and select **Create Tunnel**.
4. Choose **macOS** as the operating system. The page shows commands to install `cloudflared` and to run it as a service with your tunnel's token. Copy and run each one in Terminal. The service command starts with `sudo` and asks for your Mac password. The token in it is a secret: don't share it or paste it anywhere else.
5. Select **Continue**.
6. Open the tunnel, go to the **Routes** tab, and select **Add route > Published application**.
7. Enter a **Subdomain**, such as `mail`, and choose your **Domain**. Set **Service URL** to `http://127.0.0.1:8765`. Select **Add route**.

Your public address is `https://mail.yourdomain.com/mcp`, with the subdomain and domain you chose. Use lower case, as Cloudflare shows it. Until the remote server is running (step 4), opening the address gives Cloudflare's error 502. That's expected: it means the tunnel reached your Mac and nothing is answering yet.

**Optional, recommended: only let your AI vendor's servers in.** Some AI vendors publish the addresses their servers connect from. If yours does, a Cloudflare rule can block every other address, which stops strangers from even reaching the token check. The free plan allows this.

1. In the Cloudflare dashboard, open your domain, then **Security rules**.
2. Select **Create rule > Custom rules**. Name it `bridge-mail-mcp callers`.
3. Select **Edit expression** and enter this, with your host name and your vendor's address ranges, separated by spaces:

   ```text
   (http.host eq "mail.yourdomain.com" and not ip.src in {160.79.104.0/21 153.61.208.0/20})
   ```

   The two ranges shown are Anthropic's published addresses for Claude, from [Anthropic's IP address list](https://platform.claude.com/docs/en/api/ip-addresses), in December 2026.

4. Set the action to **Block** and select **Deploy**.

The rule blocks your own Mac too, so a check from your browser gets error 403 from Cloudflare. That's correct.

Check the vendor's list now and then, and update the rule when it changes. If your agent stops connecting after the vendor changes its addresses, this rule is the first thing to check.

### Tailscale Funnel

These steps were checked against Tailscale's documentation but haven't been followed on a real setup yet. If something here doesn't work, please [open an issue](https://github.com/duaneoca/bridge-mail-mcp/issues).

1. Install Tailscale from [tailscale.com/download](https://tailscale.com/download) and sign in. In the Tailscale admin console, check that **MagicDNS** is on under **DNS**.
2. Make the `tailscale` command available in Terminal. With the Mac App Store version, run:

   ```bash
   alias tailscale="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
   ```

   That lasts until you close the Terminal window. To keep it, add the same line to the file `~/.zshrc`. With the standalone version from Tailscale's site, open Tailscale's **Settings**, find **CLI integration**, and choose **Install Now** instead.

3. Start the funnel in the background:

   ```bash
   tailscale funnel --bg 8765
   ```

   The first time, it opens a web page asking you to allow Funnel and HTTPS for your tailnet. Approve it, then run the command again if it doesn't continue by itself.

4. It prints your address, such as `https://your-mac.your-tailnet.ts.net/`. Add `mcp` to the end.

Your public address is `https://your-mac.your-tailnet.ts.net/mcp`. The funnel keeps running after a restart. `tailscale funnel status` shows it.

Tailscale's documentation disagrees with itself about which macOS versions of Tailscale can run Funnel. If the command says Funnel isn't supported, install the open-source version as described on Tailscale's [macOS variants](https://tailscale.com/kb/1065/macos-variants) page.

Tailscale without Funnel doesn't work: cloud agents aren't on your tailnet.

## Step 2: set up Auth0

Auth0 is a hosted identity provider. It signs you in and gives your AI agent a short-lived token that proves it's acting for you. bridge-mail-mcp never sees your Auth0 password.

### 2.1 Create a tenant

1. Go to [auth0.com](https://auth0.com) and sign up. Auth0 creates a tenant for you.
2. Find its full domain. The dashboard shows only the tenant's name, such as `dev-abc123`, but the domain also has a region, such as `dev-abc123.us.auth0.com`. Go to **Applications > Applications**, open **Default App**, and copy **Domain** from its **Settings** tab.

Your **issuer** is `https://` plus that domain plus `/`, for example `https://dev-abc123.us.auth0.com/`. The trailing `/` matters.

A new Auth0 account starts with a trial that includes some paid features, and the dashboard doesn't say which ones end with the trial. See [what Auth0's free plan covers](#what-auth0s-free-plan-covers).

### 2.2 Let tokens name your server

MCP agents say which server they want a token for with a setting called `resource`. Auth0 ignores it unless a compatibility setting is on.

1. In the Auth0 dashboard, click **Settings** in the left sidebar.
2. Click **Advanced** at the top right.
3. In the **Settings** section, check that **Resource Parameter Compatibility Profile** is on.
4. Check that **Include Issuer in Authorization Responses** is on too. It helps agents detect a class of sign-in attacks.
5. On a new tenant both are usually on already. If you turned either one on, click **Save**.

Without step 3, Auth0 issues tokens that aren't for your server, and bridge-mail-mcp refuses them with `wrong_audience` ([troubleshooting](troubleshooting.md#auth0-errors)).

### 2.3 Create an API for the server

1. Go to **Applications > APIs** and click **Create API**.
2. **Name:** `bridge-mail-mcp`.
3. **Identifier:** your public address from step 1, exactly, such as `https://mail.yourdomain.com/mcp`: lower case, with `/mcp` and no `/` after it. This becomes the token's audience. It can't be changed later.
4. **JSON Web Token (JWT) Profile:** leave the default. bridge-mail-mcp accepts either profile.
5. **JSON Web Token (JWT) Signing Algorithm:** `RS256`. It can't be changed later either.
6. Leave the access policy settings at their defaults, and click **Create**.
7. Open the API's **Settings** tab and change these, then click **Save**:
   - **Maximum Access Token Lifetime (Seconds):** `3600`. That's one hour instead of the default 24 hours, so a stolen token stops working sooner. Your agent gets a new one by itself.
   - **Implicit / Hybrid Flow Access Token Lifetime (Seconds):** `3600` as well. It can't be longer than the maximum, so Auth0 refuses to save until you lower it.
   - **Allow Offline Access:** on. This lets your agent stay signed in while you're away, by getting new tokens without you.
   - Under **RBAC Settings**, **Enable RBAC** and **Add Permissions in the Access Token**: on. If your plan doesn't offer them, see [what Auth0's free plan covers](#what-auth0s-free-plan-covers).
8. Open the API's **Permissions** tab and add two permissions:
   - `mail:read`, description "Read mail"
   - `mail:organize`, description "Draft, move, and flag mail"

Creating the API also makes Auth0 add an application named **bridge-mail-mcp (Test Application)**. Don't give its ID to your agent: it's a machine-to-machine application that can't sign you in. Step 2.6 deletes it.

### 2.4 Create your user and give it permissions

1. Go to **User Management > Users**. If you signed up with the same email you'll use, your user may already be there. Otherwise click **Create User**, choose the **Username-Password-Authentication** connection, and give it a long, unique password from a password manager.
2. Open the user. Copy its **user_id**, which looks like `auth0|65f1...`. This is the **subject** bridge-mail-mcp allows. It isn't a secret.
3. Open the user's **Permissions** tab and click **Assign Permissions**. Choose the `bridge-mail-mcp` API from the drop-down, then select both `mail:read` and `mail:organize`. Click **Add Permissions**. You'll decide what remote agents may actually do with one setting on your Mac, the remote limit (step 3), which starts at read-only. Granting both here means you never have to come back to Auth0 to change it. If you'd rather Auth0 also hold remote agents to reading, select only `mail:read`.
4. Protect the sign-in. Anyone who signs in as this user can read your mail, within your remote limit. If your plan includes it, turn on multi-factor authentication under **Security > Multi-factor Auth**, with **Always** as the policy. The free plan doesn't, so the password is what protects it.

### 2.5 Register your AI agent

Your agent needs a client ID from Auth0. Most agents accept one you create by hand:

1. Go to **Applications > Applications** and click **Create Application**.
2. Name it after your agent, such as `Claude`, and choose **Regular Web Applications**. Leave **This application is owned by a third party** off: you're creating it yourself, and it can't be changed later. Click **Create**. If Auth0 then asks which technology you use, skip it.
3. On the application's **Settings** tab, under **Advanced Settings > Grant Types**, make sure **Authorization Code** and **Refresh Token** are ticked. Click **Save**.
4. Note the **Client ID** and **Client Secret** from the **Settings** tab. You'll give them to your agent in step 5. Treat the secret like a password.
5. On the **URLs** tab, under **Redirect URLs**, paste the callback URLs your agent's documentation gives into **Allowed Callback URLs**, separated by commas. For Claude, see [the Claude example](#example-claude). Click **Save**.
6. On the **Connections** tab, keep on only the connection your user from 2.4 is in: **Username-Password-Authentication** for a user ID starting `auth0|`, or **google-oauth2** for one starting `google-oauth2|`. Turn off the others. Nobody needs another way to sign in.
7. Let the application use your API. Go to **Applications > APIs > bridge-mail-mcp** and open the **Application Access** tab. Find your application, click **Edit**, and grant it user access (user-delegated access) with both `mail:read` and `mail:organize`. Leave client access off. Save. What a token can do is still limited by your user's permissions from 2.4 and by your remote limit.

Without step 7, Auth0 refuses your agent before it shows a sign-in page, and some agents show only a general error. See [the agent can't connect and no sign-in page appears](troubleshooting.md#the-agent-cant-connect-and-no-sign-in-page-appears).

If your agent can't take a client ID and only supports registering itself, see [agents that register themselves](#agents-that-register-themselves).

### 2.6 Lock down the tenant

None of these is required for remote access to work, but each closes a door nobody needs:

1. **Turn off sign-ups.** Go to **Authentication > Database**, open **Username-Password-Authentication**, and turn on **Disable Sign Ups**. Strangers can then no longer create accounts on your sign-in page. They'd be refused anyway, because only your subject is allowed, but this keeps them out of your tenant.
2. **Delete the applications you don't use.** Under **Applications > Applications**, delete **bridge-mail-mcp (Test Application)** and **Default App**.
3. **Limit how long a sign-in lasts.** Open your agent's application. On its **Settings** tab, under **Refresh Token Expiration**, turn on **Set Maximum Refresh Token Lifetime** and enter `2592000` seconds (30 days). A stolen renewal token then stops working within a month, and you sign your agent in again once a month.
4. **Protect your Auth0 account,** the one you use for the dashboard. Whoever controls it controls your tenant and can issue tokens. Turn on multi-factor authentication for it in your account settings, if Auth0 offers it, and use a long, unique password.

### What Auth0's free plan covers

In December 2026, Auth0's [pricing page](https://auth0.com/pricing) listed role management and multi-factor authentication as not included in the free plan. Custom APIs, the compatibility setting in 2.2, and dynamic client registration don't depend on the plan. Check the pricing page for the current list.

On a new account during its trial, **Enable RBAC**, **Add Permissions in the Access Token**, and assigning permissions to a user all worked. It isn't known yet whether they keep working after the trial ends.

- **Without RBAC,** skip the **RBAC Settings** in 2.3 and the permissions in 2.4. Tokens then carry whichever of `mail:read` and `mail:organize` the agent asks for, and Claude asks for both. Your remote limit, `remote.max_profile`, is then what caps remote callers, so keep it at `read_only` unless you need more. Only subjects on your allowed list get in either way.
- **Without multi-factor authentication,** your user's password is all that stands between a stranger and a token. Use a long, unique one from a password manager.

## Step 3: tell bridge-mail-mcp about it

In the [menu bar app](app.md), choose **Settings…** and open the **Remote** tab. Under **Setup**, fill in:

- **Public address**: the address from step 1, for example `https://mail.yourdomain.com/mcp`.
- **Issuer**: the issuer from step 2, for example `https://your-name.us.auth0.com/`.
- **Allowed subjects**: the user ID from step 2, for example `auth0|65f1...`. Click **Add**.

The remote limit starts at **Read only**, so remote agents can only read. To let them draft, move, and flag mail, as long as your local profile allows it too, choose **Same as Permissions tab** under **Remote limit**.

If you installed from source, you can run these from the server folder instead, replacing the example values with yours:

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

The remote limit starts at `read_only`, so remote agents can only read. To let them draft, move, and flag mail, as long as your local profile allows it too:

```bash
uv run bridge-mail-mcp settings remote max-profile organize
```

Changes to subjects, the ceiling, the issuer, and the on or off switch apply to the next request. If the remote server is already running when you change the address or the port, restart it (step 4) so it listens on the new ones. Until then it refuses requests for the new address.

## Step 4: start the remote server

The menu bar app registers the remote server with macOS the first time you switch remote access on. If you installed from source, register it once yourself. This records where bridge-mail-mcp is installed, so run it again if you move or reinstall bridge-mail-mcp:

```bash
uv run bridge-mail-mcp remote register
```

Then turn remote access on. In the [menu bar app](app.md), choose **Settings…**, open the **Remote** tab, and switch on **Remote access**. Or run the command below, which does the same thing: it sets `remote.enabled` to `true` and starts the server. Either one refuses until the address, issuer, and at least one subject from step 3 are set.

```bash
uv run bridge-mail-mcp remote start
```

Check it:

```bash
uv run bridge-mail-mcp remote status
```

It should say `Server: running` and `Listening on 127.0.0.1:8765`. In the [menu bar app](app.md#remote), the Remote line in **Status and Activity** says **On, and the remote server is running**. From now on the remote server starts by itself when you log in to your Mac, as long as remote access is on. After `remote stop` it stays stopped. If the status says `not running`, the [troubleshooting](troubleshooting.md#server-not-running) entry says what to check. From any computer, opening your public address with no token should give an error 401. That's correct: it means the tunnel works and the server is refusing requests without a token. If you added the Cloudflare address rule in step 1, you'll get Cloudflare's block page (error 403) instead, which is also correct; check from your agent in step 5.

After you update bridge-mail-mcp, restart the remote server, or it keeps running the old version. See [update](install.md#update).

## Step 5: connect your AI agent

In your agent's settings, add a remote MCP server with:

- **URL:** your public address, such as `https://mail.yourdomain.com/mcp`
- **Client ID** and **Client Secret:** of the application you created in step 2.5, if your agent asks for them. Not the Test Application's.

The agent opens an Auth0 sign-in page. Sign in as the user from step 2.4 and allow access. Then ask the agent to list your mail folders. The call shows up in the menu bar app's **Status and Activity** window, marked **Remote**, with your subject as the caller.

### Example: Claude

This section applies to Claude only. Other agents have their own screens. It follows Anthropic's [custom connector guide](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp) as of December 2026.

In Auth0 step 2.5, put both of these in **Allowed Callback URLs**, on the application's **URLs** tab:

```text
https://claude.ai/api/mcp/auth_callback, https://claude.com/api/mcp/auth_callback
```

Claude uses the first today; Anthropic has said it may move to the second.

To add the connector on a Free, Pro, Max, or Ultra plan:

1. In Claude, go to **Customize > Connectors**, select **Add**, then **Add custom connector**.
2. Enter your public address and click **Continue**.
3. For the sign-in method, choose **OAuth**. Under **OAuth client**, choose **Your own OAuth client**, and enter the **Client ID** and **Client Secret** from step 2.5.
4. Click **Add**, then **Connect**. Claude may first show its own page, **Finish connecting a connector?**, asking you to confirm that you started this. Click **Continue connecting**.
5. Sign in to Auth0 as your user.

If Claude says it couldn't finish connecting and no Auth0 page appeared, see [the agent can't connect and no sign-in page appears](troubleshooting.md#the-agent-cant-connect-and-no-sign-in-page-appears).

On a Team or Enterprise plan, an owner adds the connector under **Organization settings > Connectors** with the same details, and each person then selects **Connect** and signs in. bridge-mail-mcp lets in only the subjects on your allowed list, so add only your own.

The client ID and secret can't be changed after the connector is added. To change them, remove the connector and add it again.

Claude connects from Anthropic's servers, not your device, on every Claude app, including scheduled tasks and Claude Code on the web. That's why the Cloudflare address rule in step 1 works with Claude's address ranges. Claude renews its token by itself before it expires, so the connector keeps working while you're away, as long as **Allow Offline Access** is on (step 2.3).

## What a remote caller can do

Two settings on your Mac decide this: your local profile, for every AI app, and the remote limit, for remote callers only. If you granted both permissions in step 2.4, those two are all you need to think about. To let remote agents draft, move, and flag mail, set both to `organize`. In the menu bar app, a remote limit of `organize` is called **Same as Permissions tab**, because remote callers then get whatever your local profile allows, and `read_only` is called **Read only**.

In full, a remote call may use a tool only if all three allow it:

1. Your local settings: the profile and tool switches, the same as for local calls.
2. The remote ceiling, `remote.max_profile`: `read_only` (the default) or `organize`.
3. The token's permissions from Auth0 (step 2.4): `mail:read` for reading, `mail:organize` for drafting, moving, flagging, and marking read. A token without `mail:read` can do nothing. If the agent asked Auth0 for fewer permissions than your user has, it gets only what it asked for.

Each refused call says which limit stopped it: your profile, or the remote limits. The assistant can call `get_permissions` to see what it may do; for a remote caller, the result includes `remote_limit`.

No remote caller can send or delete mail, move mail to Trash or Spam, or change settings. Those tools don't exist.

The remote limit applies only to the remote connection. If the same AI app also runs bridge-mail-mcp on this Mac, it can use that local connection instead, under your local profile. In testing, Claude Desktop with both was refused a draft by the remote connector and then created it through the local one. To hold an app to the remote limit, don't also give it the local server, or set your local profile to `read_only`.

To stop all remote access at once, switch off **Remote access** in the app, or run `uv run bridge-mail-mcp settings remote off`. Calls are refused from that moment, even if the server is still running. `uv run bridge-mail-mcp pause` stops local and remote access together.

## Agents that register themselves

This section hasn't been tried against a live Auth0 tenant yet. That happens before release 0.3.0.

Some agents don't accept a client ID. They register themselves with Auth0 the first time you connect, which is called dynamic client registration. Prefer an agent you can give a client ID, as in step 2.5: Auth0 recommends against open registration for anything but testing.

Know what turning it on means: anyone on the internet can then create an application in your Auth0 tenant. That alone doesn't get them into your mail, because bridge-mail-mcp also requires a token for a subject on your allowed list, but it does let strangers use your tenant.

If you need it anyway:

1. Go to **Settings > Advanced**, turn on **Dynamic Client Registration (DCR)**, and click **Save**.
2. Applications created this way can only use sign-in connections that are promoted to domain level. Go to **Authentication > Database**, open **Username-Password-Authentication** (or the connection your user is in), go to **Settings**, and under **Advanced** turn on **Promote Connection to Domain Level**. Click **Save Changes**.
3. Applications created this way also need permission to use your API. Open **Applications > APIs > bridge-mail-mcp > Settings**, find **Default Permissions for Third Party Applications**, set user-delegated access to **Authorized**, and select `mail:read` (and `mail:organize` if you want it). Click **Save**.
4. The first time the agent connects, Auth0 asks you to agree to give it access. That's expected for an application you didn't create.

Check **Monitoring > Logs** now and then for registrations you didn't expect.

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

- **An internet address that can read your mail.** The token check is what keeps strangers out. Keep your subject list short and your identity provider accounts protected: with multi-factor authentication if your plan includes it, and long, unique passwords either way.
- **Your identity provider** can sign in as you and so can reach whatever your settings allow remotely.
- **Your tunnel provider.** Cloudflare decrypts traffic at its edge and could read it. Tailscale Funnel passes it to your Mac encrypted.
- **A stolen token** works until it expires, within your remote ceiling. That's why the ceiling starts at read-only, and why bridge-mail-mcp refuses any token issued for more than 24 hours. See [if a token leaks](#if-a-token-leaks).
- **Your AI vendor** receives what the agent reads, the same as when you use the agent locally.

The [threat model](threat-model.md) covers these in more detail.

## If a token leaks

A token carries your user ID, the same as the real agent's, so bridge-mail-mcp can't tell a copied token from the agent's own. Removing your user ID from the allowed list would lock out both, and adding it back lets the copy in again until it expires. Agents also hold a refresh token, which gets new tokens without you, so the copy may come with one.

If you think a token, or the agent's stored sign-in, was copied:

1. Switch off **Remote access** in the app, or run `uv run bridge-mail-mcp remote stop`. Every remote request is refused from that moment.
2. In Auth0, go to **Applications > Applications**, open your agent's application, and delete it at the bottom of its **Settings** tab. That ends every refresh token Auth0 gave it.
3. Wait until any copied token has run out: one hour with the lifetime from step 2.3, and never more than 24 hours, since bridge-mail-mcp refuses longer-lived tokens.
4. Look in the app's activity feed for remote calls you didn't expect, to see what was read.
5. Register the agent again (step 2.5), connect it (step 5), and switch **Remote access** back on.

If you think your Auth0 password was the thing taken, change it first, and check **User Management > Users** for users you didn't create.

## Turn remote access off

To stop it for now, switch off **Remote access** in the app, or run:

```bash
uv run bridge-mail-mcp remote stop
```

To remove it completely, also run `uv run bridge-mail-mcp remote unregister`, delete the tunnel, and delete the API and application in Auth0. For Cloudflare, delete the tunnel under **Networking > Tunnels**, then remove the connector from your Mac with `sudo cloudflared service uninstall`. For Tailscale, run `tailscale funnel reset`.
