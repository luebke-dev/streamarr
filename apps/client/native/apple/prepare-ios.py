"""Create the ignored Capacitor iOS project and apply versioned native resources."""

import plistlib
import re
import subprocess

from apple_build import CAP, HERE, read, render_icon, settings

IOS = CAP / "ios"
APP = IOS / "App" / "App"
BASE = APP / "Base.lproj"
ASSETS = APP / "Assets.xcassets"
PROJECT = APP.parent / "App.xcodeproj" / "project.pbxproj"


def configure():
    # Keep cap add's SPM template, without relying on the CLI's cached
    # package-manager detection in a checkout with no previous iOS directory.
    if not IOS.exists():
        archive = CAP / "node_modules/@capacitor/cli/assets/ios-spm-template.tar.gz"
        if not archive.is_file():
            raise SystemExit("Install src-capacitor dependencies with yarn first.")
        IOS.mkdir()
        subprocess.run(["tar", "-xzf", str(archive), "-C", str(IOS)], check=True)
    if not (APP.parent / "CapApp-SPM").is_dir():
        raise SystemExit("Expected the Capacitor Swift Package Manager project.")
    conf = read(CAP / "capacitor.config.json")
    project = PROJECT.read_text()
    for setting, value in {
        **settings(),
        "IPHONEOS_DEPLOYMENT_TARGET": "16.0",
    }.items():
        project, count = re.subn(rf"(\b{setting} = )[^;]+;", rf"\g<1>{value};", project)
        if count < 2:
            raise SystemExit(f"Missing iOS project setting {setting}")
    PROJECT.write_text(project)

    file = APP / "Info.plist"
    info = plistlib.loads(file.read_bytes())
    info.update(
        CFBundleDisplayName=conf["appName"],
        CFBundleURLTypes=[{"CFBundleURLSchemes": ["streamarr"]}],
        NSLocalNetworkUsageDescription="Connect to your Streamarr server on the local network.",
        NSCameraUsageDescription="Scan a Streamarr sign-in code or share your camera in a broadcast.",
        NSMicrophoneUsageDescription="Share your microphone when you enable it for a broadcast.",
        UIBackgroundModes=["audio"],
        UIUserInterfaceStyle="Dark",
        UIRequiredDeviceCapabilities=["arm64"],
    )
    file.write_bytes(plistlib.dumps(info))
    main = BASE / "Main.storyboard"
    controller = 'customClass="StreamarrViewController" customModule="App" customModuleProvider="target"'
    scene = main.read_text().replace(
        'customClass="CAPBridgeViewController" customModule="Capacitor"', controller
    )
    if controller not in scene:
        raise SystemExit("Unexpected bridge controller template")
    main.write_text(scene)

    # The generated target contains only AppDelegate.swift. Keep sources
    # separately testable here without committing a generated Xcode project.
    source = [
        HERE / "ios/AppDelegate.swift",
        HERE / "Sources/StreamarrKit/SessionVault.swift",
    ]
    (APP / "AppDelegate.swift").write_text(
        "\n".join(file.read_text() for file in source)
    )
    icon = ASSETS / "AppIcon.appiconset"
    target = icon / read(icon / "Contents.json")["images"][0]["filename"]
    render_icon(target, 1024, opaque=True)
    splash = ASSETS / "Splash.imageset"
    for asset in read(splash / "Contents.json")["images"]:
        scale = int(asset["scale"].removesuffix("x"))
        size = 1366 * scale
        subprocess.run(
            [
                "magick",
                str(target),
                "-resize",
                str(160 * scale),
                "-gravity",
                "center",
                "-background",
                "#081329",
                "-extent",
                f"{size}x{size}",
                "PNG24:" + str(splash / asset["filename"]),
            ],
            check=True,
        )


if __name__ == "__main__":
    configure()
