---
description: Add users, invite people, set library and streaming limits, verify effective permissions and inspect device sessions.
---

# Users and groups

Use **Administration → Users** for individual accounts, **Groups** for shared access and **Invites** for registration links. Test permission changes with a regular account. Superusers have administrative access.

## Add an account

1. Choose **Users → Add User**. Enter the first name, last name and email address.
2. Set a password for local sign-in or leave it empty for an OIDC-only account. Check [sign-in settings](system-configuration.md#sign-in) first.
3. Choose whether the account is active. Only select **Administrator** for a person who should manage the server.
4. Save, edit the account and open **Access** to review **Effective Permissions**.

Changing a local account's email requires working outgoing mail. Streamarr keeps the current sign-in address until the user confirms the new one. Only the latest link works and it expires after 24 hours. Changing the password cancels a pending change. Confirmation signs the user out on every device. For OIDC accounts, update the address at the identity provider.

When editing a user, leave the password blank to keep it. The editor also has language and playback preferences. Deactivate an account to suspend access while you investigate a problem. Deleting the account can remove its history, lists and device associations.

## Find and inspect an account

Search by name or email under **Users**. Search and sorting cover the whole directory. More results load as you scroll. The **Groups** directory uses the same controls and shows the member count for each group.

Select a name to open the account. **Overview** shows sign-in details, dates and language preferences. Open **Activity** for viewing history, downloads, visible lists, invitation usage and friendships. Counts include entries beyond the first page. Only lists visible to you are counted. Use **Invites** to copy an invitation link. **Devices** shows the [devices registered to this account](#devices-and-sessions).

Use the pencil to edit. Under **Account**, you can change account and language settings. **Access** covers parental controls, group membership, permissions and MCP access. **Playback** controls how intros and credits are handled. Save changes in the relevant section.

## Permissions

| Layer | Where to change it | What to check |
| --- | --- | --- |
| Server | **Settings → Permissions** | Allowed libraries, stream and quality limits, and the MCP access switch. |
| Group | **Groups → Create Group** or edit a group | The rules shared by group members. Multiple memberships can affect the result. |
| User | **Users → Edit → Access → Permission Overrides** | Set individual values within the server limits. An empty field inherits the group or server setting. |

Under **Access → Group membership**, choose **Add** or **Remove** next to an active group and confirm. Each change takes effect immediately. Check **Effective Permissions** to see how the account’s groups and limits combine.

Leave **Choose libraries for this account** off to inherit library access. Turn it on and save an empty selection to block access to every library. For numeric overrides, clearing a field restores inheritance. An explicit zero remains a limit.

**Reset permissions** restores inherited MCP, library and limit settings and removes the explicit launcher grant. Remote access and access schedules stay unchanged.

### Common access problems

- **Missing library**. Check the [library](libraries.md) is enabled, then compare **Allowed Libraries** at all three levels. An age limit can still restrict individual movies or shows.
- **Direct playback works but conversion fails**. Check **Max Concurrent Transcodings**. A value of zero disables transcoding. Also check [Transcoding](transcoding.md).
- **Game will not start**. Check **Max Game Streams**, existing sessions and the [runner](game-streaming.md).
- **Download action missing or limited**. Offline, prefetch and on-demand downloads have separate limits and periods. Check the indexer and playback limits too.

## Parental control

Open **Administration → Users**, edit a regular account and save the highest allowed age under **Access → Parental control**. The account holder can see this limit under [Settings → Profile → Parental control](../user-guide/settings.md#profile-and-security). Only server administrators can change it.

A limit of **0** allows titles rated for all ages. **No limit** removes age restrictions. For a limited account, the server blocks movies, shows and games with missing or excessive ratings. Episodes use their own rating first, then the season and show. Unrated music and books remain accessible. Library permissions still apply, including when joining a party by code.

Check the ratings in your catalog before enabling a limit. For games imported from IGDB, Streamarr uses the USK age when available, then PEGI. A review score is never an age rating. A local game without a matched rating needs an administrator's decision.

Open a movie, show, episode or game, open its administration panel, choose **Minimum age for this title** and save. This local age takes precedence when refreshing metadata. Choose **No individual rating** to clear the override and let the next update import a rating again. Use [mass operations](smart-collections.md) to work on several items.

## Invites

Turn on **Invitations** under **Settings → General**. Open **Invites** and select **+**. Enter a description and a maximum number of uses. Leave the expiry blank to use the server default. For a personal invitation, choose a short lifetime and one use.

Search by description, creator or recipient. Each card shows the invitation status, dates and usage. Open its menu to copy an available link, edit limits or delete that invitation.

To remove expired invitations for all users, open **Tasks → Cleanup → Clean up expired invitations**, select the play button and confirm. This task runs only when requested. Valid links remain available. Check the history tab for the result.

The separate [Invitations](../user-guide/friends.md#invites) page creates personal invitations.

## Devices and sessions

Open **Users**, select an account and choose **Devices** to see each device’s name, platform, status, last activity and last IP address. Select a device name to inspect its connection, playback and queue. Users can [remove their own devices](../user-guide/devices.md).

Use **Active Sessions** to inspect and stop [active playbacks](dashboard.md#active-playbacks), including shared games. Ending playback and removing device access are separate actions.

## API keys

Enable [MCP access](mcp.md) under **Settings → Permissions** to let users authorize MCP clients under **Settings → Integrations**. A block in any active group or on the account disables both MCP keys and MCP browser connections. Administrators can revoke manual MCP keys under **Users → Edit → Access**. [Home Assistant](../user-guide/home-assistant.md) uses separate personal permissions.
