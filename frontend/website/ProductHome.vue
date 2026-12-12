<template>
  <main>
    <section class="intro">
      <div>
        <span class="tag">Open source · Self-hosted</span>
        <h1>One library.<br /><em>Your server.</em></h1>
        <p>
          Stream media and games from the same server.
          <a class="link" href="#smart-play">Download on demand</a> right from your library.
        </p>
        <div class="actions">
          <a class="primary" href="demo/"><span aria-hidden="true">▶</span> Try the demo</a>
          <a class="outline" href="#install">Get Streamarr</a>
        </div>
        <small>Explore the film demo without an account.</small>
      </div>
      <div class="preview">
        <a href="/assets/screenshots/home.jpg" @click.exact.prevent="show('home', 'Streamarr home')"
          ><img
            width="1440"
            height="910"
            src="/assets/screenshots/previews/home-800.webp"
            srcset="
              assets/screenshots/previews/home-800.webp  800w,
              assets/screenshots/home.jpg               1440w
            "
            sizes="(max-width: 850px) 86vw, 48vw"
            alt="Streamarr home with Sintel and the Blender film collection"
            fetchpriority="high"
        /></a>
        <img
          width="824"
          height="1768"
          class="phone"
          src="/assets/screenshots/previews/phone-320.webp"
          alt="The same library on a phone"
        />
      </div>
      <div class="library-links" role="group" aria-label="Explore the library">
        <a
          v-for="[title, href, icon] in categories"
          :key="title"
          :href="href.startsWith('#') ? (href === '#gaming' ? '#gaming' : '#library') : href"
          @click="select(href)"
        >
          <svg
            viewBox="0 0 24 24"
            width="22"
            height="22"
            fill="none"
            stroke="#88d4ff"
            stroke-width="1.7"
            stroke-linejoin="round"
            stroke-linecap="round"
            aria-hidden="true"
          >
            <path :d="icon" /></svg
          >{{ title }}</a
        >
      </div>
    </section>

    <section id="library">
      <span class="tag">Media library</span>
      <h2>One search. <em>Your whole collection.</em></h2>
      <p>
        Search movies, series, music, books and audiobooks together. Follow actors and artists,
        build lists and pick up where you left off on another device.
      </p>
      <Gallery
        ref="library"
        name="Library"
        :shots="libraryShots"
        guide="user-guide/dashboard/"
        label="Explore the home screen"
      />
      <div class="shared" id="smart-play">
        <div>
          <span class="tag">Smart Play · On-demand downloads</span>
          <h3>Missing from your server? <em>Just press play.</em></h3>
          <p>
            Pick a movie, a TV episode or a song. Streamarr finds a matching release, downloads it
            and starts playback as soon as it’s ready.
          </p>
          <a class="link" href="user-guide/streaming/#smart-play">See how Smart Play works →</a>
        </div>
        <div>
          <h3>No separate request app.</h3>
          <p>
            Your household can get movies, TV shows and music directly in Streamarr. There’s no need
            to run Jellyseerr or add each title by hand.
          </p>
          <small
            >Enable downloads per <a class="link" href="administration/libraries/">library</a> and
            set
            <a class="link" href="administration/user-management/">limits for each user</a>.</small
          >
        </div>
      </div>
    </section>
    <section id="gaming" aria-labelledby="gaming-title">
      <span class="tag">Game streaming · Lightrays</span>
      <h2 id="gaming-title">One server. <em>Play, watch and listen.</em></h2>
      <p>
        Launch a game from your library and play in the browser, on desktop or on Android. Multiple
        people can play different games at the same time.
      </p>
      <Gallery
        ref="gaming"
        name="Gaming"
        :shots="gamingShots"
        guide="user-guide/games/"
        label="Game streaming guide"
      />
      <p class="link-note">
        Playing away from home?
        <a class="link" href="link/"
          >See how Streamarr Link helps when a direct connection fails →</a
        >
      </p>
      <div class="shared gaming-setup">
        <div>
          <span class="tag">Shared GPU &amp; RAM</span>
          <h3>Shared hardware. <em>Separate sessions.</em></h3>
          <p>
            Play on your PC while a friend plays a different game on their phone. You each have your
            own controls, and the same server can stream a movie to the TV and music to a tablet.
          </p>
          <small
            >Capacity depends on the games, resolution and hardware. You can set session limits for
            the server and each user.</small
          >
        </div>
        <div
          class="streams"
          role="img"
          aria-label="One Streamarr server serving a game library on a PC, live gameplay on a phone, a film on a TV and an album on a tablet"
        >
          <div v-for="[device, shot] in devices" :key="device" class="device" :class="device">
            <img :src="'/assets/screenshots/previews/' + shot + '.webp'" loading="lazy" alt="" />
          </div>
        </div>
      </div>
    </section>
    <section class="automation" id="automation">
      <div>
        <span class="tag">Library automation</span>
        <h2>Replace your <em>*arr stack.</em></h2>
        <p>
          Follow a series once. Streamarr checks RSS feeds and indexers, selects a release in your
          preferred language and quality, then downloads and imports new episodes.
        </p>
        <p>
          With <a class="link" href="#smart-play">Smart Play</a>, you can start watching while a
          compatible download is still running.
        </p>
        <a class="link" href="docs/#automate-your-library">Set up automatic downloads →</a>
      </div>
      <ol class="workflow">
        <li>
          <a href="administration/indexers/">Find a release →</a>Search Newznab and Torznab sources.
          Check for quality upgrades automatically.
        </li>
        <li>
          <a href="administration/downloaders/#the-built-in-downloader-services"
            >Three built-in downloaders →</a
          >Manage <b>Usenet</b>, <b>BitTorrent</b> and <b>Spotify</b> in one queue. Enable just the
          services you need.
        </li>
        <li>
          <a href="administration/smart-collections/">Organize your library →</a>Import files with
          artwork and metadata. Build smart collections from Trakt, IMDb or Letterboxd lists.
        </li>
      </ol>
    </section>
    <section id="sharing">
      <div class="together">
        <a
          href="/assets/screenshots/party.jpg"
          @click.exact.prevent="show('party', 'Watch parties')"
          ><img
            src="/assets/screenshots/previews/party-800.webp"
            width="1360"
            height="840"
            alt="Creating a watch party and choosing who can control playback"
            loading="lazy"
        /></a>
        <div>
          <span class="tag">Web · Desktop · Android</span>
          <h2>Movie night. <em>Any distance.</em></h2>
          <p>
            Share a six-digit code to watch together. When one person pauses, everyone stays in
            sync. Each account keeps its own history and favorites.
          </p>
          <a class="link" href="user-guide/watch-parties/">Start a watch party →</a>
        </div>
      </div>
      <div class="integrations">
        <a href="user-guide/desktop/"
          ><strong>Desktop &amp; TV →</strong>Use a controller or remote in couch mode. Play files
          directly or let the server transcode with GPU acceleration.</a
        >
        <a href="user-guide/devices/"
          ><strong>Cast &amp; go offline →</strong>Cast to Chromecast, AirPlay or DLNA. Save
          permitted titles on your device for travel.</a
        >
        <a href="administration/user-management/"
          ><strong>Run your server →</strong>Invite people, set parental controls and manage group
          permissions. Use local accounts or OIDC sign-in.</a
        >
      </div>
    </section>
    <section id="install">
      <span class="tag">Docker Compose · Preview</span>
      <h2>Start with a Linux server.</h2>
      <p>
        Run these commands with Docker Compose 2.24 or newer. The preview tracks the main channel.
      </p>
      <div class="shell">
        <pre><code ref="commands">mkdir streamarr &amp;&amp; cd streamarr
