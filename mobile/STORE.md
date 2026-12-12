# PumpRadar: store listing pack

## Names

- **App name:** PumpRadar: Cheap Fuel Near Me (Apple max 30 chars, Google max 30)
- **Apple subtitle (30):** Live UK petrol & diesel prices
- **Google short description (80):** Live UK fuel prices. Find the cheapest petrol or diesel that's worth the drive.
- **Category:** Apple: Navigation (secondary Travel). Google: Maps & Navigation.
- **Age rating:** 4+ / Everyone. No ads, no user content, no purchases (v1).
- **Price:** Free.
- **Support URL:** https://app.snagd.uk/fuel/ (swap to the PumpRadar domain when live)
- **Privacy policy URL:** https://app.snagd.uk/fuel/privacy
- **Apple keywords (100 chars):** petrol,diesel,fuel prices,cheapest,petrol station,garage,fuel finder,MOT,mpg,price alert,uk

## Description (both stores)

The cheapest fuel isn't always the cheapest fill-up. PumpRadar shows live petrol and diesel
prices at forecourts across the UK, then works out whether the cheaper station is actually worth
the drive once you count the fuel you'd burn getting there.

• Live prices from the UK Government Fuel Finder scheme, updated every 15 minutes
• "Worth it" or "not worth the drive" on every station, costed for your car and fill-up
• Cheapest on your route: enter where you're going and see the best stop along the way
• Price alerts: watch your local station and get a notification when it cuts or raises its price
• 7-day price history for every pump, and which day of the week is cheapest near you
• Enter your number plate to set your fuel and mpg automatically, see when your MOT and tax are due, and get a reminder before your MOT runs out
• Directions in Google Maps, Apple Maps or Waze
• No account, no ads, no tracking. Your plate stays on your phone.

Every forecourt in the UK must now report its prices to the government within 30 minutes of a
change, so PumpRadar covers the big supermarkets and brands as well as independents. Spotted a
wrong price? Report it in one tap.

Prices from the Fuel Finder scheme, vehicle details from the DVLA and DVSA, used under the Open
Government Licence. PumpRadar is not affiliated with the UK Government.

## What's new (v1.0)

First release.

## Screenshots

Taken from the app at 1290×2796 (iPhone 6.9") and 1080×2340 (Android). Retake once live prices
are flowing so the numbers are real. Order: (1) Nearby with "Worth it" verdicts, (2) Route,
(3) My car with MOT date, (4) Alerts, (5) 7-day history.

## Apple App Privacy ("nutrition label")

- **Data used to track you:** None.
- **Data linked to you:** None.
- **Data not linked to you:**
  - Location → Coarse location → App Functionality (searching nearby; not stored)
  - Identifiers → Device ID → App Functionality (push token for alerts the user turns on)
  - Other data → vehicle registration → App Functionality (sent to DVLA for lookup; not stored)
  - Usage data → Product interaction → Analytics (anonymous per-forecourt counts)

## Google Play Data safety

- Data collected: Approximate location (app functionality, not stored, not shared); Device or other
  IDs (push token, app functionality); App activity → other actions (anonymous counts).
- Data shared with third parties: No (DVLA lookup is a service provider processing on our behalf).
- Encrypted in transit: Yes. Users can request deletion: Yes (remove alerts in app, or email).
- Account creation: Not required.
- Location permission declaration: foreground only, to find nearby fuel.

## Notes for Apple review

PumpRadar is a native app with features beyond its website: native location, push price
alerts and MOT reminders through APNs, number-plate lookup that configures the app, and handoff to
Apple Maps for directions. No login is needed. To test: allow location (or type "SW4 6QE"),
tap Directions or 🔔 on any station, and enter a UK plate on the My car tab (e.g. any real UK
registration).

## Before submitting

- [ ] Fuel Finder keys on the server (live prices); DVLA key for plate lookup
- [ ] PumpRadar domain live; rebuild apps with `API_BASE` set to it
- [ ] Firebase push set up (see README) and tested on a real phone
- [ ] Privacy page reviewed (operator name, contact email)
- [ ] Screenshots retaken with live data
- [ ] Google Play: organisation account (personal accounts must run a 14-day, 12-tester closed test first)
