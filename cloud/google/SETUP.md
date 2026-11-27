# Bantay Tap Online on Google: set up once per school

Bantay Tap Online is a read-only copy of the school's attendance, early warning and SF2 that
teachers and the principal can open from anywhere, even when the gate computer is off. It is a
small Google Apps Script in the school's Google account. It is free and needs no domain.

Do this on the gate computer (the one with Bantay Tap installed), signed in as admin.

1. **Copy the script.** In Bantay Tap, open **Accounts**, scroll to **Online copy on Google**
   and select **Copy the Google script**. The script contains the school's own upload key:
   do not share it.
2. **Make the project.** Open https://script.google.com and sign in with the Google account
   the school will keep (for example the school's or principal's account). Select
   **New project**. Delete the few lines in the editor, paste (Ctrl+V), and select the
   **Save** icon. Name the project "Bantay Tap Online".
3. **Deploy it.** Select **Deploy > New deployment**. Select the gear icon next to "Select
   type" and choose **Web app**. Set:
   - Execute as: **Me**
   - Who has access: **Anyone**
   Select **Deploy**, then **Authorize access**. Choose the account. If Google says "Google
   hasn't verified this app", select **Advanced > Go to Bantay Tap Online (unsafe)**: it is
   your own script. Select **Allow**.
4. **Connect Bantay Tap.** Copy the **Web app URL** (it ends with `/exec`). Paste it in
   **Google web app link** in Bantay Tap, select **Save**, then **Send now**. The first send
   can take a minute.
5. **Give teachers the link.** Select **Copy link** and send it to teachers. They open it on
   their phone, sign in with their usual Bantay Tap username and password, and bookmark it.

## Good to know

- **"Who has access: Anyone" is not offered?** Some DepEd or school Google Workspace accounts
  block it. Use a personal Gmail account owned by the school or principal instead.
- **The data** is in that account's Google Drive, in the folder "Bantay Tap online copy (do not
  edit)". Do not move or edit the files there.
- **After a Bantay Tap update:** copy the script again, paste it over the old one, save, then
  **Deploy > Manage deployments > edit (pencil) > Version: New version > Deploy**. The link
  stays the same.
- **Teachers must sign in once on the school's Bantay Tap** (and choose their own password)
  before the online copy accepts their password.
- **If "Last problem" shows on the card**, it says what to fix. Without internet the message
  is "No internet"; nothing is lost and it sends again by itself.
