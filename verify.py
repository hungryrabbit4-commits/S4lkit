"""Validate the device build before publishing the unconfigured template."""

import hashlib
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

APP = "Payload/Telegram.app/"
BUNDLE = "org.telescript.ios.preview"


def check_ipa(archive):
    paths = archive.namelist()
    info = plistlib.loads(archive.read(APP + "Info.plist"))
    if (info["CFBundleIdentifier"] != BUNDLE or info["CFBundleShortVersionString"] != "13.5"
            or info["CFBundleSupportedPlatforms"] != ["iPhoneOS"]):
        raise ValueError("Unexpected bundle, version or platform")
    if any(path.startswith((APP + "PlugIns/", APP + "Watch/")) and not path.endswith("/")
           for path in paths):
        raise ValueError("The template must not contain extensions or a watch app")
    if any(path.endswith(("/TelescriptAPI.plist", ".p12", ".p8", ".key")) for path in paths):
        raise ValueError("Unexpected personal configuration or signing file")
    if [path for path in paths if path.endswith(".mobileprovision")] != [APP + "embedded.mobileprovision"]:
        raise ValueError("Expected one temporary build profile")

    with tempfile.TemporaryDirectory() as folder:
        executable = Path(folder) / "Telegram"
        with archive.open(APP + info["CFBundleExecutable"]) as src, executable.open("wb") as dest:
            shutil.copyfileobj(src, dest)
        subprocess.run(["lipo", executable, "-verify_arch", "arm64"], check=True)
        raw = subprocess.check_output(["codesign", "-d", "--entitlements", ":-", executable])
        rights = plistlib.loads(raw)
        allowed = {
            "application-identifier", "com.apple.developer.team-identifier",
            "com.apple.security.application-groups", "keychain-access-groups", "get-task-allow",
        }
        if rights.keys() - allowed or not rights.get("application-identifier", "").endswith("." + BUNDLE):
            raise ValueError(f"Check device entitlements: {sorted(rights)}")


def package(source, target):
    with zipfile.ZipFile(source) as archive:
        check_ipa(archive)
        with zipfile.ZipFile(target, "x") as template:
            for member in archive.infolist():
                if member.filename.startswith("Payload/") and not member.filename.endswith(".mobileprovision"):
                    template.writestr(member, archive.read(member))
    with zipfile.ZipFile(target) as output:
        if output.testzip() is not None:
            raise ValueError("IPA integrity check failed")
    digest = hashlib.sha256()
    with open(target, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    print("Template SHA-256", digest.hexdigest())


if __name__ == "__main__":
    package(*sys.argv[1:])
