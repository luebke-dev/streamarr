# Changelog

Streamarr uses [calendar versions](docs/docs/developer-guide/releases.md).
Check **Upgrade notes** before updating an existing installation. Each
[GitHub release](https://github.com/luebke-dev/streamarr/releases) includes
the matching Compose file, installation tools and signed clients.

## [Unreleased]

### Upgrade notes

- Local sign-in now requires your account email address and password.
  If you saved a username in your password manager, replace it with your
  email address. QR sign-in and OIDC are unchanged.

## [2026.12.0-rc.3] - 2027-01-02

RC3 fixes pink or green video on Dolby Vision Profile 5 titles and
respects your preferred audio language during direct playback. It also
improves large download queues and the first-run wizard.

### Upgrade notes

- **Server operators** should [back up](docs/docs/administration/maintenance.md#backups)
  and let active games, transcodes and transfers finish. Update the server,
  Coordinator, downloaders and clients together. RC3 adds no database
  migrations over RC2.
- **Custom integrations** using the old setup, library or naming routes
  must switch to the [current endpoints](docs/docs/administration/updates.md#upgrading-from-rc2).
  Existing installations keep their settings.
- **Desktop users** can select the **Beta / RC** channel. Update standalone
  Flatpak installations with Flatpak.

### Fixed

- Streamarr applies [Dolby Vision Profile 5 tone mapping](docs/docs/administration/transcoding.md#hdr-conversion)
  before playback and after seeking. It keeps the source resolution when
  only the colors need conversion.
- Android, desktop and web players honor your preferred audio language
  even when a file can play directly. An explicit track choice takes priority.
- Subtitles stay selected when you change video quality. Stopping or
  switching a video cancels pending starts and releases unused streams.
  Delayed controls for a previous episode no longer affect the companion
  video during a game.
- Late pause or resume responses can no longer reopen finished downloads.
  The queue rechecks failed jobs before removing them.
- Personal sections can be saved with empty search filters. Both admin
  views agree on which metadata providers are configured and enabled.
- Poster grids load shared quality rules once per batch, even when Redis
  is unavailable. Each title still uses its own profile.
- The API and workers reload settings after reconnecting to Redis.
  Processes without a settings subscription read the current database
  values, so a disabled video runner stays out of new jobs.

### Changed

- The [setup wizard](docs/docs/getting-started/quick-start.md) recovers
  interrupted onboarding, validates each step and saves the optional server
  address when you leave that step.
- The [download queue](docs/docs/administration/downloaders.md#monitoring-the-download-queue)
  loads history a page at a time and can refresh just the live progress.
  All three downloaders report completed jobs in batches. Imports use the
  downloader's file list when available and reject symlinked directories.
- **Continue Watching** skips game discovery when browsing other libraries.
  The player reuses track preferences and converted subtitles. It stops
  retrying HLS streams that cannot start.
- Shared settings forms, desktop requests, permission fields and IGDB
  queries replace duplicate implementations. Updated Python, Rust and
  Vue I18n dependencies.

## [2026.12.0-rc.2] - 2026-12-31

RC2 brings the same video controls to Android, desktop and the web. It also
adjusts transcoding quality to the video and connection, and makes it easier
to see what happens between pressing Play and importing a file.

### Upgrade notes

- **Server operators** should [back up](docs/docs/administration/maintenance.md#backups)
  and let games, transcodes and downloads finish. Update the server,
  Coordinator, downloaders and clients together. RC2 adds no server database
  migrations over RC1. See the [upgrade guide](docs/docs/administration/updates.md#upgrading-from-rc1).
- **Check your bitrate limit.** A saved 6 Mbit/s ceiling stays in effect.
  For [automatic video bitrate](docs/docs/administration/transcoding.md#automatic-video-bitrate),
  open **Administration → Coordinator → Transcoding defaults** and set
  **Maximum video bitrate** to **Automatic**. The resolution limit still applies.
- **Desktop users** on RC1 can use the **Beta / RC** channel. Update a
  standalone Flatpak with Flatpak. If you are still on Beta 6, follow the
  [manual upgrade steps](docs/docs/administration/updates.md#upgrading-from-beta-6).

### Added

- The video player shows [gamepad shortcuts](docs/docs/user-guide/streaming.md#gamepad-shortcuts).
  Press **A** to pause or resume and **LT** or **RT** to switch episodes or
  playlist items. Android also gets favorites and song identification.
- The queue and dashboard show progress during verification, repair and
  extraction. You can pause an individual torrent to free a download slot
  and resume it later with the pieces already on disk.
- If an indexer refuses access, automatic retries stop. After restoring
  access, an admin can [retry the same job](docs/docs/administration/downloaders.md#restoring-indexer-access)
  without changing its ID or priority.
- Playback command history records the sending device and control method
  when available.

### Changed

- Automatic transcoding budgets account for resolution, frame rate, codec
  and recent transfers from the same server. Video quality stays within
  server and device limits. The player shows the resolution actually delivered.
- On-demand video and game launches share a preparation screen. When
  Streamarr selects a CAM or similar low-quality copy, it asks once per
  start before downloading or playing the file.
- Usenet can use multiple connections for a single file, keep verified
  parts across gaps and start the next transfer while extracting an archive.
- Interface settings offer English and German. Audio and subtitle language
  preferences remain independent.

### Fixed

- Seeking and switching audio tracks preserve playback limits. Cropped
  widescreen sources show their nominal resolution, and track menus stay
  readable on desktops using a light theme.
- Remote episode starts and desktop recovery avoid unnecessary repeat
  downloads. On-demand searches no longer leave the player waiting for a
  download that could not start.
- Imports handle split 7z archives, nested paths and extra PAR2 repair
  copies. Retried jobs avoid duplicate copies and duplicate library entries.
- The queue distinguishes a completed transfer from a confirmed import
  and hides pause and resume actions for jobs that have already ended.
- Favoriting a title waits for release search results before queuing it.
  Cleanup protects shared files and favorites added after playback. Partial
  scans preserve new imports.

## [2026.12.0-rc.1] - 2026-12-30

Streamarr’s first release candidate brings two more Linux packages, a shared
search catalog and more control over how your library looks. These changes
are relative to Beta 6.

### Upgrade notes

- **Desktop users** moving from Beta 6 need to install RC1 manually once.
  The older updater cannot read RC tags. From RC1 onward, **Beta / RC**
  includes release candidates. Use Flatpak to update a standalone Flatpak
  installation. See the [desktop guide](docs/docs/user-guide/desktop.md#installation).
- **Server operators** should [back up](docs/docs/administration/maintenance.md#backups)
  and let games and conversions finish before updating the stack. RC1 adds
  no database migrations over Beta 6. The `beta` container channel includes
  RC1. The `stable` and `latest` channels stay unchanged.
- **Using Elasticsearch?** Run **Reindex All Media (Elasticsearch)** once
  under **Administration → Tasks** to populate the shared catalog. The
  old indices remain intact. PostgreSQL-only servers can skip this step.
- **Mass operations have been removed** from the admin interface, API and
  scheduler. Saved rules and run history remain in the database. Scheduled
  mass edits no longer run. Smart collections and individual metadata edits
  still work. See the [Beta 6 upgrade guide](docs/docs/administration/updates.md#upgrading-from-beta-6).

### Added

- Linux users can download an **AppImage** or a **standalone Flatpak**
  alongside the DEB and RPM packages. AppImage supports signed in-app updates.
- Film details show the full **TMDB movie collection**, including visible
  entries missing from your library. Opening another part loads its details
  without starting a download.
- Game recommendations use **IGDB similar games** when available, group
  editions and fall back to genres.
- Admins can edit and protect original metadata and individual translations
  separately. Open detail pages update live and preserve edits in progress.

### Changed

- Home and library banners show title logos when available. They default to
  20 titles on Home and 10 per library. You can adjust the count. Provider
  charts come first, followed by the most played titles on your server over
  the past 14 days and available new arrivals. A banner can also feature
  something you’re continuing. Other rows still avoid duplicates.
- The optional Elasticsearch catalog covers movies, series, episodes, games,
  music, books and audiobooks. It checks matches against library permissions
  and falls back to PostgreSQL when needed.
- Game descriptions prefer the IGDB storyline. Metadata refreshes now wait
  for enabled description translations to finish before reporting the result.

### Fixed

- Game streaming avoids periodic NVENC blur and preserves more detail during
  fast camera movements when the decoder struggles. The proxy forwards the
  desktop HEVC preference, and remote game launches respect split view.
- Poster menus use localized descriptions, missing TMDB descriptions can
  fall back to another language and duplicate external links are filtered out.
- Repeat scans skip unchanged files more reliably and avoid creating duplicate
  series for an already matched folder.
- Game posters fill their frames. Game release matching distinguishes sequels
  from console tags more reliably.

## [2026.12.0-beta.6] - 2026-12-29

### Upgrade notes

- [Back up the server](docs/docs/administration/maintenance.md#backups) and
  finish active games and conversions. Follow the [Beta 5 upgrade steps](docs/docs/administration/updates.md#upgrading-from-beta-5)
  to update the server, Coordinator, runners and clients. Beta 6 adds no
  database migrations over Beta 5.
- **OIDC administrators** should check the redirect URI at the identity
  provider and in Streamarr before upgrading. Use `/api/auth/callback` on
  the public server address. The browser no longer forwards authorization
  codes from `/auth/callback`. The empty `/api/auth/background` endpoint
  has been removed.
- **Custom process commands** must use the `streamarr.runtime` package.
  The current Compose and Helm definitions already use these entry points.
  Existing queued jobs keep their identifiers.

### Added

- Choose [Wine 11.23 or Wine Staging 11.16](docs/docs/administration/game-streaming.md#wine-versions)
  for a runner, launcher, game or installation. Streamarr verifies and
  caches each build once per server. Each player keeps a private prefix.
- On a single Docker host, administrators can opt into
  [shared Battle.net updates](docs/docs/administration/advanced/battlenet.md).
  A dedicated updater stages changes separately, checks free space and
  keeps the previous version available for rollback. Active and parked
  sessions block updates to shared archives.

### Changed

- Sign-in, registration, email verification and password recovery share
  a new layout. Registration and password reset show the server's password
  requirements. First and last names have separate fields.
- [Public registration and invitations](docs/docs/administration/system-configuration.md#general)
  have independent switches. Public registration defaults to off. On an
  invite-only server, the link opens the form directly and the sign-in
  screen hides **Register**. Both paths require email verification.
- The Google Play build uses Firebase and omits billing. Beta releases go
  to the closed test after GitHub publication. The two signed GitHub APKs
  remain available separately.
- Library scans, RSS matching and download decisions share more code.
  The server groups related database queries and the API and worker use
  one task registry.

### Fixed

- [HDR conversion](docs/docs/administration/transcoding.md#hdr-conversion)
  now recognizes Dolby Vision Profile 5 even without conventional HDR
  tags and applies its metadata before rendering SDR subtitles and borders.
- Game containers can read their assigned virtual controllers when the
  Docker host's input group is configured. The game runner can also
  inspect installed firmware through the approved directory.
- Library navigation follows account permissions. MCP and the player use
  the same playback and on-demand download rules, including time limits
  and request-only access.
- The scheduler releases database and cache connections when it shuts down.

### Security

- Firmware uploads use server-defined directories. The media extractor
  receives requests over standard input to keep them out of command lines.

## [2026.12.0-beta.5] - 2026-12-28

### Upgrade notes

- Finish active games and conversions. [Back up](docs/docs/administration/maintenance.md#backups)
  the database, keys, configuration, downloader queues and game data.
  Follow the [Beta 4 upgrade checklist](docs/docs/administration/updates.md#upgrading-from-beta-4)
  before starting the new services. Update Compose, the management script,
  gaming overrides, runner hosts and clients together. Keep the old files for rollback.
- Compose applies **21 migrations** from Beta 4. `dispatch002` persists queue
  priority. `retention001` and `optimize001` add optional cleanup and optimization
  for favorites. Both start off. Review the recovery period and storage
  requirements before enabling them on a library with existing files.
- `overlay003`, `overlay004`, `overlay005` and `preview001` replace built-in
  poster presets with per-library controls for posters, Continue cards and
  previews. Custom templates remain. `usage001` starts measuring active time
  from the upgrade onward.
- `libraryaccess001`, `streamgrant001`, `permissioncaps001` and `mcpaccess001`
  add access policies and requests. Review server limits and effective access.
  Opening a full game launcher requires an explicit grant and starts disabled.
- `integrations001` and `integrations002` add revocable app connections.
  For [Home Assistant](docs/docs/user-guide/home-assistant.md) 0.2.0, update
  Streamarr first and approve the connection in **Settings → Integrations**.
  Custom API and MCP clients should use `recommendation_hidden` for feedback
  in place of ratings. Favorites remain separate.
- `runners001`, `runners002` and `runners003` separate launchers from runners.
  Check for reserved profile names **before** migration. `installs001` adds
  private store inventories and versioned installations. Shared games require
  the new `game-installations` mount on the matching hosts.
- `ytasset001` stores verified trailers separately. `assistant001` and
  `assistant002` add optional translations and installation help. Enabling
  installation assistance allows the configured model to receive installer
  screenshots. An earlier text-only setting stays off until you opt in.

### Added

- Install a [compatible PC game](docs/docs/administration/shared-games.md)
  once, test it with separate profiles and publish one read-only copy.
  Each player keeps private saves and settings. Admins can roll back a build.
- Choose Linux, Wine or a pinned GE-Proton version per game. Manage runners,
  firmware and launchers in the Games library, connect Epic, GOG or Amazon,
  and [back up individual saves](docs/docs/administration/coordinator-saves.md).
  Sync a private [store library](docs/docs/user-guide/games.md#my-store-libraries)
  to see which titles you own and which have a matching server installation.
- **Release Radar** refreshes a personal playlist every Friday with MusicBrainz
  releases from favorite and frequently played artists.
- The optional [Streamarr YouTube downloader](docs/docs/administration/downloaders.md#music-and-trailers-from-youtube)
  checks music alongside indexers and fetches trailers from the title page
  through the regular queue. Use it only for permitted downloads.
- Set age limits, title exceptions, allowed hours and time budgets per library.
  Review requests for a single playback, extra time or access outside the
  schedule. Control party participation, hosting and controller access separately.
- Explore measured play time by library, device and connection. Customize
  Home and library sections, poster badges, live previews and colors.
  Badges can show the likely playback resolution before download and
  indicate which titles you have saved on this device.
- Sign in with an email address or a unique username. Authorized users can
  manage their own [MCP access](docs/docs/administration/mcp.md) and connect
  compatible clients through the browser.
- Admins can [optimize favorite movies and series](docs/docs/administration/libraries.md#optimize-favorites),
  trim audio or subtitle tracks and restore originals from file history.
  A separate cleanup policy can reclaim space after the last favorite is removed.
- Connect one [model service](docs/docs/administration/assistant.md) for missing
  description translations and guided game setup. Each task has its own model
  and prompt. An admin still reviews and publishes the game.

### Changed

- Search shows early results while other providers respond. Home and library
  rows prioritize available titles and avoid repeats. Game editions and
  regional ROMs share a page with a choice of versions. Find trending games
  from IGDB and search your indexers for PC and console releases.
- Change rows under **Settings → Home and libraries**. The last **See All**
  card opens Search with the row’s filters. Use **Not interested** to hide
  recommendations and the new search filter to find favorites with missing files.
- Select a Continue image to resume or manage a session, or its title to
  open details. Game previews show active play time and a parking countdown.
  Controller navigation works at every interface scale. Couch mode now
  changes the size of the interface on the current device.
- Manage devices from the user’s details and banners from admin settings.
  Admins can inspect [file history](docs/docs/administration/acquisition.md#inspect-and-recover-files)
  on the title itself, including downloads, conversions and removals.
- Pressing Play promotes an existing download above episode prefetch and
  background work. Tracks from the same album can share one transfer.
  Installer snapshots now include built-in downloader queues and settings.

### Fixed

- Direct play and resume now trigger episode prefetch. Video imports prepare
  seek previews and markers. Credit detection handles end cards and short
  episodes more reliably and preserves scenes after the credits.
- Improved album matching for featured artists and label variants. Usenet
  recovers idle connections and retains verified progress.
- Scans reuse matching series. Movie releases with conflicting titles or
  identifiers are rejected. Linux desktop builds check for the embedded player.

### Security

- Restricted download descriptor requests to public HTTPS destinations,
  tightened OIDC redirect validation and confined media file operations.
  Coordinator diagnostics redact sensitive session details. Steam and
  GE-Proton can use a dedicated [sandbox profile](docs/docs/administration/game-streaming.md#apparmor-for-steam-and-ge-proton)
  on supported Docker hosts. Review the store access warning before signing in.

## [2026.12.0-beta.4] - 2026-12-25

### Upgrade notes

- Finish active games and conversions. [Back up](docs/docs/administration/maintenance.md#backups)
  the database, settings, signing keys and game directories before upgrading.
  Compose applies eight migrations at startup.
- Lightrays is now **Streamarr Coordinator**. Update the server, apps,
  runner hosts and custom proxy routes together. Older clients cannot open
  games through the new API. The `coordinator001` migration preserves
  game profiles, GPU assignments and encrypted host credentials.
- Follow the [runner upgrade steps](docs/docs/administration/updates.md#upgrading-the-docker-runner)
  when replacing Compose files and overrides. Only the networkless runtime
  service needs access to the Docker socket. Each game has a private audio server.
- For NVIDIA gaming, check the [GPU device mappings](docs/docs/administration/coordinator.md#give-docker-access-to-a-gpu)
  on both Coordinator services. Older overrides may need updating even if
  the GPU appears in Administration.
- The `launchers001` migration adds launcher profiles and a Games library
  section. Existing custom profiles keep their commands and storage. Review
  [launcher access](docs/docs/administration/game-streaming.md#show-launchers-on-games)
  before granting it to regular accounts. It starts disabled for them.
- `reviews001` separates requests from reported problems and
  `availability001` moves availability alerts into the request inbox.
  `console001` adds console filters. `partyplay001` and `partyplay002`
  track shared games and controller modes. `plays001` records repeat plays
  and keeps a single resume point for each user and title.
- Streamarr now supports only Streamarr Usenet and Streamarr Torrent.
  Finish any outstanding SABnzbd or Deluge jobs before updating. If you enabled
  the `sabnzbd` Compose profile, stop that service using the previous Compose
  file and remove the profile. The new stack leaves existing files on disk
  and no longer mounts the old service directories. Unfinished jobs appear
  as **Downloader removed** in the history. To download that release again,
  first confirm the old job has stopped and remove its entry under
  **Administration → Downloads**. Configure the
  [built-in downloaders](docs/docs/administration/downloaders.md) for new jobs.

### Added

- Music can preload the next song, crossfade for up to 12 seconds, read
  ReplayGain tags and continue a queue with similar tracks. Find the new
  [music playback settings](docs/docs/user-guide/music.md#music-playback-settings)
  under Playback. Preloading is on by default.
- Daily mix, On repeat, Rediscover and Explore use your own library and play
  history. Artist radio can also use related artists from ListenBrainz.
  MusicBrainz provides artist pages and release types.
- Resume a saved music queue on another signed-in device, including shuffle
  order and repeat. Save available tracks from an album or playlist for
  offline listening in the Android and desktop apps.
- Parties support shared game sessions. Members join as spectators and can
  take over a single controller or claim an available controller in multiplayer.
  Couch Play supports local controllers, phones, guest QR codes and separate
  streams on one or more displays. Guests can
  [use a phone as a controller](docs/docs/user-guide/watch-parties.md#use-a-phone-as-a-controller)
  in a browser or in the app without signing in.
- New console filters and [experimental emulator options](docs/docs/administration/game-streaming.md#experimental-standalone-emulators)
  help organize game libraries. Supply your own games and required system files.
- Each downloader can use its own WireGuard profile. With VPN protection on,
  transfers stop if the tunnel is unavailable. The downloader cards show
  connections, job counts and the VPN address, with controls to pause and
  resume the service. Edit credentials and VPN settings together.
- The Games library can show 14 launcher profiles and the games installed
  in your own launcher account. Launcher access is separate from direct
  game access and is unavailable to regular accounts with an age limit.
- MCP clients with game keyboard and mouse permission can type text into
  the focused game without submitting it or reading the clipboard.
- [MCP](docs/docs/administration/mcp.md) keys with both Games and Activity
  can see the title and position of picture-in-picture playback in their
  own connected game sessions through `my_game_sessions`.
- Personalize account colors in Settings. Scan a sign-in QR code from the
  profile card and open playback history from the same overview.

### Changed

- The Downloads page groups transfer information and actions on cards.
  Set speed limits independently in **Administration → Downloaders**.
  Update the API and both downloaders together.
- Requests, problems and missing media have separate administration pages.
  Availability alerts can notify you of indexer results without starting a
  download. Automatic RSS downloads and upgrades apply to favorites.
- The music catalog no longer uses Spotify. Playback history records
  separate listens and repeat viewings.
- Administration uses searchable lists for accounts and groups, with shared
  cards for indexers, downloaders and host monitoring. Friends and invitations
  use the same layout. Page titles now stay on one line in the toolbar.
- The remote control shows online players while discovery continues. The
  music library shares its header and media rows with the other libraries.

### Fixed

- The guided installer now gives the runtime service access to the selected
  NVIDIA devices. This fixes an HTTP 502 error when starting games.
- The Coordinator now uses upstream Vulkan image readback support from
  a pinned revision of `gst-wayland-display`.
- Music library pages no longer show film trailers from a shared layout.
- Episode analysis fills in missing intro and credits markers without
  reprocessing markers already found.
- User and group filters and sorting apply before pagination.
- Home stays visible on the start page. Couch mode stays in the main
  toolbar. Game details show the cover on small screens.

### Security

- Android accepts HTTPS certificates issued by user-installed certificate
  authorities. HTTPS is still required.
- Local administrators can opt in to remote administration over Streamarr
  Link per server. It stays off by default.
- The [security policy](https://github.com/luebke-dev/streamarr/security/policy) explains how to report a vulnerability
  privately on GitHub.

## [2026.12.0-beta.3] - 2026-12-23

### Upgrade notes

- Back up the database, keys, configuration and game saves. Use the release's
  `compose.yaml` and `streamarr.sh` with the same project and storage paths.
  Remove the Beta 2 `IMAGE_TAG` override to use the signed image digests.
  Update the API, Lightrays, web client and both downloaders together.
- Android and desktop require HTTPS. Check your certificate before updating.
  Install the desktop package manually once to enable signed updates.
  The [Link registration](docs/docs/administration/link.md) enables QR sign-in
  and the hosted push bridge. Direct sign-in remains available without Link.
- Compose applies five migrations after `tmdbscope001`. They add MCP grants
  (`mcpgrants001`), pending email changes (`verifychange001`), a unique
  file index (`scanclaims001`), download receipts (`handoff001`) and billing
  records (`billinglink001`). Existing MCP keys retain catalog access only.
  Check for [duplicate file records](docs/docs/administration/updates.md#upgrading-from-beta-2)
  before starting the migration.
- Streamarr starts Lightrays, the Link gateway, Usenet and Torrent with the
  standard Compose stack. The downloader APIs are internal. Review [the upgrade
  instructions](docs/docs/administration/updates.md#update-with-docker-compose)
  before changing Compose files. Existing game hosts need `gaming.yaml` and
  an explicit Docker GPU grant for hardware rendering.
- Lightrays handles file delivery, analysis and FFmpeg. The Python API and
  worker no longer need the Docker socket or Kubernetes Job permissions.
  Drain active conversions, update the proxy and runner with the server and
  check [task assignments](docs/docs/administration/coordinator.md) after upgrading.
  Hosts can share storage and select different GPUs for gaming and transcoding.
- Manage the Usenet provider and limits under **Administration → Downloaders**.
  The same form is available during setup. **Administration → Lightrays** controls the
  runner's display name and optional log collection.
- The optional Spotify downloader has been removed. If you enabled the
  `spotify` Compose profile, stop its `spotdl` service with your old Compose
  file and remove that profile from your startup configuration before updating.
  Existing files, playlists and favorites are preserved. Spotify can still
  supply metadata. For on-demand music, configure a music indexer and a
  compatible Usenet or torrent client.

### Added

- The Linux installer guides you through storage, GPU access and HTTPS.
  Run it again for health checks, backups, updates and recovery.
- [Personal MCP keys](docs/docs/administration/mcp.md) can control playback,
  launch games, manage playlists and join watch parties. Game snapshots,
  controller gestures and keyboard or mouse input each require a separate
  grant. Inputs go directly to your connected game on Lightrays.
- Desktop updates use the connected server's supported version range.
  The app can download signed Stable or Beta packages automatically and
  asks before installing and restarting. Existing desktop installations
  need one [manual upgrade](docs/docs/user-guide/desktop.md#updates).
- The [music library and player](docs/docs/user-guide/music.md) now support
  album shortcuts, a mini player, timed lyrics and sending a queue to
  another signed-in device. Songs resume at the saved position after reconnecting.
- MusicBrainz supplies artists, albums and tracklists. A local scan reads
  audio tags, disc numbers and embedded cover art.
- Experimental [Apple development targets](apps/client/native/apple/README.md)
  share the existing Quasar interface on iPhone and iPad and a SwiftUI client
  on Mac and Apple TV. These targets require Xcode and are source only.

### Changed

- Compose and Helm select the matching RetroArch image for the built-in
  profile. Custom images keep their existing settings.
- Music searches use each indexer's artist and album fields when available.
  Text search covers indexers without those fields and missing results.
  Completed albums can satisfy a request for a single track.
- The compact view of lists and playlists loads more titles as you scroll.
  Switching between posters and rows keeps previously loaded titles.
- Sign-in, registration and setup now share the Streamarr logo and slogan,
  “One server. Endless entertainment.”
- The remote control icon uses the same color as the other toolbar buttons.
- On-demand downloads can temporarily take a slot from background work.
- Each release includes a signed `SHA256SUMS` list covering the installers,
  Compose files and management script.

### Fixed

- Downloaded movies and episodes resume at the saved position offline.
  When you reconnect, a newer position from another device takes precedence.
- Android devices with older WebViews send the complete sign-in form and other
  requests through the native HTTPS client.
- Resuming a movie or episode in a browser starts at the saved position even
  when the server has already prepared several more video segments.
- In **Books**, use **Listen** for audiobooks and **Read** for ebooks.
- EPUBs keep your place when switching between screens with different page sizes.
- Browser and Android players advertise playback controls alongside games. The
  remote keeps connected players available across API workers and on networks
  without multicast discovery. Its controls return automatically after a connection loss.
  Pausing right after a server restart now also updates the remote's play button.
  Closing a tab during sign-in no longer leaves a disconnected player in the
  device list. Accounts on a shared device have separate command channels.
- When you start a video alongside a game from an assistant, the companion
  player uses your saved position and keeps episode navigation available.
  Stopping the video while it loads cancels the pending start.

### Security

- The built-in downloaders authenticate requests, restrict callbacks and
  keep failed-job cleanup inside their download directory.
- Library and age restrictions also apply to artwork and release downloads.
  Game containers run with fewer privileges on isolated networks.
- Account linking checks the provider identity. Changing a sign-in email
  requires verification. Password changes revoke other sessions.

## [2026.12.0-beta.2] - 2026-12-20

### Upgrade notes

- Back up your database, configuration and keys. Use the new `compose.yaml`
  with your existing data directory and set `IMAGE_TAG=2026.12.0-beta.2`
  in your existing environment file. Keep your other settings and profiles.
  Compose runs migration `tmdbscope001` before starting the API and workers.
  It adds the media type to existing external IDs so a movie and a series
  can share the same TMDB number. To roll back, restore the matching backup.
- If you previously supplied TURN or Usenet credentials only through Compose,
  enter them in **Game Runtimes** or the built-in Usenet downloader settings.
  The new production Compose file no longer passes these values to the services.
- New installations require a short-lived setup key. Run
  `docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key`
  on the server. The first administrator finishes setup once. Existing
  installations use the administration pages for subsequent changes.
- Streamarr no longer offers personal photo and home video libraries.
  Poster artwork and backdrops remain available.

### Added

- Viewing history groups entries by day, filters by media type and progress,
  and loads older entries automatically as you scroll. On phones, open
  **Library** in the bottom bar and select **Viewing History**.
- Lists and playlists use the library poster grid with automatic loading.
  Switch to a compact list to manage individual titles.
- Cloud Gaming groups stream quality, controls and broadcast settings. See
  the current values before opening each group.
- Play a game and watch a video side by side on desktop. Save streaming
  preferences per game and check the connection latency in the game bar.
- Rate titles from the detail page or poster menu. Explore a person's credits
  and see names and roles below cast portraits.
- Pair an optional Streamarr Link account during setup. Configure Lightrays
  network settings and session limits from the administration interface.

### Fixed

- Editing a playlist keeps it playable, including when you clear its tags.
  Its name and description can be translated in the editor.
- Background browser tabs no longer make remote media controls repeatedly
  appear and disappear on Android.
- Movie imports match existing files by provider ID, recover missing cast
  and keep artwork and playback progress together.
- Search results now stay on the search page. Recommendations and favorites
  respect the selected library. Desktop artwork falls back to the original
  image when the overlay cache misses.
- The reader respects embedded EPUB styles and keeps text clear of the controls.
  The desktop player waits for on-demand downloads to become playable.
- Catalog and administration endpoints enforce access checks. The setup
  wizard closes permanently after onboarding.

## [2026.12.0-beta.1] - 2026-12-19

### Upgrade notes

- Docker Compose defaults to `main`, an alias for tested development builds.
  Set `IMAGE_TAG=beta` to follow previews or pin the full release version.
  Keep the database and keys together when migrating. See the [installation guide](docs/docs/getting-started/installation.md).

- **PostgreSQL `mediatype` enum.** `AUTHORS` is now part of the enum. The
  migration runs with `alembic upgrade head`; without it, `/api/trailers`,
  `/api/filters` and `/api/suggestions/autocomplete/typed` answer 500.
- **Backups.** `STREAMARR_BACKUP_DIR` defaults to `/backups`, now mounted from
  `<data>/backups` in both compose variants and a dedicated PVC in the chart.
  The shell scripts under `deployment/backup/` are gone; the archive is produced
  by the app (`POST /api/backups/disaster-recovery/pg-dump` and a nightly task).

### Added

- Media library for movies, shows, music, games, books and audiobooks on one
  parent/child model, with TMDB/TVDB/IGDB/MusicBrainz/OpenLibrary metadata.
- Smart Play: press play on something not yet available and it is searched,
  downloaded and streamed as it arrives.
- Release automation: Newznab/Torznab indexers, quality and language scoring,
  SABnzbd and Deluge, plus built-in usenet, torrent and Spotify downloaders.
- Streaming: on-demand FFmpeg transcoding in disposable containers with Intel
  QuickSync, HLS delivery, direct-play negotiation, trickplay thumbnails,
  skip-intro markers, subtitles, lyrics and resume everywhere.
- Watch parties, Chromecast/AirPlay/DLNA casting, remote control of other
  signed-in devices, and per-device offline downloads.
- Cloud gaming through Lightrays: per-session WebRTC containers for Steam, Wine
  and RetroArch titles, playable in the browser or in the desktop app.
- Desktop app (Tauri 2) with a native mpv player, game streaming, couch mode,
  and `.deb`, `.rpm` and Windows NSIS installers.
- Administration: groups and permissions, parental controls, invites, OIDC SSO,
  optional Stripe memberships, Prometheus metrics and a Grafana dashboard.
- Artwork cache with a warmup that runs after scans and hourly, so posters are
  served from disk instead of upstream.
- `automation.import_mode`: a finished download can be moved into the library
  under its final name (Sonarr/Radarr behaviour) instead of being registered
  where the downloader left it. `register` stays the default because it is right
  for rclone-backed instances, where the download folder *is* the library entry.
- Naming templates (`plugin.shows.naming.*`, `plugin.movies.naming.*`) now
  actually drive folder and file names. They were shipped as settings with
  defaults, but nothing read them: the plugins always built the built-in
  Trash-style name. A configured template wins; unset keeps the old names.

### Changed

- Seasons are imported with their own TMDB namespace (`tmdb_season`). TMDB ids
  are only unique per namespace - movie 1995 is "Lara Croft: Tomb Raider" while
  season 1995 is a Star Trek: TNG season - so a season row could answer "already
  exists" for a movie and silently block its import. Attaching an external id is
  now best-effort as well: a colliding pair no longer costs the whole import.
- Licence is MIT for the whole project.
- Seasons get their folder from `plugin.shows.naming.season_folder` instead of a
  hardcoded `Season 01`, so the folder layout can be changed in one place.
- Releases publish container images to `ghcr.io/luebke-dev/streamarr-<component>`
  and `latest` follows release tags only, not the default branch.

### Fixed

- Usenet downloads no longer stall the whole pool while connections are being
  checked. The keepalive sweep held the connection-pool lock across one
  `DATE` round-trip per connection, so every `acquire()` waited for the entire
  sweep - a single hung connection froze all jobs for minutes and throughput
  collapsed to a few hundred KB/s. The probe now runs concurrently without the
  lock and tops the pool back up when a connection is lost.
- A dead usenet post aborts as soon as it is provably unrecoverable: once more
  segments are missing than the available PAR2 volumes could repair, the job
  stops instead of downloading the remaining segments of a DMCA-removed upload.
  A 14k-segment file used to occupy a job slot for many minutes and starve the
  healthy jobs of connections.
- An incomplete post reports what is actually wrong. A missing PAR2 index used
  to surface as "PAR2 repair failed: No .par2 file found", which reads like a
  repair bug although the upload itself is damaged or taken down.
- **Resuming an episode no longer plays it twice.** A transcode that starts at
  the resume point already begins there, but the player seeked to the absolute
  position again, so the same content was skipped a second time and positions
  were reported beyond the media length (Snowfall S03E07: 6574 s in a 2752 s
  file). The stored position then pointed past the end, resume sought there, the
  file ended immediately and the episode appeared to start over. The offset is
  now only applied when the player timeline really is trimmed, positions are
  clamped to the media length on both ends of the wire, and a repeated `ended`
  event can no longer auto-advance the same episode twice. Eight existing rows
  with a position beyond the end were clamped.
- **Admin → Downloads** is table-first, and the table shows what is happening
  *now*: live queue state is merged onto the rows (matched by the downloader job
  id, falling back to the release name), so a row carries the current rate and a
  remaining-time estimate computed from it — no ETA when a job is stalled.
  Failures are one truncated line with the reason as a tooltip instead of a wall
  of red text, `–` replaces empty bars, size shows `1.2 / 3.4 GB` only while
  bytes are still arriving, and a "Clear failed" action empties the graveyard.
  Nine columns became four (status dot, title, size, progress) with rate and ETA
  inline at the bar.
- `GET /api/downloads` gained `external_id` and `size_bytes` for that join.
- Card and table tokens moved out of the dashboard's scoped block into
  `css/_admin-cards.scss` (`.admin-card`, `.admin-stat*`, `.admin-table`), so
  admin pages stop re-inventing borders, radii and header styling per page. The
  table chrome fixes a real layout bug: without `table-layout: fixed` a single
  long error message pushed the table ~17,000 px wide and shoved every column
  except the title out of the viewport.
- The dashboard status chips and avatars resolve capitalised statuses
  (`Imported`, `Failed`) — the lookup maps were lowercase-only, so those rows
  rendered grey with a question-mark icon — and show translated labels instead
  of raw API values. Download rows on the dashboard also no longer render a lone
  dash as their sub-line.
- The download queue can be paused and rate-limited as a whole. **Admin →
  Downloads** gained a control card: pause/resume every configured downloader,
  a KB/s cap (`0` = unlimited), the live aggregate rate, active/queued counts
  and a progress bar per running job. It also survives a reload because the
  state is read back from the downloader, and an unreachable client no longer
  breaks the page. New endpoints: `GET /api/downloads/overview`,
  `POST /api/downloads/control/{pause,resume,speedlimit}`.
- The backlog can be filled in a controlled way. `automation.backfill_max_per_run`
  (default `0` = off) lets the six-hourly sweep re-acquire that many missing
  episodes/movies from the imported library, least-recently-searched first, so
  repeated runs walk through the backlog instead of re-queueing everything.
- The re-acquisition query no longer offers hierarchy containers to the search.
  An empty season (imported show, episodes never created) has no children, so
  the "no children = leaf" test treated it as acquirable and burned a backfill
  slot on a search that can only fail.
- A library scan no longer registers a second `media_file` row for a path it
  already knows. An import that moves a file into the library could be scanned
  while the copy was still running, which left a duplicate row next to the real
  one (a 35 MB placeholder beside the finished 3.4 GB file).
- The favourites sweep only re-acquires items it actually monitors as
  favourites. `iter_missing_monitored_leaves()` returned every monitored leaf
  without a file, so a library imported from Sonarr/Radarr (monitored, but never
  downloaded by Streamarr) was queued wholesale on the first sweep: one pass
  created 285 downloads totalling 2.6 TB, 90 of them for a single reality show
  with four files. The sweep now filters on `monitored_source="favorite"`, and
  the imported library carries its own source instead of masquerading as
  favourites.
- Promotion to the library uses the library path from the database instead of the
  built-in `/library/...` default, and records provenance: `imported_at`,
  `library_guid` and `library_root` are set when a file is moved, so a promoted
  file no longer looks like a download that was never imported.
- Episode acquisition works again. When the hierarchy got its own `SEASONS` and
  `EPISODES` types, several places kept listing only `MOVIES`/`SHOWS`: the release
  search skipped every episode, the dispatcher rejected them as unsupported, the
  show context resolved no season/episode numbers, and no library plugin parsed
  the release - which left every candidate at "480p" and the quality profile
  rejected it. No episode could be grabbed, by RSS, by the sweep or by hand.
- RSS sync polls the feed with a category filter (movies and shows) instead of the
  indexer's global newest items. On a general-purpose indexer the unfiltered feed
  is almost entirely software, so no monitored title could ever match. The window
  is configurable via `automation.rss_feed_limit` (default 100).
- An RSS hit now acquires the release it announces: the feed title is parsed for
  its season/episode and only that leaf is searched. Previously a single new
  episode triggered a backfill of the whole show, which queued every missing
  episode at once (a 13-season series would have queued its entire backlog).
- Episode downloads are no longer rejected as "wrong content" when the episode
  title is localized. The import guard compared the German title
  ("Freiheitstag") with the English release name ("Silo.S01E01.German...") and
  found no overlap; it now compares show title plus SxxExx, and SxxExx tokens no
  longer count as title tokens - otherwise two different shows looked identical.
- Importing a title by TMDB id no longer fails because of a genre. Imports that
  only see numeric genre ids tried to link genres the local table did not know,
  the foreign-key violation aborted the transaction and the swallowed error made
  every following statement fail - 39 of 87 titles could not be imported at all.
  Unknown genres are skipped and the risky writes run inside savepoints.
- Transcoding: a finished encode is no longer mistaken for a crash and restarted
  from the beginning, which had been overwriting the segments a player was
  reading (the "stream stalls every few minutes" symptom) and leaving 4.5 GB of
  duplicated segments per episode.
- Transcoding: the configured bitrate and quality now reach hardware encoders;
  before, both settings were ignored on any QSV host.
- Playback: codecs MPEG-TS cannot carry (AV1, VP9, Opus, FLAC) are no longer
  direct-copied into HLS, which used to produce a valid playlist no browser
  could play.
- Playback: a dead session no longer holds a transcode slot until the next
  six-hourly sweep, and a session's segments are removed when it ends instead of
  accumulating in `/temp`.
- Media: episodes resolve their show hierarchy, so a series no longer renders as
  `· SnullEnull`, and episode metadata refreshes use the right plugin.
- Artwork: the poster hot path caches, rate-limits on cache misses only, and no
  longer resolves DNS synchronously per image.
- Backup: the `pg_dump` path works (client tools in the image, a writable
  archive volume) instead of failing with a permission error.
- Database: the `mediatype` enum knows `AUTHORS`, which three endpoints and the
  home page needed.
