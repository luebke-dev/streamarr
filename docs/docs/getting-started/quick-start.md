---
description: Follow the eleven setup steps from your private setup key to the first library scan. Check the movie folder, configure optional services and play a file.
search:
  boost: 1.4
---

# First-time setup { #set-up-your-first-library }

The setup wizard creates your first administrator account and connects your libraries. Have your setup key and one playable file ready.

After [installation](installation.md), open `/install` at the address of your new server. For the default Compose installation, that is [localhost:3000/install](http://localhost:3000/install) on the host or through an SSH tunnel.

## Prepare a movie

Place a compatible file in `data/library/movies` next to `compose.yaml`. For a custom data directory, use its `library/movies` folder. The same file has a different path inside the container.

| Location | Example |
| --- | --- |
| Linux host | `./data/library/movies/Motion Study (2025)/Motion Study (2025).mp4` |
| Streamarr library setting | `/library/movies` |

Give the service user (UID 1001 in Compose) permission to read the file and traverse the folders. Start with a file you can play directly on your device.

## Steps 1–4 · Create the administrator

1. **System Configuration**. Enter the private setup key from your server. To replace a missing or expired key, run the command below in your Compose directory. Choose **Site Name** and **Language**.
2. **System checks**. Review database access, storage and graphics devices. Check the [Lightrays host](../administration/lightrays.md) and its tested codecs. Direct playback needs a file delivery host. Direct playback works without a GPU. The included host also runs analysis and conversion jobs through Docker.
3. **Administrator Account**. Enter your first and last names, email address and password.
4. **Review account**. Select **Create account and continue**. The first account invalidates the key. If sign-in is interrupted, sign in with that account and resume the unfinished wizard at `/admin/setup`.

```bash
docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

## Step 5 · Libraries

Select **Movies**, check **Enabled** and the path `/library/movies`, then **Save**. The five libraries are predefined. Enable the ones you want to use on this server.

For a local playback test, select **Skip optional steps and review** and go to [step 11](#review). To configure services now, select **Continue**.

## Steps 6–10 · Optional services

| Step | What to check |
| --- | --- |
| **6 · Metadata** | Connect [providers](../administration/plugins.md) for artwork, descriptions and cast. This is separate from finding files. |
| **7 · Playback** | Open [Transcoding defaults](../administration/transcoding.md#transcoding-defaults) in Lightrays. The included Lightrays host can transcode on the CPU. |
| **8 · Extensions** | Add an [indexer](../administration/indexers.md) and [download client](../administration/downloaders.md) for on-demand transfers. Compose starts both internal services. Select **Use service** for the one you want. Enter your NNTP credentials for Usenet here or later in **Administration → Downloaders**. |
| **9 · Server address** | Save the origin users can reach, including the scheme and any port. Omit paths. It is used in invitations and sign-in. Saving it does not open a port. |
| **10 · Streamarr Link** | [Connect the server](../administration/link.md) for optional remote access or relayed gaming. Select **Continue** to stay local. |

## Step 11 · Review { #review }

Leave **Scan enabled libraries now** checked and select **Finish and start scan**. The scan runs in the background. Select a local result and press **Watch**. If you skip scanning, the last button reads **Go to home**.

If nothing appears, verify the mounted path and permissions, then open **Administration → Tasks** and run the [library scan](../administration/libraries.md) again.

!!! note "After setup"
    The wizard closes permanently on completion. Manage folders under **Administration → Libraries**, update the address under **Settings → General** in Administration and use [Streamarr Link](../administration/link.md) for pairing or backups. The wizard has no permanent menu entry.
