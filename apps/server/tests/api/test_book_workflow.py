"""Integration boundaries from local book discovery to resuming a reading session."""

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import select

from streamarr.infrastructure.search.elasticsearch import ElasticsearchService
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library_scanner import LibraryScanner
from streamarr.modules.libraries.types.books import BookLibraryPlugin
from streamarr.modules.media.models.genre import Genre
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchRequest, SearchType

pytestmark = pytest.mark.usefixtures("media_runner")


def make_epub(path):
    with ZipFile(path, "w") as archive:
        archive.writestr("unused.opf", "<package/>")
        archive.writestr(
            "META-INF/container.xml",
            """
            <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
              <rootfiles><rootfile full-path="Book/content.opf"/></rootfiles>
            </container>""",
        )
        archive.writestr(
            "Book/content.opf",
            """
            <package xmlns="http://www.idpf.org/2007/opf">
              <metadata xmlns:d="http://purl.org/dc/elements/1.1/">
                <d:title>One &amp; Two</d:title>
                <d:creator>A. Writer</d:creator>
                <d:language>en</d:language>
              </metadata>
            </package>""",
        )


async def test_book_scan_reconcile_and_resume(
    tmp_path, db_session, client, user_headers
):
    make_epub(tmp_path / "first.epub")
    (tmp_path / "first.pdf").write_bytes(b"%PDF")
    (tmp_path / "second.epub").write_bytes(b"invalid archive")
    plugin = BookLibraryPlugin()
    metadata = await plugin.probe_media_file(str(tmp_path / "first.epub"))
    assert metadata["author"] == "A. Writer"
    assert metadata["language"] == "en"
    entries = await plugin.scan_library(str(tmp_path))
    assert [(e["title"], len(e["files"])) for e in entries] == [
        ("One & Two", 2),
        ("second", 1),
    ]
    library = Library(
        name="Books",
        type="BOOKS",
        plugin_id="books",
        path=str(tmp_path),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()
    scanner = LibraryScanner(db_session)
    assert (await scanner.reconcile(library, entries)).added == 3
    assert (await scanner.reconcile(library, entries)).added == 0
    await db_session.commit()
    book = await db_session.scalar(
        select(MediaItem).where(MediaItem.title == "One & Two")
    )
    assert book.media_type == MediaType.BOOKS
    assert (await db_session.get(MediaItem, book.parent_guid)).title == "A. Writer"
    detail = await client.get(f"/api/media/{book.guid}", headers=user_headers)
    assert detail.status_code == 200
    assert detail.json()["is_audiobook"] is False
    assert (
        len(
            (
                await db_session.scalars(
                    select(MediaFile).where(MediaFile.media_item_guid == book.guid)
                )
            ).all()
        )
        == 2
    )

    payload = {"content_type": "book", "content_guid": str(book.guid)}
    cfi = "epubcfi(/6/4!/4/2:10)"
    mark = {"position": cfi, "label": "Chapter 1"}
    response = await client.post(
        "/api/viewing-history",
        headers=user_headers,
        json={
            **payload,
            "progress_percentage": 12.34,
            "extra_data": json.dumps(
                {"cfi": cfi, "marks": [mark, None], "other": "hidden"}
            ),
        },
    )
    assert response.status_code == 200, response.text
    result = await client.get(
        "/api/viewing-history", headers=user_headers, params=payload
    )
    assert result.status_code == 200, result.text
    (saved,) = result.json()["items"]
    assert saved["reading_cfi"] == cfi
    assert saved["reading_marks"] == [mark]
    assert saved["progress_percentage"] == pytest.approx(12.34)
    assert "hidden" not in result.text


async def test_split_audio_tracks_sorted_numerically(tmp_path):
    folder = tmp_path / "Story"
    folder.mkdir()
    for name in ("10.mp3", "2.mp3", "1.mp3"):
        (folder / name).touch()
    (entry,) = await BookLibraryPlugin().scan_library(str(tmp_path))
    assert entry["type"] == "audiobook"
    assert [file["name"] for file in entry["files"]] == ["1.mp3", "2.mp3", "10.mp3"]


async def test_book_search_index_and_partial_failure(monkeypatch, db_session):
    from streamarr.modules.search.services import search

    book = MediaItem(
        title="Book",
        media_type=MediaType.BOOKS,
        genres=[Genre(name="Fantasy")],
        external_ids=[MediaExternalId(provider="openlibrary", external_id="OL1W")],
    )
    db_session.add(book)
    await db_session.commit()
    service = ElasticsearchService()
    service.client = AsyncMock()
    service.index_prefix = "demo"
    assert await service.index_media_item(book)
    doc = service.client.index.await_args.kwargs["body"]
    service.client.bulk.return_value = {
        "items": [{"index": {"status": 201}}, {"index": {"status": 400}}]
    }
    assert await service.bulk_index([book, book]) == {"success": 1, "failed": 1}
    assert service.client.bulk.await_args.kwargs["operations"][1] == doc
    service.client.search.return_value = {
        "hits": {"total": {"value": 1}, "hits": [{"_score": 1, "_source": doc.copy()}]}
    }
    monkeypatch.setattr(search, "elasticsearch_service", service)
    request = SearchRequest(query="Book", search_type=SearchType.BOOKS)
    result = await search.SearchService(db_session)._search_local(request)
    assert service.client.search.await_args.kwargs["index"] == "demo_catalog_v1"
    (hit,) = result["hits"]
    assert hit["type"] == "books"
    assert hit["openlibrary_id"] == "OL1W"
    assert hit["genres"] == ["Fantasy"]
    assert (
        search.SearchService._filter_hits_by_allowed_libraries([hit], ["movies"]) == []
    )


def make_edition(folder):
    folder.mkdir()
    (folder / "46455-h.htm").write_text("""
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <head><title>The Project Gutenberg eBook of A Story, by An Author.</title></head>
        <body><h2>Chapter One</h2><p onclick="bad()">Hello &mdash; world</p>
        <img src="images/page.jpg"/><img src="../private.png"/>
        <script src="https://example.org/script"></script></body></html>""")
    (folder / "images").mkdir()
    (folder / "images/page.jpg").write_bytes(b"illustration")


@pytest.mark.usefixtures("token_sessions")
async def test_nested_book_download_to_reader(
    tmp_path, db_session, client, user_headers, monkeypatch, test_user
):
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.media.models.media import AvailabilityStatus
    from streamarr.modules.playback.routes import stream

    make_edition(tmp_path / "edition")
    monkeypatch.setattr(stream, "_ALLOWED_MEDIA_ROOTS", (tmp_path,))
    service = DownloadService(db_session)
    monkeypatch.setattr(
        "streamarr.modules.downloads.services.import_files.MOUNT_RETRY_DELAYS", ()
    )
    from streamarr.modules.downloads.models.downloader import Downloader
    from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
    from streamarr.modules.media.models.media import MediaRelease, MediaReleaseLink

    expected = [
        str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()
    ]
    (tmp_path / "other.pdf").write_bytes(b"unrelated")
    book = MediaItem(guid=uuid4(), media_type=MediaType.BOOKS, title="A Story")
    downloader = Downloader(
        guid=uuid4(), label="Test", type="usenet_downloader", host="http://localhost"
    )
    db_session.add_all([book, downloader])
    await db_session.flush()
    release = MediaRelease(
        guid=uuid4(), media_item_guid=book.guid, title=book.title, score=90
    )
    db_session.add(release)
    await db_session.flush()
    link = MediaReleaseLink(
        guid=uuid4(),
        media_release_guid=release.guid,
        link="https://example.org/book",
        link_type="nzb",
    )
    db_session.add(link)
    await db_session.flush()
    download = Download(
        guid=uuid4(),
        title=book.title,
        type="book",
        downloader_id=downloader.guid,
        status=DownloadStatus.COMPLETED,
        external_id="book1",
        media_release_link_guid=link.guid,
    )
    db_session.add(download)
    await db_session.commit()
    for _ in range(2):
        result = await service.handle_completed_download(
            "book1", str(tmp_path), expected
        )
        assert result["success"], result
    assert result["already_imported"]
    assert download.status == DownloadStatus.IMPORTED
    file = tmp_path / "edition/46455-h.epub"
    with ZipFile(file) as archive:
        assert archive.testzip() is None
        text = archive.read("text.xhtml")
        assert (
            b"onclick" not in text
            and b"<script" not in text
            and b"../private" not in text
        )
        assert b"#section-" in archive.read("nav.xhtml") or b"href=" in archive.read(
            "nav.xhtml"
        )
        assert any(path.startswith("images/") for path in archive.namelist())
    assert book.availability_status == AvailabilityStatus.AVAILABLE
    assert (
        await db_session.scalars(select(MediaFile).filter_by(media_item_guid=book.guid))
    ).one()
    response = await client.post(f"/api/play/{book.guid}", headers=user_headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["book_only"] and data["book_format"] == "epub"
    url = "/api/stream/book/file"
    params = {"token": data["token"]}
    partial = await client.get(url, params=params, headers={"Range": "bytes=0-3"})
    assert partial.status_code == 206
    assert partial.content == b"PK\x03\x04"
    full = await client.get(url, params=params)
    assert full.content == file.read_bytes()
    # Existing direct-file credentials cannot outlive an explicit block.
    test_user.library_rules = {"books": {"block": [str(book.guid)]}}
    await db_session.commit()
    assert (
        await client.get(url, params=params, headers={"Range": "bytes=0-3"})
    ).status_code == 403


async def test_audiobook_tracks(tmp_path, db_session, client, user_headers):
    book = MediaItem(guid=uuid4(), media_type=MediaType.BOOKS, title="Story")
    db_session.add(book)
    await db_session.flush()
    files = []
    for name in ("10.mp3", "2.mp3", "1.mp3"):
        path = tmp_path / name
        path.write_bytes(b"ID3")
        file = MediaFile(
            guid=uuid4(),
            media_item_guid=book.guid,
            file_path=str(path),
            file_name=name,
            file_size=3,
        )
        db_session.add(file)
        files.append(file)
    await db_session.commit()
    result = await client.post(
        f"/api/play/{book.guid}",
        headers=user_headers,
        params={"media_source_id": str(files[1].guid)},
    )
    assert result.status_code == 200
    data = result.json()
    assert data["audio_only"] and data["book_title"] == "Story"
    assert data["media_source_id"] == str(files[1].guid)
    assert [track["title"] for track in data["book_tracks"]] == ["1", "2", "10"]
    detail = await client.get(f"/api/media/{book.guid}", headers=user_headers)
    assert detail.status_code == 200
    assert detail.json()["is_audiobook"] is True
    minimal = await client.get(
        f"/api/media/{book.guid}", headers=user_headers, params={"load_files": False}
    )
    assert minimal.status_code == 200
    assert minimal.json()["files"] == []
    assert minimal.json()["is_audiobook"] is False
