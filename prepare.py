"""Prepare only the disposable macOS checkout of Telegram 13.5."""

import datetime
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import uuid


def configure_sources():
    files = {}

    def replace(path, before, after):
        path = Path(path)
        if path not in files:
            files[path] = path.read_text(encoding="utf-8")
        if files[path].count(before) != 1:
            raise ValueError(f"Unexpected Telegram source in {path} near {before.splitlines()[0]}")
        files[path] = files[path].replace(before, after)

    def replace_all(path, before, after, expected):
        path = Path(path)
        if path not in files:
            files[path] = path.read_text(encoding="utf-8")
        count = files[path].count(before)
        if count != expected:
            raise ValueError(f"Unexpected Telegram source in {path}: expected {expected}, found {count}")
        files[path] = files[path].replace(before, after)

    # The Bazel flag also excludes the optional widget runtime in release-13.5.
    rc = Path(".bazelrc")
    files[rc] = rc.read_text() + "\nbuild --//Telegram:disableExtensions\n"
    build = "Telegram/BUILD"
    replace(build, """        aps_fragment,
        app_groups_fragment,
        siri_fragment,
        associated_domains_fragment,
        icloud_fragment,
        apple_pay_merchants_fragment,
        unrestricted_voip_fragment,
        carplay_fragment,
        communication_notifications_fragment,
        notification_filtering_fragment,
        signin_fragment,
        background_gpu_fragment,""", """        app_groups_fragment,""")
    # Avoid competing with the installed Telegram client for its links.
    replace(build, "                <string>telegram</string>", "                <string>telescript</string>")
    replace(build, """                <string>tg</string>
                <string>tonsite</string>
                <string>ton</string>
                <string>tc</string>""", "                <string>telescript-preview</string>")
    replace(build, """    <key>CFBundleDisplayName</key>
    <string>Telegram</string>
    <key>CFBundleIdentifier</key>
    <string>{telegram_bundle_id}</string>""", """    <key>CFBundleDisplayName</key>
    <string>Telescript</string>
    <key>CFBundleIdentifier</key>
    <string>{telegram_bundle_id}</string>""")
    replace(build, """    <key>CFBundleIdentifier</key>
    <string>{telegram_bundle_id}</string>
    <key>CFBundleName</key>
    <string>Telegram</string>""", """    <key>CFBundleIdentifier</key>
    <string>{telegram_bundle_id}</string>
    <key>CFBundleName</key>
    <string>Telescript</string>""")
    replace_all(build, "When you send your location to your friends, Telegram needs access to show them a map. You also need this to send locations from an Apple Watch.", "When you send your location to your friends, Telescript needs access to show them a map. You also need this to send locations from an Apple Watch.", 1)
    replace_all(build, "When you send your location to your friends, Telegram needs access to show them a map.", "When you send your location to your friends, Telescript needs access to show them a map.", 2)

    # Only the local, pre-signing step supplies this resource.
    replace("submodules/BuildConfig/Sources/BuildConfig.m",
            """        _apiId = APP_CONFIG_API_ID;
        _apiHash = @(APP_CONFIG_API_HASH);""",
            """        NSURL *url = [[NSBundle mainBundle] URLForResource:@"TelescriptAPI" withExtension:@"plist"];
        NSDictionary *settings = url ? [NSDictionary dictionaryWithContentsOfURL:url error:NULL] : nil;
        _apiId = [settings[@"api_id"] intValue];
        _apiHash = settings[@"api_hash"] ?: @"";""")
    delegate = "submodules/TelegramUI/Sources/AppDelegate.swift"
    replace(delegate, """                var icons = [
                    PresentationAppIcon(name: \"BlueIcon\", imageName: \"BlueIcon\", isDefault: buildConfig.isAppStoreBuild),""", """                var icons = [
                    PresentationAppIcon(name: \"Telescript\", imageName: \"TelescriptPreview\", isDefault: true),
                    PresentationAppIcon(name: \"BlueIcon\", imageName: \"BlueIcon\"),""")
    replace(delegate, "        configuration.sharedContainerIdentifier = appGroupName",
            """        if FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroupName) != nil {
            configuration.sharedContainerIdentifier = appGroupName
        }""")
    replace(delegate, "        guard let appGroupUrl = maybeAppGroupUrl else {",
            """        guard let appGroupUrl = maybeAppGroupUrl ?? (try? FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true
        )) else {""")
    replace(delegate, "        let apiId: Int32 = buildConfig.apiId",
            """        guard buildConfig.apiId > 0, !buildConfig.apiHash.isEmpty else {
            let alert = UIAlertController(title: "Telescript", message: "Missing local API configuration.", preferredStyle: .alert)
            self.mainWindow?.presentNative(alert)
            return true
        }
        let apiId: Int32 = buildConfig.apiId""")
    # The standalone app may have only its private keychain group.
    replace("submodules/PasscodeCore/Sources/Passcode.swift",
            '        query[kSecAttrAccessGroup as String] = try account.hasPrefix("biometric.") ? self.environment.privateAccessGroup() : self.environment.sharedAccessGroup()',
            """        let group = try self.environment.sharedAccessGroup()
        if account.hasPrefix("biometric.") || FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group) == nil {
            query[kSecAttrAccessGroup as String] = try self.environment.privateAccessGroup()
        } else {
            query[kSecAttrAccessGroup as String] = group
        }""")
    return files


