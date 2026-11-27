# Bantay Tap 0.9.1 · by Kleis Technology

School ID attendance for Philippine schools that works on the school WiFi, with or without
internet. Learners tap their ID at the gate in the morning and at dismissal. Parents get plain text
messages, advisers get their section's attendance in the portal and on Telegram, and the DepEd SF2
fills itself in.

## How it fits together

| Part | Where | What it does |
|---|---|---|
| **Server PC** | Admin office | Runs Bantay Tap: keeps every record, the portal for teachers, the SF2, daily backups. A mid-range Windows PC is enough for 1,000+ learners. |
| **Gate tablet** | School gate | An Android tablet with a SIM, running the **Bantay Tap SMS** app: the gate screen for scanning IDs, and the parents' texts sent from its SIM. Keeps scanning and saving taps if the server PC or WiFi is down. |
| **Teachers** | Anywhere on the school WiFi | The portal at `http://<server PC address>:8765/app`, and Telegram on their phone. |
| **Parents** | Anywhere | Plain text messages. No app or internet needed. |

**Two taps a day:** tap in in the morning, tap out at dismissal. Lunch taps are optional per
schedule. A learner with no morning tap-in who taps at dismissal is recorded as afternoon only. The
no tap-out check (a time set per schedule; 30 minutes after dismissal by default) tells advisers who did not tap out or left
early, and the adviser decides in Today whether to confirm it (**Forgot to tap out**,
**Approve early exit**). The SF2 marks half days and is filled in for today only after that check.

## Install on the server PC

1. Run `BantayTap-Setup-0.9.1.exe`. Tick **Start automatically when Windows starts** and the
   **firewall** option, so the tablet and teachers' phones on the school WiFi can reach it.
2. Windows Settings > System > Power: set sleep to **Never**.
3. The first time, the **Set up your school** page asks for the school name, School ID and your
   admin account.

The data and daily backups are in `C:\ProgramData\BantayTap`. Copy the `backups` folder to a
drive kept in another room.

**Updating:** uninstall the old version in Windows Settings > Apps, then install the new one. If a
`C:\Program Files\Bantay Tap` folder is left over, delete it. **Never delete**
`C:\ProgramData\BantayTap`: that is the school's data. The database upgrades itself.

## Set up in this order

1. **Sections and schedules:** each section with its grade and adviser, and a schedule with its
   times (gate opens, late after, absent alert, dismissal, grace minutes, optional lunch).
2. **Students > Import list:** the DepEd enrollment Excel as it is. Check sex (M/F) and the parent
   mobile numbers. Each learner's **ID code** is their LRN unless the list has an ID code column.
3. **ID cards:** **Students > Print ID cards** for ready-made cards, or **Barcodes and QR codes**
   for pictures of each code to place on the school's own ID design (CR80, 85.6 x 54 mm). Existing
   school IDs work too: scan one into the learner's ID code box.
4. **Accounts:** one per adviser, subject teacher and guard. For teachers, set each section to
   **Adviser** or **Subject teacher**. Guards get a gate PIN.
5. **The gate tablet:** Settings > Text messages > choose **Android phones**, press **Pair a phone**,
   and pair the tablet in the Bantay Tap SMS app (`android/SETUP.md`). Then press **Open the gate
   screen** in the app.
6. **Settings > Telegram** (optional): the school's bot for teachers' notifications.
7. Test with a learner who has your own number, then turn off **Test mode**.

## Text messages

Texts start in **test mode**: nothing is sent, and Messages shows what would have gone out. Choose a
mode in **Settings > Text messages**:

