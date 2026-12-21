---
description: Search the Streamarr library across media types and narrow results to find the movie, series, game or music you want.
---

# Search

Search across movies, shows, music, games, books and lists. Results can include titles you haven’t added to your library yet.

## Opening the Search

Select the magnifying glass in the toolbar, tap **Search** in the bottom navigation or press `/` outside a text field. You can also open a search directly with `/search?q=searchterm`.

Type at least two characters. Results appear directly on the search page after a short pause. Press `Enter` to search immediately. As you refine the text, the page keeps your filters and updates in place. Press `Escape` to close the input and keep the results visible.

## Search Results

The header shows the total number of matches. Select a tab to narrow the results to a media type, such as **Books** or **Movies**. Matching lists have their own section.

### People and matching titles

An unfiltered search shows up to eight people with matching names. Exact names come first, followed by names beginning with the query. Select a person to open their profile. Filtering by media type hides this row.

When the same work appears again with a matching provider ID, the results keep the local entry. A shared title alone does not merge separate works. Administrators can open an external Open Library work through the existing book importer.

### The Filter Bar

Select **Filters** above the results to adjust your search. Use **Clear all** to remove the active filters.

=== "Standard filters"

    | Filter | Description |
    |--------|-------------|
    | Type | Movies, shows, games, music, books |
    | Genres | One or more genres |
    | Platforms | Game platforms |
    | Availability | Local file, releases found, or nothing found |
    | Sort by / Order | Relevance, title, release date, added, updated — ascending or descending |
    | Year from / to | A release-year range |

=== "Advanced filters"

    Expand **Advanced filters** for: studio, person, container, age rating, specific years, and whether items have a poster, backdrop, or description, are favorites, or have been played.

=== "Exclude filters"

    Expand **Exclude filters** to hide items instead: exclude genres, platforms, a person, containers, age ratings, or years.

!!! tip "Bookmark your searches"
    The query and every filter are stored in the page URL. Bookmark or share the URL to return to exactly the same filtered view later.

### Browsing Without a Query

If you set filters without typing a search term, the page switches to browse mode and lists matching items from your library. That is also how genre and platform browsing works:

- **Genre tiles** on the home and library pages open the results page filtered by that genre.
- **Platform tiles** (games) open the results page filtered by that platform.

### People

Click a cast member on any detail page to open their **person page**, with photo, biography, and full filmography split into movies and TV shows. If the filmography is not complete yet, it is imported in the background — use the **Refresh** button to reload it.

## Finding Media You Don't Have Yet

Search can return local items alongside catalog matches from TMDB for movies and shows, IGDB for games and OpenLibrary for books. The **Music** filter includes local artists, albums and songs. MusicBrainz can supply additional results. Spotify is an optional metadata source.

For music, an administrator can select the artist, album or song to import. Other newly discovered items can be queued for import automatically, and the results update live as soon as an item has been added to the library. Clicking a result that is already in the library opens its detail page right away.

!!! note "Importing on click"
    Opening a result that has not been imported yet fetches its metadata on the fly — this instant import requires administrator rights. Other users can open discovered items as soon as the automatic background import has picked them up.

!!! info "Search index"
    Local results are served by a fast full-text index with typo-tolerant matching and relevance ranking, kept in sync in the background.

## Next Steps

- [Movies & Shows](movies.md) — what you'll find on the detail pages
- [Music](music.md) and [Books](books.md) — the other library types in your results
- [Lists & Collections](lists.md) — organize what you found
- [Dashboard & Home](dashboard.md) — genre and platform sections on the home page
