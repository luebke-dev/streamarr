---
description: Connect a remote MCP client to your Streamarr server over HTTPS. Create a read-only key for a user, search local media and revoke access.
---

# Connect an MCP client

You can use MCP on your own server without a [Streamarr Link](https://streamarr.luebke.dev/link/) account or subscription. The [Model Context Protocol](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports/) endpoint runs inside the Streamarr API. A remote assistant can search your library and return links to titles without a local companion process. Use a client that supports **Streamable HTTP** and a custom **Bearer token**. OAuth-only clients cannot connect yet.

## Prepare the server

1. Configure HTTPS for your own Streamarr hostname, for example `https://media.example.org`. The client must be able to reach it. A cloud-hosted client cannot use your LAN address.
2. Set **Administration → Settings → General → Server address** to that exact origin and restart the API workers. A saved address overrides `APP_URL`. The API validates the Host and any Origin header against the configured address.
3. Forward `/api/mcp` to the same web service as the rest of the [Compose deployment](../getting-started/installation.md). Preserve the public Host, including any nonstandard port, and the Authorization, Accept and MCP-Protocol-Version headers. No extra container or port is needed. If the rest of the server is private, expose only this exact path to the client.

## Connect a client

1. In **Administration → Users**, edit the account whose library the assistant may see. Prefer an account with limited library access.
2. Expand **MCP access**, name the client and select **Create key**. Store the key immediately in the client's secret store. Streamarr only shows it once.
3. Use the displayed server URL as the Streamable HTTP endpoint. For example, enter `https://media.example.org/api/mcp`. Enter the raw key in a bearer-token field. If the client accepts HTTP headers instead, set `Authorization` to `Bearer <key>`. Keep the key out of URLs, prompts and shared configuration files.
4. Ask the assistant to list five movies with files on this server. Select **Revoke key** in the same panel to disconnect the client. Give each client a different key.

The assistant can see the results it requests, including titles and descriptions. Check the client’s data retention settings before connecting it. Library and age restrictions still apply. The key cannot authorize calls to the normal REST API. An ordinary API token cannot authorize MCP calls.

## Available tools

| Tool | Purpose | Arguments |
| --- | --- | --- |
| `search_library` | Find matching titles and descriptions | Required `query`, optional `media_type`, `page`, `limit` |
| `local_titles` | List titles with local files, including tracks and episodes | Optional `media_type`, `page`, `limit` |
| `media_details` | Read a title's description, genres and content rating | Required `guid` from either list |

Lists default to 10 items per page with a maximum of 25. The server advertises supported types such as `MOVIES` and `GAMES` in the tool schema. Tools cannot start playback, trigger downloads, change settings or return file paths.

A **401** indicates a missing, invalid or revoked MCP key. Check the public server address and reverse proxy for **403** or **421** responses. The server uses JSON responses to POST requests. A GET request in a browser can return **405** because the optional standalone event stream is disabled.
