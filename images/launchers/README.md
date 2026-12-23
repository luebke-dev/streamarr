# Streamarr launcher images

Run from the root of a Streamarr checkout on each Linux x86-64 game host. Use the same Docker daemon as Lightrays.

```sh
python3 images/launchers/build.py --list
python3 images/launchers/build.py steam battlenet lutris
```

Choose individual keys or use `all` for the whole catalog. The builder tags images locally. For Kubernetes, import the images into the nodes' container runtime or mirror them under the same image names in an allowed registry. The API and runner must use the same release of the inventory format.

In **Administration → Game profiles**, choose the matching launcher and **Use Streamarr image**. Keep the existing profile name and storage scope to reuse its home. Verify any exact image bindings in a private Lightrays profile before switching. Test sign-in directly inside the store.

## How it works

The API, builder and reader share [one catalog and report format](../../apps/server/src/streamarr/integrations/launchers). The builder packages only the required Python modules and start scripts with a pinned [Games on Whales](https://games-on-whales.github.io/wildlife/) base. Several stores share the Lutris layers.

Lightrays mounts only the current account and profile's report directory at `/run/streamarr-launcher`. The unprivileged reader checks existing installation records in `/home/retro` and atomically replaces `games.json` after two matching scans. It needs no new port, Docker socket or API key. The server validates reports and builds launch arguments from supported identifiers. Existing base images can launch normally without the helper.

See [Game streaming](../../docs/docs/administration/game-streaming.md#show-launchers-on-games) for store support, storage and permissions.
