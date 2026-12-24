---
description: Connect with friends on your Streamarr server and manage friend requests.
---

# Friends and invitations

Use **Friends** if someone already has an account on your server. Use **Invitations** if they need an account. Your administrator controls which options appear in Settings.

## Friends

Friends is off by default. When an administrator enables it, you can send requests and find groups hosted by accepted friends. An invitation code lets you join other groups. Library permissions and age restrictions always apply.

Open **Settings → Friends** (or navigate to `/friends`).

### Sending a friend request

1. Select the **+** button at the bottom right.
2. Enter the email address the other person uses on this server.
3. Select **Send Request**.

If something is off, the form tells you right away — for example when no user exists with that address, a request is already pending, or you are already friends. Your friend will see the request the next time they use Streamarr.

### Handling requests

Requests appear before accepted friends by default.

- **Request received** · Select the check mark to accept or the X to decline. Confirm before declining. On other pages you can also respond in the notification banner.
- **Request sent** · Select the X and confirm to withdraw a pending request.

### Your friends list

Each card shows the person's avatar, name and email address. Select the remove icon and confirm to end a friendship for both accounts. With four or more entries you can search by name or email and sort by name or status.

### What friends unlock

| Feature | What it does |
|---------|--------------|
| **Watch Together** | Find groups hosted by friends and [join without a code](watch-parties.md). |
| **Friends are watching** | Friend activity feeds your personal recommendations, including a *"Friends are watching"* row — see [Home and libraries](dashboard.md) |
| **Instant friendship on invites** | Anyone who registers through your invite link becomes your friend automatically |

## Invites

Open **Settings → Invitations** (or navigate to `/invite-a-friend`) to invite people who don't have an account yet.

!!! info "Who can invite"
    The invite system must be enabled by your administrator. The server can also be configured so that only administrators may create invite links.

### Creating an invite link

1. Select the **+** button at the bottom right to create a link.
2. A single-use invite link, valid for 7 days, is generated and copied to your clipboard automatically.
3. Share the link with the person you want to invite.

### Managing your invites

Each card shows the status, creation and expiration times, and the number of uses. Select the copy icon to copy an active link again. The full link stays out of the list.

With four or more invitations, use search or sort by creation time, expiry, status or recipient. Scroll down to see more cards.

Possible statuses:

| Status | Meaning |
|--------|---------|
| Pending | The link can still be used |
| Accepted | The link has reached its limit |
| Expired | The validity period has passed |
| Inactive | The invite has been deactivated |

To revoke an invite, click the trash icon and confirm — the link stops working immediately.

### What the invited person sees

1. Opening the link leads to [registration](account.md#create-an-account-with-an-invitation), where Streamarr checks that the invitation is valid.
2. They fill in their details and create an account.
3. The single-use invitation switches to **Accepted** and the card shows their name.

!!! tip "Instant friends"
    When someone registers through your invite link, the two of you are automatically added as friends — no separate friend request needed.

## Next steps

- [Watch Parties](watch-parties.md) — watch together with your friends
- [Home and libraries](dashboard.md) — where friend-based recommendations appear
- [User Settings](settings.md) — profile, language, and playback preferences
