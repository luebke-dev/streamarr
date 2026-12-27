"""Libretro sources compiled into the published runner.

Consumed by both the image builder and the first-launch resolver. Exclude
unrelated examples and test ROMs even from the corresponding source bundle.
"""

from typing import NamedTuple


class CoreSource(NamedTuple):
    url: str
    sha256: str
    makefile: str
    omit: tuple[str, ...] = ()


BUNDLED = {
    "freeintv": CoreSource(
        "https://codeload.github.com/libretro/FreeIntv/tar.gz/73d7dc863e0cadc798c0cdf110901dd0a0ed8c36",
        "3edccf9dd0892f76fa2caee4877d3dbea102b0f7f6e4a2c502c927b10d4ad796",
        "Makefile",
        ("open-content", "Assets"),
    ),
    "gambatte": CoreSource(
        "https://codeload.github.com/libretro/gambatte-libretro/tar.gz/5ab5012179b54dd2f8c142f324d3e714c98cecac",
        "a3191daedd1f7f27b5f6ccd5a298ef1829083a0599f340eeee968907836102c3",
        "Makefile.libretro",
    ),
    "gearcoleco": CoreSource(
        "https://codeload.github.com/drhelius/Gearcoleco/tar.gz/d3b027ec4f739e9355f0624382100811750472c0",
        "023f14e7bec906460fa756e143da7d1633081de5dab271991eea65279b1a376e",
        "platforms/libretro/Makefile",
    ),
    "gearsystem": CoreSource(
        "https://codeload.github.com/drhelius/Gearsystem/tar.gz/1fe7d1e954860f42f2916c5bd43e50f5026429fb",
        "1f7a4d08cd39e1f4b1835537eb1713e792d5130b0f60f9f7ff48cac3f77bb2c6",
        "platforms/libretro/Makefile",
    ),
    "mednafen_ngp": CoreSource(
        "https://codeload.github.com/libretro/beetle-ngp-libretro/tar.gz/a50d5ac288a81f2104ddf43195a4efdd15c72227",
        "ffeabf2a357548f3a55423d542c31bb1e08571d81d7104f8213df3bfa2eb9c9f",
        "Makefile",
    ),
    "mednafen_pce_fast": CoreSource(
        "https://codeload.github.com/libretro/beetle-pce-fast-libretro/tar.gz/2e08e70fdb558ad865b738d48ffab5b03c4716e7",
        "38d761d9fc71d87bbfe21d4599365910d34f9556fe836b3590418aba38e908ef",
        "Makefile",
    ),
    "mednafen_pcfx": CoreSource(
        "https://codeload.github.com/libretro/beetle-pcfx-libretro/tar.gz/c1650bad5fbdcc3c3ccd45e29e3983e1ccf16cff",
        "479b00626f98bf94b60b1041cbfe622b7eb80af280e642fa73ae1a5dfab018d1",
        "Makefile",
    ),
    "mednafen_saturn": CoreSource(
        "https://codeload.github.com/libretro/beetle-saturn-libretro/tar.gz/863e8760cc0a5017419b693821b18b1279f52272",
        "bd46716265c6311fde598f0668224fa4774a4b4649066237981f54dd328d93d5",
        "Makefile",
    ),
    "mednafen_supergrafx": CoreSource(
        "https://codeload.github.com/libretro/beetle-supergrafx-libretro/tar.gz/9c11dcd213a79d57d2c86313971631af801f2cdc",
        "7fbe720bd6173bac54e76b1f772b11179a3c5aae0f2d6e14f040df71311e2976",
        "Makefile",
    ),
    "mednafen_vb": CoreSource(
        "https://codeload.github.com/libretro/beetle-vb-libretro/tar.gz/3d8052cfee21bf3987545edc684c37f150155d4f",
        "8e6aeab637ed74b395e3dbd02b66031dd6f0c00cdacd2cc975b06b50111977d1",
        "Makefile",
    ),
    "mednafen_wswan": CoreSource(
        "https://codeload.github.com/libretro/beetle-wswan-libretro/tar.gz/77d26500ac23f7d30ecfd4014a9ce2bdcbe67963",
        "7f20c166817acabcec5ad682ced4a567fa9de536027f18c3da520a79c19a4149",
        "Makefile",
    ),
    "mgba": CoreSource(
        "https://codeload.github.com/libretro/mgba/tar.gz/0756cfb071bf1031b60777cfa02efa360a015c32",
        "c4364e8f998c265d6af75362185ffb55cd2903aa2b951d86e2bee8b0d21034f8",
        "CMakeLists.txt",
        ("cinema", "src/platform/3ds/bios.wav"),
    ),
    "mupen64plus_next": CoreSource(
        "https://codeload.github.com/libretro/mupen64plus-libretro-nx/tar.gz/8623e490a8773fcb6c10f424cebbdb0ac44e88ea",
        "8a1221f45668effab37a0d1cf70585e8eb5b0402637c1dafbed9b6893f0c3533",
        "Makefile",
    ),
    "neocd": CoreSource(
        "https://codeload.github.com/libretro/neocd_libretro/tar.gz/b1e04c738cb48a1dae0574b8877f6a116d270ca1",
        "fac1ec580812ce7aa962498450e1b1cc8896a786eeb2f16cfe28807dc13d2418",
        "Makefile",
    ),
    "nestopia": CoreSource(
        "https://codeload.github.com/libretro/nestopia/tar.gz/f7f5868259ded630f4d6a6cb5837d11425b37864",
        "564da39bdc4883ed003fda312db3e98fa7064b01cb98a703f8b57f31696f5cf1",
        "libretro/Makefile",
        ("source/nes_ntsc/tests",),
    ),
    "pcsx_rearmed": CoreSource(
        "https://codeload.github.com/libretro/pcsx_rearmed/tar.gz/e18c57469424764a191275868fa292da5899cb42",
        "cab06e724c17d0b5122dcfa735d548f92fc5debc17a3a726ab792b8572024aff",
        "Makefile.libretro",
    ),
    "potator": CoreSource(
        "https://codeload.github.com/libretro/potator/tar.gz/227c5f6f3ce74d32e9002ce24c1420288559a860",
        "8ce34084e6eaaa380b4c726d0632c0482393f3d23df2cac11eb6bad6952a8f21",
        "platform/libretro/Makefile",
    ),
    "prosystem": CoreSource(
        "https://codeload.github.com/libretro/prosystem-libretro/tar.gz/8a88014287c7a01cd568067e5a557d0a2b2a051f",
        "23401c8b104ef24db111bbc4b13e37f224ffe16febfb89c704c70cdb269603bc",
        "Makefile",
    ),
    "stella": CoreSource(
        "https://codeload.github.com/stella-emu/stella/tar.gz/c0541eba79d8031345a6f35fb0a68dfbe418e7e0",
        "ae6870c0eceb42c4541e702c302b47bc8fd7beae6290da4fb2b75c5beca47916",
        "src/os/libretro/Makefile",
        ("test/roms",),
    ),
}