def build_configuration():
    config = json.loads(Path("build-system/appstore-configuration.json").read_text())
    config.update(api_id="0", api_hash="", bundle_id="org.telescript.ios.preview",
                  app_specific_url_scheme="telescript", enable_icloud=False, enable_siri=False,
                  is_appstore_build="false", is_internal_build="false")
    return config


def prepare_build_profile(config, work):
    # Build-only metadata for Telegram's bundled self-signed test identity.
    # Apple provisioning for a physical device is a separate operation.
    cert = Path("build-system/fake-codesigning/certs/Public.cer")
    team = config["team_id"]
    bundle = config["bundle_id"]
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)
    lifetime = datetime.timedelta(days=1)
    metadata = {
        "Version": 1,
        "UUID": str(uuid.uuid4()).upper(),
        "Name": "Telescript CI only",
        "AppIDName": "Telescript",
        "CreationDate": now,
        "ExpirationDate": now + lifetime,
        "TimeToLive": lifetime.days,
        "Platform": ["iOS"],
        "ApplicationIdentifierPrefix": [team],
        "TeamIdentifier": [team],
        "TeamName": "Telescript CI",
        "DeveloperCertificates": [cert.read_bytes()],
        "Entitlements": {
            "application-identifier": f"{team}.{bundle}",
            "com.apple.developer.team-identifier": team,
            "keychain-access-groups": [f"{team}.*"],
            "com.apple.security.application-groups": [f"group.{bundle}"],
            "get-task-allow": False,
            "aps-environment": "production",
        },
    }
    profiles = work / "ci-signing/profiles"
    profiles.mkdir(parents=True)
    out = profiles / "Telegram.mobileprovision"
    subject = subprocess.check_output(
        ["openssl", "x509", "-inform", "DER", "-in", cert, "-noout", "-subject", "-nameopt", "multiline"],
        text=True,
    )
    identity = next(line.split("=", 1)[1].strip() for line in subject.splitlines() if "commonName" in line)
    with tempfile.NamedTemporaryFile(dir=work) as source:
        plistlib.dump(metadata, source)
        source.flush()
        subprocess.run(["security", "cms", "-S", "-k", "temp.keychain", "-N", identity,
                        "-i", source.name, "-o", out], check=True)
    result = subprocess.check_output(["/usr/bin/openssl", "smime", "-inform", "der",
                                      "-verify", "-noverify", "-in", out])
    if plistlib.loads(result) != metadata:
        raise ValueError("Unexpected provisioning metadata")


if __name__ == "__main__":
    work = Path(os.environ["RUNNER_TEMP"])
    if sys.platform != "darwin" or Path.cwd() != (work / "telegram").resolve():
        sys.exit("Run only in the temporary runner checkout")
    changes = configure_sources()
    config = build_configuration()
    prepare_build_profile(config, work)
    (work / "ci-configuration.json").write_text(json.dumps(config))
    for path, content in changes.items():
        path.write_text(content, encoding="utf-8")
    patch = Path(os.environ["GITHUB_WORKSPACE"]) / "telescript.patch"
    if not patch.is_file():
        sys.exit(f"Missing Telescript source patch: {patch}")
    subprocess.run(["git", "apply", "--check", str(patch)], check=True)
    subprocess.run(["git", "apply", "--whitespace=nowarn", str(patch)], check=True)
