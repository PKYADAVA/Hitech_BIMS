# Layer on a physical Android phone: test sheet

**Status: NOT RUN.** Nothing below has been done on a real phone. Every Result cell is blank on purpose. Fill each one
in on the phone, and only call physical testing complete when every row has a result and any failure has an issue
noted. The app has been checked only by its own automated tests (347 passing) and a type check, which say nothing
about a camera, a GPS fix, a weak signal or a real keyboard.

## Before you start

| Item | Value |
|---|---|
| Build under test | the new release APK (version 0.3.3, versionCode 9), built against `https://hitechfarms.co.in/api/v1` |
| Phone model / Android version | |
| Tester / date | |
| Account used | a Layer user with Add rights on Daily Record, Egg Collection and Egg Sale, and Mobile Access on for Layer |
| Second account | a Layer user with View only, and one with no Layer rights |
| Data | production. Make entries only against a flock the owner has named for testing, and cancel or delete them afterwards through the normal screens. Keep to read-only screens otherwise |
| Signal | one run on Wi-Fi or mobile data; the offline rows below need Airplane mode |

Note which APK is installed (Settings, About) before each run. A phone still on 0.3.2 will not show the new row
figures, context strips or grade groups; that is expected, not a fault.

## Checks

| # | Area | Steps | Expected | Result (Pass / Fail / Not tried) | Notes, screenshot |
|---|---|---|---|---|---|
| 1 | Install | Install the APK over the old one (sideload). Open the app | Installs without removing data; opens; no crash | | |
| 2 | Login | Sign in with the Layer account. Close the app, open it again | Signs in; stays signed in; no second prompt | | |
| 3 | Layer navigation | Open Layer from the home. Open each section's list | Sections match the web menu for this user; nothing the user lacks is shown | | |
| 4 | Dashboard | Open the Layer dashboard | Active Flocks, Live Birds, Eggs Today show; Awaiting Action appears only when something waits | | |
| 5 | Register loading | Open Daily Record, Egg Collection, Feed Consumption, Egg Sale. Scroll to the end. Pull to refresh | Rows load in pages; no blank screen; the number of rows matches the web register for the same filters | | |
| 6 | Row figures | Look at a Daily Record row and an Egg Sale row | The key figure (Dead for a Daily Record) shows beside the status and matches the web column | | |
| 7 | Context strips | Open a new Daily Record, pick a flock and shed | A strip shows age, opening birds and the day's other changes; it changes when the flock or day changes; a flock with nothing to show draws no strip | | |
| 8 | Transaction entry | Save one Daily Record. Open it from the register | Saves as a draft; the record page leads with its key figure; the numbers match what was typed | | |
| 9 | Egg Sale grade groups | Open a new Egg Sale. Open the grade headings | One heading per grade with its boxes; the count of boxes filled shows on the heading; return and lost boxes appear only with a dispatch | | |
| 10 | Camera | On a record that takes attachments, add a photo with the camera | Asks for camera permission once; takes the photo; it appears on the record and on the web | | |
| 11 | Photo from gallery | Add a photo from the gallery; add a PDF | Both attach and open | | |
| 12 | GPS permission | Save an entry with Location allowed. Then deny Location in Settings and save another | Allowed: the position is stored. Denied: the entry still saves, with no position and no error | | |
| 13 | Location capture | Save an entry outdoors and one indoors with Location on | A fix is taken within about 20 seconds or the entry saves without one; the web record shows the place and a Maps link when one was taken | | |
| 14 | Offline entry | Turn on Airplane mode. Save a Daily Record | Accepted and shown as waiting to send, not lost; the register shows it | | |
| 15 | Reconnection and sync | Turn Airplane mode off. Open the app | The waiting entry sends once; Sync status shows what went and what failed; the entry appears on the web | | |
| 16 | Duplicate prevention | Save an entry, then press Save again at once. Also save with a weak signal and press Save again before it answers | One record only on the web register, not two | | |
| 17 | Lost reply | With a weak signal, save and wait for the failure notice; press Save again | One record only; no duplicate | | |
| 18 | Permission: view only | Sign in as the View-only user | Registers open; no Add button; no Edit, Delete or workflow button on a record | | |
| 19 | Permission: no Layer rights | Sign in as the user with no Layer rights | No Layer in the menu; a typed address gets a permission message, not a crash | | |
| 20 | Permission: Mobile Access off | Switch Layer off for that user's group on the web, then reopen the app | Layer is gone from the phone; the web still works for that user | | |
| 21 | Flock and farm limits | Sign in as a user limited to one farm | Only that farm's flocks, sheds and records appear | | |
| 22 | Reports | Open three reports; use a filter; open one with a total | The totals card leads; the filter works; rows match the web | | |
| 23 | Posted entry change | As a user with Edit posted, change a posted entry | A reason is required; the change shows in Change History on the web | | |
| 24 | Dark theme and rotation | Switch the phone to dark theme; rotate the screen on a form | Text stays readable; the form keeps what was typed | | |
| 25 | Update prompt | Install an APK with a higher versionCode over this one, or publish a test update (see OTA.md) | The prompt appears once; nothing is lost; the app restarts only when told to | | |

## Result summary (fill in at the end)

| Total rows | Passed | Failed | Not tried | Issues raised |
|---|---|---|---|---|
| 25 | | | | |

Tested by: ____________  Date: ____________  Build: ____________
