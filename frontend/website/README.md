# Streamarr product website

The website is a separate Quasar entry point using the existing frontend dependencies. Vite builds the client bundle and Vue renders both pages to static HTML. MkDocs owns the guides and shared screenshot assets. The Pages workflow assembles both outputs with the guest demo.

Run these commands from the repository root to preview the site without the separate demo build.

```sh
(cd docs && uv run mkdocs build --strict)
(cd frontend && yarn install --frozen-lockfile && yarn build:website)
(cd docs && uv run python check-sharing.py)
python3 -m http.server -d docs/site 8080
```

Rebuild the website after MkDocs because its clean build clears the shared output directory.
