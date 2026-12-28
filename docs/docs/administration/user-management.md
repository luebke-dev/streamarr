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

Open an account and choose **Access** next to **Overview**. This tab shows effective permissions, group membership, individual overrides and MCP connections. The pencil opens **Account** and **Playback** for personal details, language and playback preferences.

## Permissions

| Layer | Where to change it | What to check |
| --- | --- | --- |
| Server | **Settings → Permissions** | The upper limits for all regular accounts, including libraries, time, age, title rules, requests, parties, launchers, remote access and MCP. |
| Group | **Groups → Create Group** or edit a group | The rules shared by group members. Multiple memberships can affect the result. |
| User | **Users → Access → Permission Overrides** | Set individual values within the server limits. An empty field inherits the group or server setting. |

Server limits always apply to regular accounts. A group, an individual setting or a one-time approval cannot relax them. A disabled library stays unavailable. Administrators have unrestricted library access, but MCP still requires the global switch. Saving one server permission leaves the other fields unchanged.

To grant access to a complete game launcher, enable it at the server level and grant it to a group or account. It starts disabled. A stored account denial stays in effect until you change it or select inheritance. A launcher requires the PC platform and an available game stream. An age limit, a blocked game or a games allowlist stops access to the full launcher, since it can expose other titles.

When a server limit and a personal limit use different periods, both apply. For example, two starts per hour and five per day allow at most two in the first hour and three more across the rest of the day. The effective permissions show both periods.

Under **Access → Group membership**, choose **Add** or **Remove** next to an active group and confirm. Each change takes effect immediately. Check **Effective Permissions** to see how the account’s groups and limits combine.

Leave **Choose libraries for this account** off to inherit library access. Turn it on and save an empty selection to block access to every library. For numeric overrides, clearing a field restores inheritance. An explicit zero remains a limit.

**Reset permissions** restores inherited MCP, library and limit settings and removes the explicit launcher grant. Remote access and access schedules stay unchanged.

### Common access problems

- **Missing library**. Check the [library](libraries.md) is enabled, then compare **Allowed Libraries** at all three levels. An age limit can still restrict individual movies or shows.
- **Direct playback works but conversion fails**. Check **Max Concurrent Transcodings**. A value of zero disables transcoding. Also check [Transcoding](transcoding.md).
- **Game will not start**. Check **Max Game Streams**, existing sessions and the [runner](game-streaming.md).
- **Download action missing or limited**. Offline, prefetch and on-demand downloads have separate limits and periods. Check the indexer and playback limits too.

## Parental control