| Mode | What you need | Notes |
|---|---|---|
| **Android phones (recommended, free)** | The gate tablet (or any Android phone) with a registered SIM and an unlimited-text promo | Works without internet over the school WiFi. Pacing, daily limits per SIM (600 by default) and quiet hours protect the SIMs. Parents can reply to the SIM's number; Bantay Tap does not read replies. |
| Semaphore | An account at semaphore.co, credits, the API key | Paid. The school's name as sender (no replies possible). Needs internet. |
| Other online service | Its API address and key | Fill in the URL, body and headers from its API guide. |
| USB modem with a SIM | A 4G LTE USB modem with an AT-command COM port, and a SIM | On the server PC. Use 4G LTE only: 2G and 3G are being switched off. |

**Same number for each parent (sticky sender, on by default):** every parent always gets texts from
the same SIM, so they can save it as a contact, and parents are split evenly over all SIMs. If every
SIM has an unlimited-text promo **to all networks**, turn off *Send from a SIM on the parent's
network*: then a school where most parents are on one network still spreads the load evenly (for
example 1,000 parents on 4 SIMs: 250 each). When a SIM is off, paused or full for the day, another
SIM sends its parents' texts until it is back. After adding a tablet, **Split parents again**
(Messages) spreads them over the new SIMs too; many parents then get a new number, so tell them first.

**Exceptions only or every tap:** untick *Arrival on time* and *Departure* in Settings > Text
messages to text parents only about late arrival, absence, early exit and no tap-out. This uses far
fewer texts, which matters for a big school on one or two SIMs.

## Scanners

- **On the gate tablet:** USB scanners through an **OTG** adapter, and Bluetooth scanners in
  keyboard (HID) mode, both at once, no setup. Set the suffix to Enter if you can. The tablet app
  reads them itself, so scans work even when the gate page does not have the focus.