curl -fsSLo compose.yaml https://streamarr.luebke.dev/compose.yaml
echo IMAGE_TAG=main &gt; .env
docker compose up -d --wait --wait-timeout 300</code></pre>
        <q-btn flat no-caps class="outline" aria-live="polite" :label="copyLabel" @click="copy" />
      </div>
      <div class="actions">
        <a class="primary" href="http://localhost:3000/install">Open setup on this computer</a>
        <a class="outline" href="getting-started/installation/">Remote server guide →</a>
        <a class="outline" href="getting-started/quick-start/">First library →</a>
      </div>
      <p class="download">
        <a
          class="link"
          href="https://github.com/luebke-dev/streamarr/releases/tag/desktop-preview-2026.2.1-4"
          >Download Desktop Preview 4</a
        >
        · Linux and Windows
      </p>
      <small
        >For Windows,
        <a class="link" href="user-guide/desktop/#windows">install GStreamer and mpv</a> before
        launching Streamarr.</small
      >
    </section>
  </main>
  <Viewer ref="viewer" :shot="single" />
</template>
<script setup>
import { ref } from 'vue'
import { copyToClipboard } from 'quasar'
import Gallery from './ProductGallery.vue'
import Viewer from './ProductViewer.vue'

const commands = ref(null)
const copyLabel = ref('Copy')
const library = ref(null)
const gaming = ref(null)
const viewer = ref(null)
const single = ref([])
function show(file, title) {
  single.value = [file, title]
  viewer.value.show()
}
function select(href) {
  if (href === '#gaming') gaming.value.select('games')
  else if (href.startsWith('#')) library.value.select(href.slice(1))
}
async function copy() {
  try {
    await copyToClipboard(commands.value.textContent)
    copyLabel.value = 'Copied'
  } catch {
    copyLabel.value = 'Select text manually'
  }
  setTimeout(() => {
    copyLabel.value = 'Copy'
  }, 2500)
}
const categories = [
  ['Movies', '#movie', 'M3 4h18v16H3z M7 4v16 M17 4v16 M3 9h4 M3 15h4 M17 9h4 M17 15h4 M7 12h10'],
  ['TV series', '#series', 'M2 5h20v13H2z M8 21h8 M10 9l5 2.5-5 2.5z'],
  [
    'Music',
    '#audio',
    'M9 17V6l12-3v11 M9 10l12-3 M9 17a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0 M21 14a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0',
  ],
  [
    'Games',
    '#gaming',
    'M8 6h8c3 0 4 2 5 7l1 5c0 3-3 3-5 0l-2-2H9l-2 2c-2 3-5 3-5 0l1-5c1-5 2-7 5-7z M6 11h4 M8 9v4 M15 12h.2 M18 10h.2',
  ],
  ['Books', '#reader', 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14'],
  [
    'Audiobooks',
    'user-guide/books/#audiobooks',
    'M3 15v-3a9 9 0 0 1 18 0v3 M3 14h4v7H5a2 2 0 0 1-2-2z M21 14h-4v7h2a2 2 0 0 0 2-2z',
  ],
]
const devices = [
  ['television', 'sintel-800'],
  ['monitor', 'games-800'],
  ['tablet', 'audio-320'],
  ['handset', 'rdr-android-touch-320'],
]
const libraryShots = [
  [
    'movie',
    'Movies',
    'Choose audio and subtitles, then resume on another screen.',
    'Movie details with synopsis, playback controls and recommendations',
  ],
  [
    'series',
    'TV series',
    'Browse seasons, resume episodes and skip marked intros.',
    'Season details with numbered episodes, stills and runtimes',
  ],
  [
    'audio',
    'Music',
    'Queue albums, shuffle tracks and follow the lyrics while you browse.',
    'Album page with cover art, artist and numbered tracks',
  ],
  [
    'reader',
    'Books & audiobooks',
    'Read EPUBs in the browser. Organize audiobooks by title in Books.',
    'The two-page EPUB reader displaying The Lantern Keeper',
  ],
]
const gamingShots = [
  [
    'games',
    'Game library',
    'Launch Steam, Wine and RetroArch titles directly.',
    'Browser game library with posters in the Ready to play row',
  ],
  [
    'rdr-android-touch',
    'Touch controls',
    'Move and resize the controls or connect a gamepad.',
    'Android game stream with virtual sticks, a directional pad and action buttons',
  ],
  [
    'rdr-android-pip',
    'Picture-in-picture',
    'Watch a show or play music alongside your game. Adjust both volumes separately.',
    'Android gameplay with a video in the corner and playback controls above the game',
  ],
]
</script>
