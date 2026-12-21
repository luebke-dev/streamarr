---
description: Add a notice to the Streamarr library and administration pages, schedule a maintenance message and understand dismissal.
---

# Banners

Use a banner for a notice that signed-in users should see in Streamarr, such as a maintenance window. To feature a film, album or game, use a hero section in [Page Layouts](page-layouts.md).

## Schedule a notice

1. Open **Administration → Banners → Create Banner**.
2. Enter a **Title** of up to 200 characters and a **Message** of up to 2,000 characters. URLs in the message can become clickable links. Avoid personal details, private addresses and tokens.
3. Choose **Information**, **Warning**, **Error** or **Success**. Include the action users should take in the text, so the message makes sense without its color.
4. Set **Start Date** and **End Date** if needed. Leave the start empty to show an active banner immediately. An empty end keeps it active until you turn it off.
5. Check **Preview**, set **Active** and choose **Save**.

For example, give the time zone, expected interruption and a reminder to save a running game before a restart.

## Check visibility

The library and administration layouts share the banner area. The editor has no audience or placement selector. To hide a notice for everyone, turn it off in **Banners**.

When the close action is available, dismissal is stored per user. Editing the existing notice can leave it hidden for people who dismissed it. Use a new banner for a separate maintenance window.
