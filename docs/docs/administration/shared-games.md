---
description: Prepare one PC game for several players, test the executable in fresh profiles and publish or roll back an approved version.
---

# Shared PC games

An administrator can install a compatible PC game once. Each player gets
a private home, settings and saves. The server mounts the published game
files read-only. Multiple players can use the same files at the same time
if the licence, session limits and hardware allow it.

!!! warning "Use only trusted packages"
    Only use software you have permission to install and share. Containers
    share the host kernel and GPU drivers. Decline an untrusted installer
    or evaluate it separately in a disposable virtual machine. Never enter
    a store login in a shared package, store credentials in a profile or
    put secrets in command arguments.

## Choose a compatible game

| Package | Use |
| --- | --- |
| Portable native Linux game | Select the ELF executable and the Linux runner. |
| Portable Windows game | Select the game executable and Wine. |
| Interactive offline installer | Run setup in a private stream and install into the designated destination. Keep all required data files together. |
| Unextracted disc or archive | Prepare an authorized, verified folder first. The installation manager does not mount images or unpack arbitrary archives. |
| Game requiring a live store client, network access, a shared writable game directory or elevated privileges | Use a separate [personal installation](../user-guide/games.md#opening-a-launcher). |
| GE-Proton or dedicated emulator | Use a [regular game profile](game-streaming.md#pc-runtime-settings). The managed installation path currently supports Linux and Wine on Docker. |

Managed setup, testing and play run without container network access.
The Coordinator provides the interactive video, audio and input connection
separately. Each build uses the Docker host selected when staging.

See [the installation test guide](../developer-guide/installation-tests.md)
for reproducible checks and the limits of the test packages.

## Prepare the host

1. Enable PC and the appropriate built-in Linux or Wine runner in the
   [Games library](game-streaming.md#pc-games-and-launch-profiles). Use
   matching API, worker, Coordinator, runtime broker and runner images.
   Older images without the installation contract cannot run a managed game.
2. Use a fast local filesystem for `DATA_DIR/game-installations`. Keep the
   current version, the package, any staging copy and the largest expected
   unpacked output in your space estimate. Allow extra space for private
   profiles, saves and rollback. Streamarr reserves 4 GiB when checking free
   space. The estimate does not enforce a filesystem quota.
3. In the supplied Docker Compose setup, API and worker have write access to
   the managed root. The runtime broker inspects a read-only mount of the
   same root. If using a custom deployment, expose it as `/game-installations`
   to those services. The manager needs a private directory owned by its
   service user (normally UID 1001, mode 0700). The game receives only the
   mounts for the selected attempt or version. Keep this directory outside
   the scanned library and downloader roots.

## Add a package

Open **Administration → Downloads → PC installations**. A completed PC
download goes into the queue. Open the game’s admin tools to review the same
job, previous versions or a local package. A request to download a game does
not authorize running its installer.

For a local folder, create a directory such as
`games/.install-inbox/Example-1.0/` inside the games library. Put one
complete package there. Choose **Add package** on the game's admin panel
and enter `Example-1.0` as the folder. Select the correct source, version
and edition. For a store title, use the product ID from the same store.

Requests for the same title, source, product, edition, platform, release
and components can share one job. Different selections can require another
build. The manager leaves the source files in place, including files used
by a torrent client.

## Stage and install

1. Review the file list and select the gaming host, runner and setup method.
   Include the desired optional languages and extras. Enter any additional
   required files using their exact relative names. Streamarr checks known
   gaps and required files. Only you can confirm that the last volume and
   the full package are present.
2. For an installer, choose the actual setup program, working directory
   and arguments. Put each argument in a separate field. Only add
   prerequisites that you have reviewed. Enter the expected working space
   and confirm the source and selections. Choose **Stage files**.
3. A portable build goes straight to the launch profile. For an installer,
   choose **Start setup** and open its private stream. Choose `S:\` as
   the Windows destination. Native installers receive the absolute path
   in `STREAMARR_INSTALL_TARGET`. Only the target folder survives setup.
   Keep the package read-only and skip unrelated extras and online updates.
4. Closing the stream lets you return to the same setup session. Use
   **Take over** to take control from the assistant. Wait for extraction
   and integrity checks to finish. Choose **Verify installation** after
   the installer exits successfully. The worker confirms shutdown and
   checks the output before offering it for testing.

## Verify and publish

Set the **Launch profile** to the installed game executable. Review the
arguments, working folder and runtime options. If necessary, choose reviewed
initialization steps from the installed files to run once in each new
private profile. Setup-only registry entries and files in its disposable
home cannot be relied on during play.

Enable a private working folder for games that need writable settings.
Declare separate save and mod folders relative to the installed game
directory, for example `Data/Saves` and `Data/Mods`. The game sees
private folders there. The shared assets stay read-only. Use
[game save snapshots](coordinator-saves.md) before changing versions.
Resetting an individual player's mods selects a fresh mod folder for that
version.

Choose **Start test** and open the stream. Verify that the real game
window opens and responds, then choose **Confirm launch**. Repeat in the
second fresh profile. A blank window, setup dialog or crash requires
**Revise profile**. Changing the launch profile invalidates prior checks.
The game must survive a fresh container without any installer files.

Under **Player access**, choose the eligible accounts and simultaneous
seat limit. For a store build, verify the edition, ownership and available
copies independently. Select the specific players and a positive limit.
Streamarr also checks [their synced store libraries](../user-guide/games.md#my-store-libraries).
A title match alone cannot grant access. Players requiring a private
client should use a personal installation.

Choose **Publish** after both tests pass. Only an administrator can switch
the active profile. The file history records the decision. Eligible
requesters receive a separate ready notification. Existing game,
library, platform, age, time and account restrictions continue to apply.

## Optional installation assistance

Manual setup works with both model features switched off. Configure the
[installation assistant](assistant.md#help-with-game-installation) to
request a suggestion. The model receives a limited selection of relative
program names and runner choices. You review the suggested settings before
using them.

When you enable the installation assistant, you authorize Streamarr to send
screenshots of the isolated installer to the configured model service during
assisted setup. Each request can include the frame dimensions, selected
components, destination, runner and program names. Take over before entering
any sensitive information. The agent can propose one click, enter the installation
destination, wait, request an approved program or hand control to an admin.
Check a proposed command's executable, arguments, working directory, purpose
and expected changes before choosing **Allow command once**.

An administrator can enable automatic setup for a previously checked
installer. A matching download requires a verified file list, the same
selected bytes and pinned runner. The assistant may repeat a previously
approved action only on the matching screen. Changed screens or commands,
timeouts and uncertain results require intervention. A matching installation
still needs two clean starts and an administrator's publication decision.

## Recover or roll back

| Situation | What to do |
| --- | --- |
| Missing file or insufficient space | Complete the original package or make room. Use **Check files again** or **New attempt** as appropriate. |
| Lost connection | Reopen the job on the original host. If shutdown cannot be verified, wait for that host to respond before retrying cleanup. |
| Incorrect selection or failed setup | Discard the attempt and start a fresh one. An existing published version remains available. |
| Problem after an update | Open the previous version and use **Activate this version**. A running or parked session keeps its original files until final exit. Back up saves before opening them with an older release. |
| Removing a version | End sessions that use it, including parked sessions. **Uninstall** removes the managed copy. Source files and player homes stay in place. |

Split screen uses one session and seat per player. Each temporary guest
gets an empty home that disappears at exit. Store builds require an
individual account. For details see [Couch Play](../user-guide/watch-parties.md#couch-play-on-one-device).