Set a maximum age on the server, a group or a regular account. Only administrators can change it. Within the server limit, a personal age limit takes precedence. Otherwise, the lowest age limit among the account’s active groups applies. A limit of **0** allows titles rated for all ages. [Settings → Profile → My permissions](../user-guide/settings.md#my-permissions) shows the effective limit and its source.

With a limit, unrated movies, series and games need approval. Episodes use their own rating first, then the season and show. Music and books can have no rating. An administrator account has unrestricted library access, so use a regular account to check the result.

Check the ratings in your catalog before enabling a limit. For games imported from IGDB, Streamarr uses the USK age when available, then PEGI. A review score is never an age rating. A local game without a matched rating needs an administrator's decision.

Open a movie, show, episode or game, open its administration panel, choose **Minimum age for this title** and save. This local age takes precedence when refreshing metadata. Choose **No individual rating** to clear the override and let the next update import a rating again. Use [mass operations](smart-collections.md) to work on several items.

### Title rules

In **Library access**, select the library and choose **Set rule**. Search for a title and choose **Allow** or **Block**. A rule on a series or album also covers its episodes or tracks. Remove a decision to restore inheritance.

- **Allow** can override the age check, including a missing rating. Only a server-level allowance can override the server age limit. Library permissions, store access and time limits still apply.
- **Block** hides the title and prevents playback, including through parties. A block always wins.
- **Only allow listed titles** limits access to the selected titles. If several lists apply, a title must be on each one.
- **Show with a lock** lets people see titles above their age limit or outside their list. They can request a single playback if you enable that permission.

### Game platforms

Select the server's platforms under **Libraries → Games → Platforms**. To narrow that selection, open a group or the **Access** tab of a user, expand **Games** and turn on **Restrict platforms**. Leave it off to inherit. An empty selection with the switch on blocks all games. All active group selections and the account selection must permit the platform.

For example, a group that allows Nintendo 64 and Super Nintendo can limit one member to Super Nintendo by setting that member’s selection. On a game with both versions, Streamarr offers the Super Nintendo version. A saved preference for the other version stays on the account and can be used again if it becomes available. A party uses the version running on the host. A player cannot join it using a different version. The host of a shared screen and the signed-in player must both have access.

### Schedules and time budgets

To allow three hours of games each week between 19:00 and 21:00, open **Games → Usage limits**, set the time zone, add a window for the desired weekdays and set a **Weekly** budget of **180** minutes. Other libraries keep their own rules. Books and audiobooks share one library.

A window can cross midnight. Select the day on which it starts. Set one or more budgets for a day, a week beginning Monday, a calendar month or a rolling period of up to 31 days. A window and a budget can each be used alone. When several groups set limits, all apply. **Override group schedules and budgets** replaces the group time rules for that library. An empty override removes the group time limits for this library. Server limits and account login hours still apply.

The server counts observed active use. Simultaneous sessions in the same library count once. Paused playback and parked games do not count. Time already used survives a restart and clearing playback history. At the limit the server stops the affected playback and blocks new playback and offline copies. The catalog stays visible. Existing offline copies cannot be recalled remotely.

### Approving requests

Enable each permission separately under **Request permissions** on the server and grant it to a group or account. All three are off by default. Administrators receive a notification and review requests under **Administration → Requests**.

| Permission | What an approval gives |
| --- | --- |
| Request a single playback | One account can start the selected title once within 30 minutes. A film or episode can finish. For games and other open-ended sessions, choose a duration. The approval never allows a new offline copy. |
| Request extra library time | Additional active minutes across that library until the limiting budget resets. The schedule still applies. |
| Request access outside allowed hours | A temporary time window for that library. The usage budget still applies. |

A playback approval can cover a missing group or account list entry or age restriction. A server rule or explicit title block always takes precedence. Time, library and store permissions still apply. If both the window and budget have ended, review each request separately.

### Parties and Couch Play

Control joining, creating and taking a game controller separately. Disabling **Join parties** also disables the other two actions. A guest QR code requires permission on the host account to create a party and use a controller. A party code cannot override a title block or library limit.

## Invites

Turn on **Invitations** under **Settings → General**. Open **Invites** and select **+**. Enter a description and a maximum number of uses. Leave the expiry blank to use the server default. For a personal invitation, choose a short lifetime and one use.

Search by description, creator or recipient. Each card shows the invitation status, dates and usage. Open its menu to copy an available link, edit limits or delete that invitation.

To remove expired invitations for all users, open **Tasks → Cleanup → Clean up expired invitations**, select the play button and confirm. This task runs only when requested. Valid links remain available. Check the history tab for the result.

The separate [Invitations](../user-guide/friends.md#invites) page creates personal invitations.

## Devices and sessions

Open **Users**, select an account and choose **Devices** to see each device’s name, platform, status, last activity and last IP address. Select a device name to inspect its connection, playback and queue. Users can [remove their own devices](../user-guide/devices.md).

Use **Active Sessions** to inspect and stop [active playbacks](dashboard.md#active-playbacks), including shared games. Ending playback and removing device access are separate actions.

## API keys

Enable [MCP access](mcp.md) under **Settings → Permissions** to let users authorize MCP clients under **Settings → Integrations**. A block in any active group or on the account disables both MCP keys and MCP browser connections. Administrators can revoke manual MCP keys under **Users → Access**. [Home Assistant](../user-guide/home-assistant.md) uses separate personal permissions.
