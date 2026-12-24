# Streamarr launcher images

Run from the root of a Streamarr checkout on each Linux x86-64 game host. Use the same Docker daemon as Coordinator.

```sh
python3 images/launchers/build.py --list
python3 images/launchers/build.py steam battlenet lutris
```

The example builds two local images. Steam uses one. Battle.net, Lutris and six other profiles share the other. Choose individual profile keys or use `all` to build all seven images. Run `--matrix` to inspect the build plan as JSON. The builder never pushes to a registry.

For Kubernetes, import the images into the nodes' container runtime or mirror them under the same image names in an allowed registry. The API and runner must use the same release of the inventory format.

In **Administration → Game profiles**, choose the matching launcher and **Use Streamarr image**. Keep the existing profile name and storage scope to reuse its home. Verify any exact image bindings in a private Coordinator profile before switching. Test sign-in directly inside the store.

## How it works

The API, builder and reader share [one catalog and report format](../../apps/server/src/streamarr/integrations/launchers). The shared `agent` stage contains the Python archive and start scripts. Each runtime copies it into its pinned [Games on Whales](https://games-on-whales.github.io/wildlife/) base. Build steps run without networking and verify that the base already provides Python and SQLite. The store is selected at launch. The reader accepts only profiles supported by its runtime.

Coordinator mounts only the current account and profile's report directory at `/run/streamarr-launcher`. The unprivileged reader checks existing installation records in `/home/retro` and atomically replaces `games.json` after two matching scans. It needs no new port, Docker socket or API key. The server validates reports and builds launch arguments from supported identifiers. Existing base images can launch normally without the helper.

See [Game streaming](../../docs/docs/administration/game-streaming.md#show-launchers-on-games) for store support, storage and permissions.

## Test local images

The test replaces the store entrypoint with a probe and mounts a temporary test library read-only. It uses no network, GPU, Docker socket, personal accounts or game data inside the test containers. It checks every profile on each selected image, including shared Lutris stores.

```sh
python3 tests/installation/test-launchers.py steam battlenet
```

With the pinned bases already in Podman’s local storage, you can build and test the entire catalog offline.

```sh
python3 images/launchers/build.py --engine podman --offline all
python3 tests/installation/test-launchers.py --engine podman
```
