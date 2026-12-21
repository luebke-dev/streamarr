"""Create the macOS and tvOS build resources from the shared app brand."""

import json
import shutil

from apple_build import HERE, ICONS, render_icon, settings

GENERATED = HERE / ".generated"
ASSETS = GENERATED / "Assets.xcassets"


def catalog(path, **entries):
    path.mkdir(exist_ok=True, parents=True)
    contents = dict(info={"version": 1, "author": "xcode"}, **entries)
    (path / "Contents.json").write_text(json.dumps(contents, indent=2) + "\n")


def prepare():
    catalog(ASSETS)
    mark = ASSETS / "StreamarrMark.imageset"
    filename = "StreamarrMark.png"
    catalog(mark, images=[dict(idiom="universal", filename=filename, scale="1x")])
    shutil.copyfile(ICONS / "favicon-512x512.png", mark / filename)

    icon = ASSETS / "AppIcon.appiconset"
    icon.mkdir(exist_ok=True)
    entries = []
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"mark-{size}@{scale}x.png"
            entries.append(
                dict(
                    idiom="mac", size=f"{size}x{size}", filename=name, scale=f"{scale}x"
                )
            )
            render_icon(icon / name, size * scale)
    catalog(icon, images=entries)
    build = settings()
    build["STREAMARR_ID"] = build.pop("PRODUCT_BUNDLE_IDENTIFIER")
    (GENERATED / "Build.xcconfig").write_text(
        "".join(f"{key} = {value}\n" for key, value in build.items())
    )


if __name__ == "__main__":
    prepare()
