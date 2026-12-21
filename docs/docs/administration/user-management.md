---
description: Add users, invite people, set library and streaming limits, verify effective permissions and manage registered devices.
---

# Users and groups

Use **Administration → Users** for individual accounts, **Groups** for shared access and **Invites** for registration links. Test permission changes with a regular account. Superusers have administrative access.

## Add an account

1. Choose **Users → Add User**. Enter the first name, last name and email address.
2. Set a password for local sign-in or leave it empty for an OIDC-only account. Check [sign-in settings](system-configuration.md#sign-in) first.
3. Choose whether the account is active. Only select **Administrator** for a person who should manage the server.
4. Save, then open the user’s details. Check the user’s groups and edit the account to review **Effective Permissions**.

When editing a user, leave the password blank to keep it. The editor also has language and playback preferences. Deactivate an account to suspend access while you investigate a problem. Deleting the account can remove its history, lists and device associations.

## Permissions

| Layer | Where to change it | What to check |
| --- | --- | --- |
| Server | **Settings → Permissions** | Upper limits for libraries, streams, game streams, transcodes and quality. |
| Group | **Groups → Create Group** or edit a group | The rules shared by group members. Multiple memberships can affect the result. |
| User | **Users → Edit → Permission Overrides** | Set individual values within the server limits. An empty field inherits the group or server setting. |

Check **Effective Permissions** after saving. Use **Reset all to inherit** to clear individual overrides when that is the intended change.

### Common access problems

- **Missing library**. Check the [library](libraries.md) is enabled, then compare **Allowed Libraries** at all three levels. An age limit can still restrict individual movies or shows.
- **Direct playback works but conversion fails**. Check **Max Concurrent Transcodings**. A value of zero disables transcoding. Also check [Transcoding](transcoding.md).
- **Game will not start**. Check **Max Game Streams**, existing sessions and the [runner](game-streaming.md).
- **Download action missing or limited**. Offline, prefetch and on-demand downloads have separate limits and periods. Check the indexer and playback limits too.

Users can adjust their own age rating under **Settings → Playback → Parental control**. Titles without a rating remain visible.

## Invites

Turn on **Invitations** under **Settings → General**. Open **Invites → Create Invite**. Enter a description, expiry and maximum uses. Blank limits allow invitations without expiry or without a use count. Prefer a short expiry and one use for a personal invitation.

Use the invite list to check usage and **Cleanup Expired** for expired entries. The separate [Invite Friends](../user-guide/friends.md) flow creates a personal invitation.

## Devices and sessions

Open **Devices** for device name, owner, last activity, address and connection status. **Show inactive** includes older devices. The user detail page shows one account’s devices. Users can also [remove their own devices](../user-guide/devices.md).

Use **Active Sessions** to inspect and stop [active playbacks](dashboard.md#active-playbacks), including shared games. Ending playback and removing device access are separate actions.

## API keys

For a read-only assistant, use [MCP access](mcp.md) on the user edit page. General REST integrations use a different key scope. Administrators can manage general keys at `/api/api-keys`. Store each new key immediately in a secret store and revoke it when the integration is removed.
