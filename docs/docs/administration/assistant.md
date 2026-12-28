---
description: Configure a model endpoint for media translations and optional game installation assistance.
---

# AI assistant

**Administration → Settings → AI assistant** connects Streamarr to one
OpenAI-compatible HTTPS service. Both functions start disabled. Browsing
the catalog, refreshing metadata and installing games manually work without
a model service.

## Connect once

1. Use the service's API base address, for example `https://models.example.org/v1`.
   API and worker containers must both be able to reach it and trust its
   certificate. For a private certificate authority, mount the public CA
   certificate read-only in both containers and set
   `STREAMARR_ASSISTANT_CA_FILE` to its PEM path. Only the assistant uses this
   bundle. With the variable unset it uses the system trust store. Streamarr
   verifies the hostname and rejects redirects.
   A private network address works. Loopback and link-local
   targets are blocked. Leave credentials and query parameters out of the URL.
2. Enter the optional API key and choose **Test connection**. Streamarr tries
   `GET /models`. If this service does not list models, enter a model ID in
   each feature you want to use.
3. Choose a model, edit its instructions if needed and select **Test this model**.
   Use generated or non-sensitive examples. The test sends your sample to
   the service even while the feature is disabled.
4. Enable the desired function and save. Streamarr checks changed, enabled
   models before applying the settings. **Restore default instructions**
   resets the selected prompt.

The server encrypts the stored key for the specific destination using
your installation's secret. Leave the key field empty to keep it. Replace
or explicitly remove it when changing destinations. No key is passed to the
game container. The configured service receives the requests and may retain
them according to its own policy.

### Private certificates with Compose

For a gateway signed by your own CA, save **only its public root certificate**
as `assistant-ca.pem` next to the installed `docker-compose.yml`. Add the
following to the Compose override used for your deployment. Keep any
existing service settings.

```yaml
x-assistant: &assistant
  environment:
    STREAMARR_ASSISTANT_CA_FILE: /run/streamarr-assistant-ca.pem
  volumes:
    - ./assistant-ca.pem:/run/streamarr-assistant-ca.pem:ro
services:
  backend: *assistant
  worker: *assistant
```

With `compose.dev.yaml`, use `backend-python` in place of `backend`.
Recreate the API and worker, then choose **Test connection**. A missing file,
untrusted issuer or mismatched hostname stops the connection before the
gateway receives the API key.

## Translate missing descriptions

Select the target languages. The first is used for the sample. On metadata
refresh, Streamarr checks for a provider translation first. It skips locked
or manually edited descriptions and text already known to be in the requested
language. A missing translation queues one job per title, source revision
and target language.

The text model receives the instructions, description and target language.
It has no tools. The result is stored separately alongside the language,
model, prompt revision and source revision. The original remains intact.
When the source changes, the old result stops appearing. Provider translations
take precedence over generated ones.

Search **Recent translations** by title or open the admin tools on a title.
Cancel pending work or choose **Translate again** after a prompt or model
change. The latter uses the saved settings. Changing the prompt alone does
not translate the entire library again. Cancelling discards late results.
A request that already reached the service may still finish there.

The worker makes up to three attempts for temporary failures with increasing
delays. If a translation fails, readers see the original. Disabling translation
cancels pending work and retains previously completed translations. When you
enable it again, the next metadata refresh can queue skipped descriptions.
A job you cancelled by hand stays cancelled for that source text until you
choose **Translate again**.

## Help with game installation

Choose a vision model. The test asks it to identify colors in a generated
image and hand an example password prompt to the administrator. The service
must support chat completions with an image and respond with the required
JSON. This checks compatibility and cannot guarantee correct decisions.

Enabling **Game installation assistant** also permits sending installer
screenshots to the configured model service. A suggestion uses only
candidate filenames and compatible runners. During an assisted setup,
Streamarr sends frames of the isolated installer when a decision is needed.
Use a trusted service and take over before entering sensitive data.
The assistant has no access to regular game streams or store logins.

Disabling the assistant stops further requests for installer images and
turns off automatic starts. A request already in flight may finish at the
provider. If you previously allowed text suggestions without screenshots,
the assistant stays off until you enable it again.

Set the request timeout and maximum output tokens separately for each model.
Set limits for installation steps and minutes as well. Instructions cannot
change the permitted actions, grant additional privileges, change the network
destination or publish a build. Automatic assistance requires an approved
[installation rule](shared-games.md#optional-installation-assistance).
An uncertain step needs an administrator.

## If a check fails

| Message | Check |
| --- | --- |
| Connection or authentication failed | HTTPS base address, certificate chain, API key and reachability from both services |
| Model incompatible | Model ID and support for `POST /chat/completions` with a non-streaming response |
| Image check failed | Vision support, image input policy and structured output |
| Invalid response or timeout | Prompt, response limit, timeout and model capacity |
| Translation unavailable | Existing provider text, language selection, field locks or an already queued job |

Use the status and fixed error codes for diagnosis. Avoid posting keys,
descriptions, prompt contents or installer screenshots in support requests.
