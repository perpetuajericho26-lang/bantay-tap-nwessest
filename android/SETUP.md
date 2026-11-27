# Bantay Tap app for Android: gate screen and free texts

The **Bantay Tap** app for Android (APK name `BantayTapSMS.apk`) does two jobs, on a phone or tablet
connected to the school WiFi:

- **Gate screen**: the full-screen scanning screen of the school's Bantay Tap. Scanners plugged into
  the tablet (USB through OTG) or paired by Bluetooth in keyboard (HID) mode work, both at once.
- **Free texts**: it sends Bantay Tap's texts through its own SIM cards.

Use one or both. Pairing once with the school computer sets up both.

For texts: it turns an Android phone or tablet with a SIM into a free text sender for
Bantay Tap. It works over the school WiFi, so texts keep going out when the internet is down. Every
text is a normal text from the SIM: it uses the SIM's load or unlimited-text promo.

## What you need

- An **Android** phone or tablet (Android 6 or newer) with a SIM slot. iPhones cannot send texts
  automatically, so they cannot be used.
- A **registered** prepaid SIM with an **unlimited-text promo to all networks** (for example Globe
  GoUNLI or Smart UCT). Dual-SIM phones can use one Globe and one Smart SIM.
- The phone on the **same school WiFi** as the Bantay Tap computer, and on its **charger**.

## 1. Get the APK

The app is built for free on GitHub:

1. In the Bantay Tap repository on GitHub, open **Actions > Build Android SMS app > Run workflow**.
2. When the run finishes (about 5 minutes), download **BantayTapSMS-apk** under **Artifacts** and
   unzip it. You get `BantayTapSMS.apk`.
3. Optional: copy `BantayTapSMS.apk` into `bantaytap\web\media\` before building the Windows
   installer. The pairing window in Bantay Tap then shows a link the phone can download it from.

## 2. Install it on the phone

1. Copy the APK to the phone (USB cable, Messenger, Google Drive, or the link from step 1.3).
2. Open it. Android asks to allow installing from this source: allow it, then **Install**.
   (Google Play Protect may warn about an unknown app: choose **Install anyway**. It is your own app.)

## 3. Set up the app

Open **Bantay Tap** and:

1. Tap **Allow SMS, phone and notifications** and allow everything.
2. Tap **Allow running without battery limits** and allow it.
   On Samsung also go to Settings > Apps > Bantay Tap > Battery and choose **Unrestricted**.
3. On the Bantay Tap computer: **Settings > Text messages**, choose **Android phones (free)**, select
   **Save**, then **Pair a phone**. A QR code and a 6-digit code appear.
4. On the phone: point the **Camera** at the QR code and tap the link that appears. Or type the
   address and code in the app and tap **Pair**.
5. The app shows **Sending for (your school)**. In Bantay Tap the phone appears as **Online**, with
   its SIM cards.
6. In Bantay Tap select **Send test** with your own number.

The app starts by itself after the phone restarts.

## 4. The gate screen on a tablet

1. Pair the tablet (step 3). It is then signed in as a gate by itself: no password is typed.
2. Tap **Open the gate screen**. It fills the screen and keeps it on. Students scan; the result shows
   a big tick or cross with the name.
3. To have it open by itself after a restart or power cut: turn on **Opens by itself when the tablet
   starts**, then tap **Allow opening the gate after a restart** and allow "display over other apps".
4. Recommended: turn on Android's **App pinning** (Settings > Security > Pin app / Screen pinning),
   then pin the gate screen, so students cannot leave it.
5. If the WiFi or the school computer goes down, the tablet keeps accepting scans, saves them with
   their time, and sends them when the connection is back. The admin sees the tablet in
   Settings > Scanners > Gate tablets, and can remove it there.

The **Back** button asks before leaving the gate screen.

## 5. Android's limit on texts (one time per phone)

Android limits how many texts one app may send: about 30 in 30 minutes. Above that it shows
"Allow Bantay Tap to send a large number of messages?". If that box has **Always allow**, tick
it and allow. If texts still fail with "Android's limit on texts per app", raise the limit once from
a computer:

1. On the phone: Settings > About phone > Software information > tap **Build number** 7 times.
   Then Settings > Developer options > turn on **USB debugging**.
2. On a computer, download **Android SDK Platform-Tools** from developer.android.com and unzip it.
3. Connect the phone by USB, allow the computer on the phone, then in the platform-tools folder run:

   ```
   adb shell settings put global sms_outgoing_check_max_count 10000
   adb shell settings put global sms_outgoing_check_interval_ms 60000
   ```

4. Turn USB debugging off again. The setting stays after restarts.

## How Bantay Tap paces the texts

Set these in **Settings > Text messages** (Android phones):

| Setting | Default | What it does |
|---|---|---|
| Shortest / longest gap | 7 / 12 seconds | Each SIM waits a random time in this range between texts: shorter when many are waiting (dismissal), longer when few are. |
| Daily limit per SIM | 600 | When a SIM reaches it, the other SIMs (or the backup) take over. Emergencies can go over it. |
| Pause a SIM after | 5 failed texts | The SIM is slowed down after 2 failures and paused for 30 minutes after this many. The admin sees why, and can select **Resume**. |
| Network matching | on | Globe parents get texts from a Globe SIM, Smart parents from a Smart SIM, when one is free. |
| Quiet hours | 7:00 PM to 5:30 AM | Only emergency texts are sent. Texts not sent on their day are dropped, so parents never get yesterday's texts. |
| Backup | none | Optional: Semaphore, another online service or a USB modem sends texts that waited too long, or all texts when no phone is online. |

Emergency texts always go first and skip the gap and the daily limit.

## Good to know

- **Telcos can still limit a SIM** that sends a lot. Spreading texts over several SIMs and the
  pacing above lower the risk, but no app can remove it. For large schools, talk to Globe or Smart
  business about a school SMS plan.
- **Keep the phone plugged in** with battery protection on (Samsung: Battery > Protect battery).
- **Mobile data can stay off.** Texts use the SIM's signal; the app talks to Bantay Tap over WiFi.
- **Updates:** a newer APK installs over the old one. The app keeps its pairing.
- **Keep the GitHub repository private.** The signing key for the app is in `android/keystore`.
