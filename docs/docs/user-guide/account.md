---
description: Connect to your Streamarr server, sign in with a password or single sign-on, and approve a second device using a QR code.
---

# Sign in to Streamarr

Use the address and account for **your server**. If you are setting up an empty server, start with the [setup assistant](../getting-started/quick-start.md) to create the first administrator.

## Choose a server

In a browser, open the address your administrator gave you. In the [Android](android.md) or [desktop app](desktop.md), enter the same server address, including `https://` and any port. Choose **Connect**. To switch servers, select the current address below the heading. A local address only works on networks that can reach it.

## Create an account

If your server allows public registration, select **Register** on the sign-in page. If you received an invitation, open the link directly, even if the server hides **Register**. Complete the form, then check your inbox and confirm your email address before signing in.

## Sign in

- **Local sign-in**. Enter your email address or username and your Streamarr password. If another account has the same username, use your email address. Choose **Sign In**. Use **Forgot Password** to request a reset email if your server sends mail.
- **Sign In with OIDC**. If your server offers single sign-on, complete the sign-in at your identity provider and return to Streamarr. Manage that password at the provider.
- **Sign in with QR code**. Use a phone that is already signed in to the same server. This works for accounts using either of the sign-in methods above.

## Connect an app

Open **Settings → Integrations** to see your connected apps and their last use. You can give [Home Assistant](home-assistant.md) access to your players or connect an [MCP client](../administration/mcp.md#connect-a-client) to your library. Check the server, account and requested permissions before allowing access. Only approve requests you started yourself. You can disconnect an individual app at any time.

## Sign in with a QR code

**Easy Login** works in Streamarr apps when your administrator has [registered the server with Link](../administration/link.md#connect-a-server). Use your regular Streamarr profile on the phone. The **Link login** button on the public website is for the server owner to manage Link.

1. On the new device, open **Sign in with QR code** on the login screen. Leave that page open.
2. On the signed-in phone, open **Settings** and tap the QR scanner icon to the right of your name and email address. Allow camera access and aim at the code.
3. Compare the six digits on the two screens. Only choose **Allow sign-in** if they match and you have the new device in front of you.
4. Wait for the new device to open Streamarr. The phone confirms approval first. The new device still needs to finish signing in with your server.

!!! tip "The login screen is still open"
    Check that both devices use the same server and can reach it. Check HTTPS and connectivity to the Streamarr Link service. If the code expires, choose **Create a new code** on the new device and scan it again.

The same scanner also accepts [Couch Play invitations](watch-parties.md#use-a-phone-as-a-controller). Joining as a guest is independent of device sign-in. From the mobile sign-in page, **Use phone as controller** accepts only invitations to play.

To end access later, open [My Devices](devices.md) and sign out that device.

## Create an account with an invitation

Open the invitation you received, or choose **Register** and supply the invitation details. Fill in your name, email and password. A username is optional. If Streamarr asks you to check your email, follow the verification link before signing in. The confirmation screen lets you request another email.

If you have no invitation, ask the server administrator about [access](../administration/user-management.md). After signing in, use [Settings](settings.md) to choose languages, playback options and your Home layout.