- **A Bluetooth scanner that pairs but does not type** is in serial (SPP) mode. Pair it in the
  tablet's Settings > Bluetooth, then in the Bantay Tap app press **Bluetooth scanner in serial
  mode** and choose it. The gate screen shows "Scanner connected" when it is on. (BLE-only
  scanners that need their maker's app are not supported: switch those to HID or SPP.)
- **QR codes need a 2D scanner.** A 1D (laser) scanner reads barcodes only.
- **On a computer** (library, canteen, or a browser gate): keyboard-mode USB or Bluetooth scanners
  work with no setup. COM-port scanners: Settings > Scanners > tick "Also read COM-port scanners".
- Settings > Scanners has a test box that shows what a scanner sent and whose code it is.
- Students, guardians and staff share one set of codes: a code can belong to only one person.

## Try it without a scanner

1. Open the portal and sign in with your admin account.
2. Open **Students**, click **Import list**, and choose `sample-students.csv`.
3. Open the gate screen (**Gate screen** at the top of the portal). Type `20260001` and press
   Enter. A scanner does exactly this.

## Daily use

- **Today** (advisers and subject teachers): the day's attendance per section. Advisers confirm
  afternoons with **Forgot to tap out** or **Approve early exit**, excuse absences, and open each
  learner's history.
- **SF2:** Reports and SF2 > section and month > Download SF2. Advisers get only their advisory
  sections. Set each learner's sex and mark dropouts and transfers (Edit > status) so the form is
  complete.
- **Learner left the school:** Students > Edit > status **Dropped out** or **Transferred out**. Use
  **Delete** only for a learner added by mistake; a backup is saved first.
- **Holidays and suspensions:** Sections and schedules > Holidays. They are not school days.
- **Message parents:** teachers text their section's parents (meetings, reminders); the admin can
  reach the whole school from Messages.
- **Library and canteen:** open `http://<server PC address>:8765/station` on that computer or
  tablet and sign in with a library or canteen staff account. At the canteen, type the amount
  (optional) and scan; a second purchase by the same learner is recorded as its own line.
- **Backups:** made every day, and before a year-end move or a learner is deleted. Copy the
  `backups` folder to another drive each week.

## Optional features

Pickup cards, staff attendance, the library station and the canteen station are **off** when
a school first installs Bantay Tap. The admin turns on the ones the school uses in
**Settings > Features**. A turned-off feature disappears from the menus, and its cards or IDs
are refused at the scanner. Turning a feature off deletes nothing.

## Online copy: view anywhere, even when the server PC is off

Bantay Tap Online is a free, read-only copy in the school's Google account: today's attendance,
each student's recent days, early warning and SF2 downloads, for each teacher's own sections.
Teachers sign in with their usual Bantay Tap username and password. The server PC sends
changes every 5 minutes when it has internet; the page shows "Last updated" so everyone knows
how fresh it is. Changes are still made on the school's Bantay Tap.

Set it up once in **Dashboard > Accounts > Online copy on Google**; the steps are on that card
and in `cloud/google/SETUP.md`.

## Remote access (optional, most schools do not need this)

The school WiFi address and the online copy cover most schools. The steps below give teachers
the full, live Bantay Tap from anywhere through Cloudflare Tunnel, but it works only while the
server PC is on and online.

You need: a domain on Cloudflare (for example bought at Hostinger, with its nameservers changed
to Cloudflare's) and the server PC on and connected to the internet. Cloudflare's menus
change from time to time, so names may differ slightly.

1. **In Bantay Tap first:** Dashboard > Accounts > add an **admin** account for yourself and an
   account for each adviser.
2. **Create the tunnel:** in Cloudflare, open **Zero Trust** > **Networks** > **Tunnels** >
   **Create a tunnel** > **Cloudflared**. Name it after the school, for example `sinhs-bantaytap`.
3. **Install it on the server PC:** choose **Windows**, copy the command Cloudflare shows,
   open **Command Prompt as administrator** on the server PC, paste it and press Enter. It
   installs `cloudflared` as a Windows service that starts with Windows.
4. **Point it at Bantay Tap:** in the tunnel's **Public hostname** step, set subdomain
   `sinhs` (any short school name), your domain, type **HTTP**, URL **localhost:8765**. Save.
5. **Recommended extra lock:** Zero Trust > **Access** > **Applications** > add a **Self-hosted**
   application for that address, with a policy that allows the teachers' email addresses and
   the **One-time PIN** login method. Teachers then confirm their email once before the Bantay
   Tap sign-in. Cloudflare's free plan covers up to 50 people per Cloudflare account.
6. **In Bantay Tap:** Dashboard > Accounts > **Web address teachers use**: enter
   `https://sinhs.yourdomain.com` and Save. Copy the link and send it to the teachers.
7. **Test from a phone on mobile data** (WiFi off): open the link, sign in with a teacher
   account, and download an SF2.
8. **Keep the server PC awake:** Windows Settings > System > Power > set sleep to **Never**.

Each school uses its own tunnel and its own subdomain under your domain.

## Make the installer (for Kleis Technology)

The installer is a single file, `BantayTap-Setup-<version>.exe` (now `BantayTap-Setup-0.9.1.exe`). Schools need nothing else: no Python.
It appears in Windows Settings > Apps > Installed apps, where it can be uninstalled.

**On your Windows PC:** double-click **Build-Installer.bat** with internet on. It installs
Python and Inno Setup by itself if they are missing (if it installs Python, run it once more),
builds everything, and opens the `dist` folder with the installer in it.

**Or at GitHub, without your own build PC:** upload this folder to a GitHub repository, open
**Actions > Build Windows installer > Run workflow**, and download the installer from
**Artifacts** when it finishes.

## Use it from the folder, like an app (no installer needed)

1. Install Python from python.org and tick **Add python.exe to PATH**.
2. Double-click **Install-BantayTap.bat** once. It adds a Bantay Tap icon to the desktop and the
   Start menu, and can start Bantay Tap with Windows. There is no black window.
3. Open Bantay Tap from its icon. To stop it: Start menu > Bantay Tap > Stop Bantay Tap.

Messages that used to appear in the black window go to `data\bantaytap.log`.
`Uninstall-BantayTap.bat` removes the icons and keeps the data. Run Install-BantayTap.bat again
if you move the folder. `Start-BantayTap.bat` still runs it with the black window, for testing.

## For whoever maintains the code

- `bantaytap/rules.py` scan rules (two taps a day, afternoon only, early exit, lunch, pickup, staff, library and canteen)
- `bantaytap/app.py` web server and every API route
- `bantaytap/reports.py` daily lists, early warning, CSV exports
- `bantaytap/sf2.py` fills `templates/sf2.xlsx` (the official form) cell by cell
- `bantaytap/sms.py` outbox, Semaphore, custom web API, modem
- `bantaytap/phones.py` the paired Android tablets and phones: pairing, handing out texts, SIM pacing
- `bantaytap/notify.py` teacher notifications (portal, Telegram, adviser texts) and the dismissal check
- `bantaytap/telegram.py` the school's Telegram bot
- `bantaytap/codes.py` barcode and QR pictures for school-made IDs
- `bantaytap/cloud.py` the Google online copy
- `android/` the Bantay Tap SMS app for the gate tablet (gate screen and texts)
- `bantaytap/scanner.py` COM-port scanner reader
- `bantaytap/jobs.py` absent alerts, early warning texts, sending, backups (every 10 seconds)
- `bantaytap/web/` the screens (plain HTML, CSS and JavaScript, no build step)
- `installer/` Inno Setup script and icons
- Run the tests with `python -m unittest discover tests` before and after any change.
  The database upgrades itself in place from 0.1.0.

# Version history

Newest first. Notes describe each version as it was released; the sections above describe how
Bantay Tap works now.

## Tablet app 1.0.3 (with 0.9.1)

- **Scanner test** on the app's main screen: scan a card there and it shows the code and the
  scanner's name, so you know the scanner works in keyboard mode.
- If a scan reaches the app but the gate screen does not take it, a message says why (a window is
  open on the gate screen, or the school computer needs updating) instead of nothing happening.
- Scanners that send the whole code at once, and scanners that show up as a game controller, are
  read too.

## New in 0.9.1: the tablet app reads the scanners itself (app 1.0.2)

- **Keyboard (HID) scanners:** the Bantay Tap tablet app catches the scanner's keys and hands the
  whole code to the gate screen, so a scan works even if the page has lost the focus or the
  on-screen keyboard is in the way. The on-screen keyboard still types into Manual entry and
  Early exit.
- **Serial (SPP) scanners:** for a Bluetooth scanner that pairs but does not type. Choose it once
  on the app's main screen (**Bluetooth scanner in serial mode**); the gate screen connects to it,
  says "Scanner connected", and reconnects by itself if the scanner was off.
- Install **BantayTapSMS 1.0.2** on the tablet (it installs over 1.0.1 and stays paired), and
  0.9.1 on the server PC. The new app needs the 0.9.1 gate page; with an older server it leaves
  keyboard scanners to the page, as before.

## New in 0.9.0: a no tap-out check time per schedule, and lunch for teachers only

- **No tap-out check, per schedule.** Sections and schedules > Edit schedule has a new time,
  **No tap-out check**. At that time, a learner who tapped in but has not tapped out is marked
  absent in the afternoon (lower half on the SF2), their parent gets the no tap-out text and the
  teachers are told. Set it later (for example 5:30 PM) where learners often stay for school
  activities. A later tap-out still counts and removes the mark. On a "Change today only" day the
  check moves with the new dismissal. Schedules without their own time use the old setting
  (Settings > Telegram, minutes after dismissal).
- **Lunch break: teachers only.** Lunch taps are no longer texted to parents (the "Lunch out and
  back" text switch and its wording are gone). After the back-by time, the section's teachers get a
  **lunch check** on Telegram and in the portal: who went out and has not come back, and who came
  back late. It is on by default (Settings > Telegram). A learner who does not come back is still
  absent in the afternoon on the SF2.
- **Library and canteen screen.** No errors when both stations are turned off: the screen's clock
  and refresh stop cleanly (from the 0.8.9 station fix).

## New in 0.8.8: the same number for each parent (sticky sender)

- **Settings > Text messages > Same number for each parent.** Each parent number is given one SIM
  the first time it is texted, the SIM with the fewest parents, and always gets texts from it.
  Parents can save the school's number as a contact, and replies go to one number.
- **Even split, whatever the networks.** With network matching off (for SIMs with unli to all
  networks), 1,000 parents on two dual-SIM tablets are split 250 / 250 / 250 / 250, even when 800
  of them are on Smart. Tested: 1,000 texts went out in about 34 minutes, each parent from the same
  SIM on the next day too.
- **Nothing waits for a broken SIM.** A SIM that is off, paused or at its daily limit hands its
  parents' texts to another SIM until it is back.
- **Messages** shows how many parents each SIM has, and **Split parents again** after adding a
  tablet. Removing a phone gives its parents to the other SIMs.

## New in 0.8.7: canteen fixes and an up-to-date README

**Canteen.** A learner who buys twice within a few seconds now gets both purchases recorded (before, the second showed "Already recorded" and was lost). The same card read twice with the same amount still counts once. Amounts typed with a comma, like 25,50 or 1,000, are accepted, and so is a peso sign.

**README.** Rewritten for how Bantay Tap works now: the server PC in the admin office, the gate tablet with its SIM, setup order, texts, scanners and daily use. Version notes are below, newest first.

## New in 0.8.6: barcodes and QR codes for your own ID design, and safer Delete

**Barcodes and QR codes.** Students, Staff and Pickup cards have a new button, **Barcodes and QR codes**. It downloads a picture of each person's ID code, for schools that print IDs in their own layout:

- **Download barcodes** and **Download QR codes** are separate, each a ZIP with one picture per person, in a folder per section, and `list.csv` saying who is who.
- Each picture is only the code: no name, LRN or school details.
- Sizes fit a CR80 card (85.6 x 54 mm): Small (barcode 45 x 12 mm, QR 20 mm), Medium (55 x 14 mm, 25 mm), Large (65 x 16 mm, 30 mm). PNG pictures carry their print size, so Word, Canva and Photoshop place them at the right size. SVG is for Illustrator, CorelDRAW and Inkscape.
- Tick people first, or leave all unticked for everyone shown.
- The code inside is the same ID code the gate reads. QR codes need a 2D scanner.
- Admin only. Each download is in the Activity log.

**Delete student (from 0.8.5 with Delete).** Students has a Delete button for learners added by mistake. A copy of the database is now saved first as `before-delete-<date-time>.db` in the backups folder (the newest 20 are kept, apart from the daily backups), so a learner deleted by mistake can be brought back.

**Tablet app (version 1.0.1).** A small fix so the app cannot stop on very old Android 6 tablets (Android 7 and newer were never affected). There is no need to reinstall the app on a newer tablet.

## New in 0.8.5: readable names in the gate's Manual entry and Early exit

The list of learners in the gate's Manual entry and Early exit windows was light grey on white and hard to read. The names are now dark, larger, and the chosen learner is shown in bold with a blue border. Nothing else on the gate screen changed.

## New in 0.8.4: SF2 for advisers only, DepEd remarks only

- Teachers can download the SF2 only for their **advisory** sections (the SF2 is the adviser's
  form). Subject teachers still see their classes in Today and can download the monthly sheet.
  Admins can download any section's SF2.
- The SF2 Remarks column no longer lists "late and no tap-out" days; it keeps only what the form
  asks for (dropped out, transferred). The monthly sheet's Remarks lists the days with no tap-out
  or an unapproved early exit instead.

## New in 0.8.3: absent this morning vs absent the whole day

- At the absent cutoff, parents of learners who have not tapped in get "...is marked absent this
  morning". A learner who comes in the afternoon is still recorded (upper half in SF2).
- After the dismissal check, parents of learners with no tap-in and no tap-out all day get
  "...is marked absent the whole day" (Settings → Text messages: "Absent the whole day").
- SF2 marks today's absences (x) only after the dismissal check, so a learner who may still come
  in the afternoon is not marked absent too early.

## New in 0.8.2: "every tap" or "exceptions only" texts to parents

"Arrival on time" and "Late arrival" are now separate switches in Settings → Text messages, so a
school can choose:

- **Every tap:** all switches on. Parents get a text for every arrival and departure. For about
  1,000 learners, plan for more SIMs (for example a second gate tablet) or a paid SMS backup.
- **Exceptions only:** untick *Arrival on time* and *Departure*. Parents still get a text when their
  child is late, absent, leaves early or does not tap out. Far fewer texts.

Schools that had arrival texts turned off keep late texts off too after updating. The
"Afternoon only" message wording can now be saved in Settings.

## New in 0.8.1: delete an account

In Accounts, a turned-off account (Edit, untick "Account is active") now has a **Delete** button.
It asks first, then removes the account and its notifications for good. You cannot delete your own
account. The Activity log keeps the person's name on what they did.

## New in 0.8.0: two taps a day, half days in SF2, advisers and subject teachers

**Two taps a day.** Learners tap in the morning and out at dismissal (lunch taps can still be
turned on per schedule). SF2 is filled in from these two taps, after each day's dismissal check:

| Morning tap-in | Dismissal tap-out | SF2 |
|---|---|---|
| on time | yes | blank (present) |
| after the late time | yes | upper half (late comer) |
| none | yes | upper half: the gate now accepts this tap and records "afternoon only" |
| yes | none | lower half (missed the afternoon) |
| yes | early exit through the guard | lower half, until the adviser approves it |
| none | none | x (absent) |

Nothing is cleared by itself. In Today, the **adviser** (or the admin) presses **Forgot to tap
out** for a learner who was in class all afternoon, or **Approve early exit** for an allowed early
exit; the lower half then goes away (Undo is there too). No text is sent for these. A day that is
both late and without a tap-out shows the upper half, and Remarks lists those days.

**Advisers and subject teachers.** In Accounts, each of a teacher's sections is set to *Adviser*
or *Subject teacher*, with the subject they teach (for example English). Both see the same
attendance. Advisory sections come one message each, marked "ADVISORY"; subject classes come
together in one message marked with the subject ("ENGLISH · Your subject classes"). Texts to
teachers (if turned on) go to advisers only. Today shows "Your advisory" or "Your subject class".
Accounts from before 0.8.0 count all their sections as advisory until you set them.

**Wording.** Messages now say "tap in" and "tap out". The default no tap-out text to parents asks
them to contact the adviser, and the adviser's message asks them to contact the parents. Texts you
already changed in Settings stay as they are.

## New in 0.7.0: section history (SF2 stays right after transfers and year-end moves)

Bantay Tap now remembers which section each learner was in on each date. Whenever a learner's
section changes (Students, Excel import, or the Year-end move), the old section keeps their past
days and the new section starts from that day.

- SF2 and the monthly sheet for any past month list the learners who were in that section then,
  even after the year-end move. You can make last year's SF2 at any time.
- A transfer during the year shows in SF2 as "T/O <date> to <section> (same school)" in the old
  section and "T/I <date> from <section> (same school)" in the new one. Days before the learner
  joined (or after they left) are blank, not absent.
- A year-end move is not a transfer (no T/O or T/I). The new sections start the day after the move,
  so the last day of classes stays with the old section.
- Existing learners start with their current section when you update. Moves made before 0.7.0
  were not recorded.

## New in 0.6.3: year-end move, one learner at a time

Step 2 of the Year-end move is now "Learners who don't follow their section". Add a learner and
choose: stay in their current section (repeat), or go to any other section, for example a repeater
placed in a different Grade 7 section, or one learner going to Grade 8 Mabini while the rest of the
class goes to Grade 8 Rizal. Export the year's SF2 forms before the move: SF2 lists a section's
current learners.

## New in 0.6.2: gate scans saved while the PC was off for days

A gate tablet keeps scanning when the PC is off or the network is down, and sends the saved scans
when the PC is back. Scans from an earlier day (up to 7 days) are now recorded on the day they
happened, with their real time, instead of as today's. Parents are not texted about them a day late.

## New in 0.6.1: absent learners' names for teachers

The daily attendance count each teacher gets (Telegram and portal, after the absent cutoff) now lists
the absent learners by name: up to 15, then "+N more (see the portal)". Admins still get counts only.
Turn the names off in Settings → Telegram: "Include the names of the absent learners in that message".

## New in 0.6.0: notifications for teachers, Telegram, and the time-out check

- **Notifications in the teacher portal**: a bell at the top shows new notifications, with a
  pop-up when a teacher signs in. Teachers see their own sections; the admin sees the whole school.
- **The count after the absent cutoff**: each section's teachers get present (with late),
  absent and excused, once a day.
- **The dismissal check**: some minutes after dismissal (30 by default), teachers get who timed in
  but did not time out, and whether they went out for lunch and did not come back.
- **Parents are texted when their child did not time out** ("No time-out" under Text messages,
  with its own message template), so a learner who left at lunch is noticed the same day.
- **Telegram for teachers (free)**: the admin creates the school's bot with @BotFather and pastes
  its token in Settings > Telegram for teachers. Each teacher selects Connect Telegram in
  Notifications (a QR code on a computer) and taps Start. They get the same notifications on their
  phone, and can send /today to the bot for the numbers right now. Teachers can pause or disconnect
  it themselves. The early warning (learners at high risk of dropping out) also goes to teachers
  this way.
- **Texts to teachers are chosen per teacher**: in Accounts > Edit, add the teacher's mobile number
  and tick "Also send this account's notifications by text". Only those teachers get texts (the
  daily count, the no time-out list and the early warning, as turned on under Text messages).
  Everyone always gets the portal and Telegram. A section with no teacher account yet still uses
  the adviser's number from Sections.

## New in 0.5.0: free texts from your own SIMs, and tablets at the gate

- **Import lists straight from Excel**: Students > Import list accepts the .xlsx file as it is (or
  CSV). Bantay Tap finds the header row and the columns by name, so DepEd enrollment lists with
  title rows and headers like "LRN", "Learner's Name (Last Name, First Name...)", "Grade Level" or
  "Contact Number of Parent" work without changes. A single Name column like DELA CRUZ, JUAN is
  split, Lalaki/Babae is read as M/F, Excel dates and numbers are read correctly, and a list
  without Grade and Section columns can be put into a chosen section. A ready Excel template can
  be downloaded from the same window. Staff lists work the same way.

- **Android phones (free)**: a new way to send texts in Settings > Text messages. The
  **Bantay Tap SMS** app (folder `android/`) runs on an Android phone or tablet with a SIM and sends
  the texts through it, over the school WiFi, even when the internet is down. Pair as many phones as
  you like with a QR code. Setup guide: `android/SETUP.md`.
- **Pacing that protects the SIMs**: a random gap per SIM that shortens when many texts are waiting,
  a daily limit per SIM, automatic slow-down and pause when a SIM keeps failing (with the reason
  shown to the admin), network matching (Globe to Globe, Smart to Smart), emergency texts first,
  and an optional backup service when the phones cannot keep up.
- **Quiet hours** for every sending mode: only emergency texts at night, and texts not sent on their
  day are dropped.
- **The Android app is also the gate**: on a tablet, the same app opens the gate screen full screen,
  signed in through its pairing, connected to the school computer by its WiFi address. It can open
  by itself after a restart.
- **Gate tablets in the browser**: a tablet (or second computer) on the school WiFi can also be the gate screen. Open
  `http://(Bantay Tap computer):8765/gate` on it and sign in once with an admin or guard account.
  USB (OTG) and Bluetooth scanners on the tablet work at the same time. **Full screen** keeps the
  screen on, the result shows a big tick or cross, and scans are **saved on the tablet with their
  time when the WiFi drops** and sent automatically when it is back. The admin sees and removes
  gate tablets in Settings > Scanners.

## New in 0.4.0: school WiFi first, Google online copy

- **Inside the school, no internet needed.** Accounts shows this computer's school WiFi address
  (for example `http://192.168.1.20:8765/app`). The principal and teachers on the school WiFi
  use it: instant, every feature, and it keeps working when the internet is down.
- **Outside the school, on Google.** The online copy now runs as a free Google Apps Script in the
  school's own Google account, with the data in the school's Google Drive. No Cloudflare, no
  domain, no tunnel. It opens even when the gate computer is off.
- **Nothing is lost offline.** Changes wait on the gate computer and are sent to Google within
  5 minutes of the internet coming back.

## New in 0.3.0: accounts for everyone and access from anywhere

- **No shared PINs.** Setup creates one admin account. The admin then creates accounts under
  Dashboard > Accounts, each with a role:
  - **Teacher:** dashboard for the sections ticked, from school or anywhere
  - **Guard:** a personal **gate PIN** for early exit, manual entry and the emergency alert
  - **Library or canteen staff:** signs in on the station screen
  - **Admin:** everything; can also have a gate PIN
  The Activity log shows the person's name for every action.
- **Message parents:** teachers text the parents of their own sections from the dashboard, for
  example a class meeting (fill in date, time and place) or a reminder. They see exactly what
  parents will receive and how many texts it costs before sending. The message is signed with
  the teacher's name. The admin can turn this off or set a daily limit per teacher (Settings).

- **Accounts:** each teacher has their own username and password and sees only the sections the
  admin gives them. Admins can have accounts too. Temporary passwords are shown once; the
  teacher chooses their own at the first sign-in. Dashboard > Accounts.
- **Teacher dashboard on the phone:** today's class, each student's history (tap the name),
  early warning, SF2 download and excusing absences, limited to their own sections.
- **Installable:** on HTTPS (remote access), teachers use "Add to Home screen" / "Install app"
  and get the Bantay Tap icon.
- **Safe from the internet:** the gate screen, the setup page and the station
  screen work only on the school network. Only accounts can sign in from outside. Sign-ins and
  SF2 downloads are written to the Activity log. Sessions survive a restart.

## New in 0.2.0

- **Any scanner.** USB and Bluetooth scanners in keyboard mode work with no setup, with or
  without an Enter key at the end. Scanners that show up as a COM port (USB virtual COM,
  Bluetooth SPP) are read too. Codes match even when a reader adds or drops leading zeros.
- **Kleis Technology branding**, a new gate screen, dashboard, setup and login.
- **Lunch break** per schedule, set by the admin: scan out and back in, late return marked.
- **Authorized pickup cards** for guardians, printable with a barcode. Optional "must be picked
  up" per student.
- **Dropout early warning**: absences in a row, absence rate and late arrivals over the last 20
  school days, with a text to the adviser.
- **Online SMS with the school as sender**: Semaphore, or any other SMS web API, with the
  sender name set in Settings. Texts wait and retry when the internet is down, and can fall
  back to a USB modem.
- **Year-end move**: move every section to its next section, graduate the top grade and keep
  retained learners, in one step, with a backup first.
- **Staff attendance** at the same gate scanner, plus **library and canteen** stations.
- **DepEd SF2** exported into the official School Form 2 Excel layout.
- **Installer and app icon**, no black window, Start-menu "Stop Bantay Tap".
