# PumpRadar phone apps

The iPhone and Android apps are a Capacitor shell around the PumpRadar web app
(`snagd/fuel/static/index.html`). The screens are bundled inside the app and talk to the live
server (`https://app.snagd.uk/fuel` until the PumpRadar domain exists, then set `API_BASE`).
Native extras: a proper location prompt, push alerts through Firebase (works on iPhone too),
and directions that open in Google Maps, Apple Maps or Waze.

App ID (both stores): `uk.pumpradar.app`. Requires Node 22+.

## One-off accounts (about £100 the first year)

| What | Cost | Where |
|---|---|---|
| Apple Developer Program | $99/year | developer.apple.com/programs (enrol as SWFour Asset Management for the company name on the listing; needs a D-U-N-S number, free, a few days) |
| Google Play Console | $25 once | play.google.com/console (organisation account; also asks for D-U-N-S) |
| Firebase project (push) | free | console.firebase.google.com |

## Push setup (once, about 20 minutes)

1. Firebase console → Add project "PumpRadar" (Analytics off).
2. Add an **Android app**, package `uk.pumpradar.app` → download `google-services.json`.
3. Add an **iOS app**, bundle ID `uk.pumpradar.app` → download `GoogleService-Info.plist`.
4. Apple Developer → Keys → new key with **Apple Push Notifications service** → download the .p8.
   Firebase → Project settings → Cloud Messaging → Apple app → upload the .p8 (with Key ID and Team ID).
5. Firebase → Project settings → Service accounts → **Generate new private key**. Copy the JSON to the
   server (e.g. `/opt/snagd/firebase.json`, `chmod 600`) and add `FCM_SERVICE_ACCOUNT=/opt/snagd/firebase.json`
   to `/opt/snagd/app/.env`, then `sudo systemctl restart snagd-web`.

## Android build

GitHub builds it on every push (Actions → Mobile apps → the run → Artifacts → `pumpradar-android`):
`app-debug.apk` installs straight onto an Android phone for testing; `app-release.aab` goes to Play.

To sign the Play bundle, make an upload key once (any machine with Java):

    keytool -genkeypair -v -keystore pumpradar.jks -alias pumpradar -keyalg RSA -keysize 2048 -validity 10000

Then add repo secrets (Settings → Secrets → Actions): `ANDROID_KEYSTORE_B64` (`base64 -w0 pumpradar.jks`),
`ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_PASSWORD`, and `GOOGLE_SERVICES_JSON` (paste the file).
Keep `pumpradar.jks` and its passwords somewhere safe: Play App Signing holds the real key, but
you need this upload key for every update.

Locally instead: Android Studio, `cd mobile && npm ci && npm run android`.

## iOS build (needs a Mac with Xcode 16+)

    cd mobile && npm ci && npm run ios

In Xcode:
1. Drag `GoogleService-Info.plist` into the **App** folder (tick "Copy items", target App).
2. App target → Signing & Capabilities → pick your team; **+ Capability** → Push Notifications.
3. Product → Archive → Distribute App → App Store Connect → Upload.
4. App Store Connect → TestFlight to try it on your phone, then submit for review.

No Mac? GitHub can check it compiles (Actions → Mobile apps → Run workflow), but uploading to
Apple needs signing certificates; a hosted service such as Codemagic or Ionic Appflow can do that
from the same repo if you'd rather not borrow a Mac.

## Updating

Most changes are to the web page and server, which go live through the normal deploy. The apps
bundle the page, so after a visible change run a new build and submit an update (bump
`versionName` in `android/app/build.gradle` and the version in Xcode). The API stays backward
compatible so older app versions keep working.

## Store listing

See `STORE.md` for the listing text, privacy answers and review notes.
