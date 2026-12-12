<template>
  <main>
    <section class="intro">
      <div>
        <span class="tag">Optional service · In development</span>
        <h1>Streamarr <em>Link</em></h1>
        <p>
          Reach your library away from home, relay game streams and back up your settings and watch
          history. Your optional subscription helps pay for relay servers and supports Streamarr
          development.
        </p>
        <p class="promise">
          Streamarr will always be free to self-host, with every feature included. No Link account
          required.
        </p>
        <div class="actions">
          <a class="primary" href="#features">Explore Link</a>
          <a class="outline" href="#pricing">Pilot &amp; pricing</a>
        </div>
      </div>
      <figure>
        <div class="phone-screen">
          <img
            src="/assets/screenshots/previews/rdr-android-touch-800.webp"
            alt="A game streaming from a home server to the Streamarr Android app with touch controls"
            fetchpriority="high"
          />
        </div>
        <div class="route" aria-hidden="true">
          <span>Home server</span><i></i><strong>Link relay</strong><i></i><span>Your phone</span>
        </div>
        <figcaption>One possible route when a direct game connection fails.</figcaption>
      </figure>
    </section>
    <section id="features" class="automation">
      <div>
        <span class="tag">Gaming relay</span>
        <h2>When the network <em>gets in the way.</em></h2>
        <p>
          Your server still runs the game. If your phone can reach Streamarr but the network blocks
          a direct game stream, Link can relay the traffic between them.
        </p>
      </div>
      <ol class="workflow">
        <li>
          <b>Connect your server.</b> Sign in from Admin → Streamarr Link, compare the server
          fingerprint and confirm the account. Your household keeps its existing Streamarr profiles
          and permissions.
        </li>
        <li>
          <b>Choose your relay.</b> Enable the managed TURN relay separately. Direct connections are
          still available, and your own TURN server takes priority if you’ve configured one.
        </li>
        <li>
          <b>See what you use.</b> Check the connection status and six months of estimated outgoing
          Link traffic. Direct streams and your own relay stay out of the totals.
        </li>
      </ol>
    </section>
    <section class="roadmap">
      <div>
        <span class="tag">Preview · Remote access</span>
        <h3>Your library away from home</h3>
        <p>
          Connect to your library over HTTPS without opening a port at home. An outbound tunnel
          carries the encrypted connection to your server, where your existing sign-in and access
          rules apply.
        </p>
      </div>
      <div>
        <span class="tag">Preview · Encrypted backups</span>
        <h3>Keep your settings and watch history</h3>
        <p>
          Back up your accounts, preferences and library metadata on demand or every night. Your
          server encrypts each backup before upload. Keep your recovery key to restore any of the
          last three backups.
        </p>
        <p>
          <strong>No media files are uploaded.</strong> Your movies, shows, music, books, audiobooks
          and games stay on your server, including copyrighted titles.
        </p>
      </div>
    </section>
    <section id="pricing">
      <div>
        <span class="tag">Pilot &amp; pricing</span>
        <h2>Free for the first <em>100 households</em> during the pilot.</h2>
        <p>
          Registration hasn’t opened yet. The pilot won’t require a payment method. We’ll announce
          its end in advance. You’ll only pay if you choose a subscription then.
        </p>
      </div>
      <div class="rates">
        <h3>Planned after the pilot</h3>
        <p>One household, one server, all your profiles.</p>
        <div class="rate">
          <span>Monthly</span><strong>€7.50 <small>/ month</small></strong>
        </div>
        <div class="rate">
          <span>Yearly</span><strong>€75 <small>/ year</small></strong>
        </div>
        <small
          >Prices include VAT. The yearly plan saves €15 compared with twelve monthly
          payments.</small
        >
        <small
          >We’ll use pilot data to set the included relay traffic before paid plans open. There will
          be no automatic overage charges.</small
        >
      </div>
    </section>
    <section id="install">
      <span class="tag">Open source · Always free to self-host</span>
      <h2>Run it all <em>yourself.</em></h2>
      <p>
        Host Streamarr on your hardware, use your own domain and TURN server, and keep local
        backups. Streaming, downloads, automation, AI features and MCP all work independently of
        Link. You only pay for infrastructure or third-party services you choose.
      </p>
      <div class="actions">
        <a class="primary" href="/#install">Install Streamarr</a>
        <a class="outline" href="/getting-started/installation/#your-own-turn-server"
          >Use your own TURN server</a
        >
      </div>
    </section>
  </main>
</template>
<style scoped src="./link.css"></style>
