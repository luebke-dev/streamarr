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

When you open **See All** from a row, the results keep that row’s availability filter. Remove **Local or downloadable** to include titles without a usable source. You can type to search within the row or choose a media tab. A list keeps its original order until you select a different sort. The **Trailers** filter shows titles with at least one trailer, teaser or clip.

Select **Filters** above the results to adjust your search. Remove an individual filter with the × on its chip or use **Clear all** to remove all filters. Searching without library filters can also return matches from external metadata providers.

=== "Standard filters"

    | Filter | Description |
    |--------|-------------|
    | Type | Movies, shows, games, music, books |
    | Genres | One or more genres |
    | Platforms | Game platforms |
    | Availability | Local or downloadable, local only, releases only, no source or favorites with missing files |
    | Sort by / Order | Relevance, title, release date, added, updated — ascending or descending |
    | Year from / to | A release-year range |

=== "Advanced filters"

    Expand **Advanced filters** for: studio, person, container, age rating, specific years, and whether items have a poster, backdrop, or description, are favorites, or have been played.

=== "Exclude filters"

    Expand **Exclude filters** to hide items instead: exclude genres, platforms, a person, containers, age ratings, or years.

!!! tip "Bookmark your searches"
    The query and every filter are stored in the page URL. Bookmark or share the URL to return to exactly the same filtered view later.

### Find incomplete favorites

Choose **Availability → Favorites with missing files**. You can leave the search box empty. Only favorites from your own account appear. A downloadable release still counts as missing until a local file is available.

A favorite series appears even if just one released episode is missing. Upcoming episodes and episodes without a known air date are skipped. A favorite album appears when a track is missing. Tracks on upcoming albums are excluded. Results respect your library and age restrictions.

### Browsing Without a Query

If you set filters without typing a search term, the page switches to browse mode and lists matching items from your library. That is also how genre and platform browsing works:

- **Genre tiles** on the home and library pages open the results page filtered by that genre.
- **Platform tiles** (games) open the results page filtered by that platform.

### Open a profile

Select a matching person or choose a cast member on a detail page. The profile groups film and TV credits separately. A title in a filmography may still need a file before you can play it.

## Finding Media You Don't Have Yet

Search can return local items alongside catalog matches from TMDB for movies and shows, IGDB for games and Open Library for books. The **Music** filter includes local artists, albums and songs. MusicBrainz can supply additional results. When the catalog is busy, the [music search](music.md#find-music) keeps local results available and retries the missing sections.

For music, an administrator can select the artist, album or song to import. Other newly discovered items can be queued for import automatically, and the results update live as soon as an item has been added to the library. Clicking a result that is already in the library opens its detail page right away.

A cloud warning on a category tab means that its catalog could not return complete results. Select that tab to see which source is affected and retry. Local results and matches from other sources remain visible.

If you see a title but cannot play it, open its detail page. [Smart Play](streaming.md#smart-play) explains the difference between downloading a release, requesting it and waiting for availability.
