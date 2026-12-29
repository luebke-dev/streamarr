<template>
  <q-page class="auth-frame">
    <section class="auth-content" aria-labelledby="auth-title">
      <StreamarrBrand compact class="auth-brand" />
      <header>
        <h1 id="auth-title">{{ title }}</h1>
        <p v-if="description" class="auth-description">{{ description }}</p>
        <slot name="context" />
      </header>
      <slot />
      <footer>
        <slot name="footer">
          <q-btn
            flat
            no-caps
            class="auth-link"
            icon="mdi-arrow-left"
            to="/auth/login"
            :label="$t('forgotPassword.backToLogin')"
          />
        </slot>
      </footer>
    </section>
  </q-page>
</template>

<script setup>
import StreamarrBrand from 'src/shared/components/StreamarrBrand.vue'

defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
})
</script>

<style lang="scss">
.auth-frame {
  --auth-muted: #b2b5bc;
  --auth-link: var(--streamarr-primary-ink, #69b5ff);
  --auth-gap: 16px;
  display: flex;
  padding: calc(env(safe-area-inset-top) + 32px) max(env(safe-area-inset-right), 24px) 32px
    max(env(safe-area-inset-left), 24px);
  color: #fafafa;
  background:
    radial-gradient(ellipse at 42% 0, #103156 0, transparent 53%),
    linear-gradient(#060d18, #050609 76%);
  overflow-wrap: anywhere;

  .auth-brand {
    margin-bottom: 32px;
  }

  .auth-content {
    width: 100%;
    max-width: 492px;
    background: linear-gradient(160deg, #10243b 0, #0d1420 27%, #0c0f15 72%);
    padding: 38px 40px 32px;
    border-radius: 24px;
    border: 1px solid #aacfff24;
    box-shadow: 0 24px 84px #0005;
    min-width: 0;
    margin: auto;

    > header {
      margin-bottom: 26px;
    }

    h1 {
      font-size: clamp(1.75rem, 3vw, 2rem);
      line-height: 1.16;
      font-weight: 700;
      letter-spacing: -0.035em;
      margin: 0;
      text-wrap: balance;
    }

    > footer {
      text-align: center;
      color: var(--auth-muted);
      margin-top: 20px;
    }
  }

  .auth-description {
    font-size: 1rem;
    color: var(--auth-muted);
    line-height: 1.55;
    margin: 12px 0 0;
  }

  .auth-form {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--auth-gap);
  }

  .q-field {
    min-width: 0;
  }

  .q-field__control {
    border-radius: 12px;
    background: #d7e6ff0b;
    padding: 0 16px;
  }

  .q-field--outlined .q-field__control::before {
    border-color: #adcaed47;
  }

  .q-field--outlined.q-field--error .q-field__control::before {
    border-color: currentColor;
  }

  .q-field__label,
  .q-field__prepend,
  .q-field__append {
    color: var(--auth-muted);
  }

  .q-field__native {
    font-size: 1rem;
  }

  .q-field__bottom {
    padding: 7px 4px 0;
    line-height: 1.4;
  }

  .q-field--error .q-field__bottom,
  .auth-error {
    color: #ff9a9f;
  }

  .auth-error {
    display: flex;
    gap: 8px;
    align-items: center;
    margin: 0 0 var(--auth-gap);
  }

  .auth-primary,
  .auth-alternative {
    width: 100%;
    border-radius: 12px;
    min-height: 50px;
    font-weight: 600;
    font-size: 1rem;
    line-height: 1.35;
    text-transform: none;
  }

  .auth-primary {
    background: var(--q-primary);
    color: var(--streamarr-on-primary, white);
  }

  .auth-alternative {
    border: 1px solid #ffffff38;
    color: #eee;
  }

  .auth-link {
    color: var(--auth-link);
    font-size: 0.9375rem;
    font-weight: 500;
    padding: 4px 6px;
    min-height: 40px;
    border-radius: 8px;
  }

  .q-btn:focus-visible {
    outline: 2px solid var(--auth-link);
    outline-offset: 3px;
  }

  @media (max-width: 560px) {
    background:
      radial-gradient(ellipse 102% 76% at 8% -10%, #123960 0, transparent 80%),
      linear-gradient(165deg, #0a1629 0, #090e17 36%, #050609 85%);

    .auth-content {
      background: transparent;
      padding: 0;
      border: none;
      box-shadow: none;
    }
  }

  @media (max-height: 740px), (max-width: 420px) {
    --auth-gap: 14px;
    padding-top: calc(20px + env(safe-area-inset-top));

    .auth-brand {
      margin-bottom: 24px;
    }

    .auth-content > header,
    .auth-content > footer {
      margin-block: 16px;
    }
  }
}
</style>
