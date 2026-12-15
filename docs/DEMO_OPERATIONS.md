# Remote demonstration through a forwarded HTTPS address

Purpose: let a colleague open the application on their own laptop, sign in with Google, wait for a role, and be let in when the Super User assigns one. Real Firebase sign-in, real API, real MongoDB. This is opt-in; the ordinary localhost scripts are unchanged.

```
Browser -> forwarded HTTPS URL -> web gateway 127.0.0.1:5173 -> same-origin /api
        -> private backend 127.0.0.1:8000 -> MongoDB 127.0.0.1:27017
```

Forward **only 5173**. Never forward 8000 or 27017; nothing listens on an external interface, and the backend refuses a request that arrives with a forwarded host name anyway.

## Before you start

1. MongoDB is running locally (this is not started for you).
2. `frontend\.env.local` holds the public Firebase web configuration and the root `.env` holds the server settings (see FIREBASE_AUTHENTICATION.md). Neither is touched by these scripts.
3. Close the normal dev servers if they are on 8000 or 5173; the demo needs those ports (the script stops with a clear message and stops nothing itself).
4. Decide who may register. The script requires an allowlist of approved addresses or domains and refuses to start without one.
5. If the Super User account still holds another role on a project, run the transition preview and get it approved first (DATABASE_OPERATIONS.md). Do not apply it during a demonstration without a backup.

## Steps

1. In VS Code open the **Ports** panel, choose **Forward a Port**, enter `5173`. Set **Port Visibility** to **Private** (only people signed in to the tunnel's account can open it). Make it **Public** only if the operator and the company have approved it; the registration allowlist still applies. Copy the forwarded address. (The address exists once the port is forwarded; the app does not invent it.)
2. Start the demonstration with that exact address:

   ```powershell
   .\scripts\demo-start.ps1 -PublicUrl https://<your-forwarded-host> -RegistrationAllowlist colleague@company.com,company.com
   ```

   It validates the address (https, one exact host, no wildcard), builds the client, starts the backend and gateway on loopback, and prints the hostname to authorize.
3. Add that **hostname** to Firebase Console, Authentication, Settings, Authorized domains.
4. Check it:

   ```powershell
   .\scripts\demo-health.ps1 -PublicUrl https://<your-forwarded-host>
   ```

   Every listening socket must be loopback; a foreign Host header and hidden files must be refused. A private tunnel may answer with a tunnel sign-in page; that is expected.
5. The colleague opens the address, signs in with Google, and sees "Awaiting role assignment". You, as Super User, see the notification, open Pending users, Assign Role, choose the role and the real project, and Assign Role & Activate. Their browser opens the workspace by itself.
6. Never ask for or type the colleague's password; Google handles it.

## Shutdown

```powershell
.\scripts\demo-stop.ps1
```

It stops only the two processes it started (checking each process's command line before stopping it) and leaves MongoDB running. Then remove the forwarded port in VS Code and the hostname from Firebase Authorized domains.

## Safety properties

- Demonstration mode is `DEMO_MODE_ENABLED=false` by default. It needs `DEMO_PUBLIC_ORIGIN` (https, exact host) and `DEMO_ALLOWED_HOST`; an invalid value stops the server from starting.
- Trusted hosts, CSRF, authentication and the registration policy stay on. No wildcard CORS and no wildcard host list. Cookies are HttpOnly, host-only and Secure when reached over HTTPS; no token is kept in browser storage.
- The gateway forwards only `/api` and the built client, strips client-supplied forwarding headers, refuses hidden files and path traversal, and keeps no cookies of its own.
- Not covered by this guide because it needs your accounts: Microsoft sign-in and password reset are not implemented.
