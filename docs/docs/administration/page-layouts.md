---
description: Choose the sections on Home and library pages, bind a layout to a library and troubleshoot rows that disappear for some users.
---

# Page layouts

Streamarr separates the shared page layout from each person’s [Home preferences](../user-guide/dashboard.md#change-your-home-rows). Administrators decide which sections are available. Users can reorder and hide rows on their own Home screen.

## Choose a page

Open **Administration → Page Layouts**. Look for an existing layout before selecting **Create**.

| Page | How Streamarr finds its layout |
| --- | --- |
| Home | The active layout with slug `home`. This page can mix media types. |
| A library | The active layout bound through **Library**. Without one, Streamarr falls back to the Home layout and scopes the content to the library. |

For a dedicated Games layout, enter a name and a unique slug, select **Games** in **Library**, turn on **Active** and save. A slug alone does not link a library. Avoid multiple active layouts for the same library.

## Add sections

Choose **Add Section**, then **Section Type**. Give the section a title if needed. The remaining fields depend on the type.

| Section | Good for |
| --- | --- |
| Hero Carousel | Featured titles from trending content, a list or a filtered search. |
| Continue Watching | In-progress media, the next episode and active sessions. Users see a context-dependent title such as **Continue Playing**. |
| Favorites | The signed-in user’s saved titles. |
| Specific Genre or All Genres | On Home, All Genres requires five matches per genre, or the configured row limit if lower. Individual libraries and Specific Genre can show smaller rows. |
| Latest Items | Recently added titles. |
| Launchers | [Published game profiles](game-streaming.md#show-launchers-on-games) on Games. Only users with launcher access see the cards. |
| Platforms | Systems represented in the Games library. |
| Trailers | Titles with trailer metadata. |
| List | A selected list or [smart collection](smart-collections.md). |
| Dynamic Search | A row built from saved filters. |

For example, start a Games page with a hero, the continue row, platforms and latest items. Open it with a regular account to check which titles appear.

## Inline edit mode

On Home or a library page with an editable layout, choose the pencil in the main toolbar. Add, reorder, edit or disable sections, then leave edit mode. These edits change the shared layout. The pencil disappears on other pages, including title details and search.

## A row is missing

1. Check the layout binding, active state and section filters.
2. Verify the account has [access](user-management.md#permissions) to matching titles. Check for a file in the last library scan, a configured game launch or a usable release. For downloads, check instant access, the downloader type and any temporary blocks after a failed attempt. A metadata match alone does not put a title on Home.
3. On Home, check **Settings → Home** for hidden rows. Save a reset there to restore the shared order.
4. Refresh the page after layout changes. Other devices can briefly show the previous cached layout.
