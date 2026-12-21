---
description: Read EPUBs in Streamarr, find book details through Open Library and sync your reading position across devices.
---

# Books

Read EPUBs in Streamarr and pick up where you left off on another device. Streamarr can fetch covers and book details from **Open Library**.

## The Books Library

Open **Books** in the navigation. Your library can show favorites, unfinished books and reading lists. Select **See All** to open a full list.

[![The Books library with fourteen covers in two rows for adventures, mysteries and classic novels](../assets/screenshots/previews/books-800.webp)](../assets/screenshots/books.jpg)

In [search](search.md), enter a title or author and select **Books** to see only book results. Open a cover to view its details, add the book to a [list](lists.md) or mark it as a [favorite](favorites.md).

[![Search results for Stephen King filtered to Books, with covers for It, The Shining and other titles](../assets/screenshots/previews/reader-800.webp)](../assets/screenshots/reader.jpg)

### Audiobooks

Use the same **Books** library for ebooks and audiobooks. The scanner groups files by their parent folder. Give each title its own folder and keep the audio and ebook editions separate. A folder containing audio files is classified as an audiobook.

With the default Docker Compose paths, a library could look like this.

```text
data/library/books/
├── The Time Machine/
│   └── The Time Machine.epub
├── The Time Machine (Audio)/
│   └── The Time Machine.m4b
└── The Secret Garden/
    ├── 01.mp3
    └── 02.mp3
```

Use `/library/books` in the [Books library settings](../administration/libraries.md) and run a scan. The path must be visible inside the server container.

Open the audiobook and start playback. Its audio files become an ordered queue in the [audio player](music.md#the-audio-player). Use numbered filenames to make the order clear. The queue represents files, so a single M4B appears as one track.

### Metadata

Book metadata comes from **Open Library** (openlibrary.org) and includes:

- Title and description
- Cover art
- Author names and photos
- Subjects and genres
- First publication date

## Reading a Book

Open a book's detail page and press **Read**. What happens next depends on the file format:

| Format | How it opens |
|--------|--------------|
| **EPUB** | Streamarr’s built-in reader with adjustable text and margins |
| **PDF, CBZ, CBR** | Streamarr’s page viewer with zoom and page navigation |
| Other formats such as MOBI or AZW3 | Select **Download** to open the file in another reading app |

!!! note "Book missing?"
    A catalog match provides metadata. To read the book, Streamarr also needs a file. If your server permits on-demand downloads and a matching release is available, the app can wait for it to be imported. See [Smart Play](streaming.md#smart-play).

### The EPUB reader

Use **Chapters** to jump to a chapter. The appearance menu lets you adjust the text size and margins, or switch between dark, light and sepia backgrounds.

[![Down the Rabbit-Hole in the EPUB reader with John Tenniel’s White Rabbit illustration](../assets/screenshots/previews/epub-800.webp)](../assets/screenshots/epub.jpg)

The [illustrated edition of *Alice’s Adventures in Wonderland*](../assets/screenshots/credits.md#books-and-epub-reader) shows two pages side by side on a wide screen. The controls below the book stay visible as you read.

- The **‹** and **›** buttons turn to the previous or next page.
- Between them you'll see your position as a percentage, with a small progress bar underneath.

You can also turn pages from the keyboard:

| Key | Action |
|-----|--------|
| ++arrow-left++ | Previous page |
| ++arrow-right++ | Next page |

The keys work even while your cursor is inside the book text.

### Reading progress

Streamarr saves your position when you turn a page or jump to a chapter. Open the book on another device with the same account to continue reading. The text may wrap differently on a smaller screen.

Select **Bookmarks** and then **Add bookmark** to save a passage. Open **Bookmarks** again to return to a saved spot or remove it.

Books you start appear in your [viewing history](history.md) and in the **Continue Reading** row when your library includes it.

## Downloading Book Files

For formats the built-in reader can't display, the reader offers a **Download** button instead — use it to save the file locally and read it in a dedicated app or on an e-reader.

## Next Steps

- [Search](search.md) — find books across your library
- [Favorites](favorites.md) — heart books to keep them close
- [Lists & Collections](lists.md) — organize books into lists
- [Viewing History](history.md) — where your reading progress lives
