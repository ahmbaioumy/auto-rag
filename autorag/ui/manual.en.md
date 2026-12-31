# Help

This page tells you what to do, step by step. Names in quotation marks are the names you see in the app.

[Administration](#administration) · [Asking](#asking) · [Glossary](#glossary) · [When something does not work](#when-something-does-not-work)

## Administration

Only an administrator can do these steps.

The very first time, the app shows “Create the first administrator”. The page names a file on this computer. Open it, copy the code into “Setup code”, choose a user name and a password, and select “Create administrator”. Then select “Sign in”.

Open “Administration” from the “Chat” page. Then work in this order:

- Step 1: [choose and test the AI model](#choose-the-ai-model). The AI leads the conversation when ready; answers with numbers stay tied to the connected data.
- Step 2: [connect your data](#connect-data), choose tables and build.
- Step 3: [confirm the data](#confirm-data).
- Step 4: [add users and rights](#users-and-rights).
- Step 5: [ask a question](#asking).
- Step 6: [keep the data up to date](#daily-update).

## Choose the AI model

Open “AI model”.

- Ask your IT person to put a model file into the folder the page names.
- Under “Local model file”, pick the file.
- Select “Test and use this AI”. Wait until the page says “Status: Ready”. The page shows how long the test took and how many words a second the model wrote. If this PC is slow, the page suggests choosing a smaller model.

AI answering is recommended On. A successful “Test and use this AI” turns it on. A company AI server is available only when the owner enables its approved route.

### AI profile

On the same page, “AI profile” says how much the app asks of the AI model: Weak, Middle or Strong. The page recommends one and says why. “Show details” lists every value, what it means and who uses it. “Back to recommended” fills in the recommended values; press “Save” to keep them.

## Connect data

Open “Data sources”. Follow the steps on the page.

### Connect your database

- Under “Database type”, select “Database file”.
- Enter a “Connection name” and the “Database file path”.
- Select “Test and save”. Wait for “Connection works and the account cannot write.”

To check it again later, select “Test again”.

### Connect a SQL Server on this computer

- Under “Database type”, select “SQL Server”.
- The first time, select “Allow SQL Server on this PC”, then “Yes, allow it”. Only the administrator can do this. The same switch is on the “Settings” page, where it can be switched off again.
- Enter the connection details and the password of an account that can only read, then select “Test and save”.

Only a SQL Server on this computer can be connected. A SQL Server elsewhere in the company network is refused. While the switch is off, the app does not connect, build, update or answer from a SQL Server.

### Choose tables

- Pick the “Connection to use”.
- Tick the tables the app may read. To find a table, type in “Search table names” and select “Search”. You can also use “Select all shown” or “Select none”.
- Select “Save and go on to step 3”.

### Build

- Select “Build the knowledge layer”. The app reads the chosen tables.
- Wait for “The knowledge layer is ready.”
- To stop early, select “Stop after the current step”.

## Confirm data

Open “Confirm data”. The app shows what it understood. Check it before anyone relies on a number.

- If you see “Confirm this proposal”, read the list and select it when it is right.
- Under “How your tables belong together”, select “Yes” only when the link is true. Otherwise select “No”.
- Under “Columns: use or keep hidden”, select “Accept all recommended” for the clear ones.
- Decide the other columns one by one, then select “Save”. “Keep hidden” means nobody can ask about that column.
- Under “Suggested questions (optional)” you may publish a question the app wrote, with the answer it gives you. “Yes, publish” lets everyone with the right to that data get the answer to exactly this question. “No” removes the suggestion. This is optional. “Remove” takes a published question back.

## Users and rights

Open “Users and rights”.

- To add a role, fill in the name and select “Create a role”.
- To add a person, select “Create a user”. Give a role and a temporary password. The person changes it at the first sign-in.
- To add many people, use “Add users from a CSV list”.
- Under “What each role may see (open a role and tick its tables)”, tick what each role may see. Then select “Save”.

Do this for your own role too. Nobody sees a table without a tick.

If someone forgets a password, select “Give a new temporary password”. To stop someone, select “Block a user”.

## Daily update

Open “Daily update”.

- Under “Update schedule”, pick “Once a day, at a set time” or “Every few hours, between two times”.
- For once a day, set the “Daily update time”.
- For every few hours, set “Hours between updates”, “First update of the day” and “No update starts after”.
- Tick the “Days with updates”. Then select “Save”. “Reset to default” brings the first settings back.
- To update at once, select “Update now”.

If the computer is off or asleep at a planned time, one update runs afterwards. If an update fails, the last good data stays in use.

If the data changed, the page tells you what to do:

- “Choose the tables again”: a chosen table is gone. Select it, choose the tables and build.
- “Check and confirm the data”: some of your choices no longer fit. Select it and confirm again.

## Asking

Open “Chat”. Type one clear question in English. Select “Ask”, or press Enter.

Name the figure and the period. Example: the total sales in March 2026. Use the names your team uses.

- If the app is not sure, it shows “I need one more detail”. It may ask “Do you mean” with your question in clear words and, below, what it counts (period, filters, how it is calculated). Press that button only if it is right. Otherwise select “None of these”. No number is shown before you press.
- It may ask “Do you mean” and show your question in its words. Select “Yes”, “No, something else” or “None of these”.
- If the app corrected a typing mistake, it says so. Select “Change” if it read you wrongly.
- “I did not answer” means the app could not safely give a number. It is not a zero. Read the reason below it.
- Under an answer, open “Sources” and “How I got this”. Check the source and the period.

What you say Yes to is saved for you only. The next time you are asked again with a button before a number is shown. Open “Your saved words” to see them, and select “Forget” to remove one. A saved word never gives you a right you do not have. After your rights change, what you saved is not shown and not used until you ask and confirm again. The page then shows only how many entries you can no longer see, and lets you forget them.

### Read live or from the knowledge layer

Under each figure the app says where it comes from: read live from the source, with the time of reading (for example 14:32), or from the knowledge layer, with the day and time of that copy (for example 30 Dec 07:00).

An administrator decides this with one switch: Settings, chat, then the switch Read every figure live from the source. It asks for a second yes, and the page shows who changed it last. It works from the next question; no restart and no new Build.

- Only an SQL Server database can be read live. For files and documents the knowledge layer is used, and the answer says so.
- If the source cannot be reached or is too slow, you get a message and no number. The app never shows the older copy in its place.
- Some questions cannot be read live yet, for example the latest value or a stock on one date. They give no number while the switch is on.

Select “New conversation” to start again. Select “Sign out” when you finish.

## Glossary

- Description list: a file of item names and descriptions that an administrator reviews before a new Build and Publish uses the confirmed text.
- Unit: seconds, minutes, AED, kg, pieces and the like. A unit you confirmed in the description list stands beside the number after the next Build and Publish; seconds from one minute up also as h:mm:ss. Without a confirmed unit the number stands alone. The app never guesses a unit.
- Tick and cross: where the app proposes something, the tick says it is correct and the cross says it is not. The two signs above the list do the same for all rows you can see; rows that need your own look are left out. A cross opens the other choices. Nothing is kept until you press Save.
- AI model: the part of the app that can help read a question.
- AI profile: how much the app asks of the AI model, chosen to fit this PC.
- Token: a piece of a word; the length of what an AI reads or writes is counted in tokens.
- Build: the app reads the chosen tables and gets ready for questions.
- Column: one kind of information in a table, such as a date or an amount.
- Confirm: you check what the app proposes and agree to it.
- Data source: the database the app reads.
- Figure: a named number you can ask about.
- Knowledge layer: what the app learned from your tables during the Build.
- Read live: a figure calculated in your database at the moment you ask.
- Link: how rows in one table belong to rows in another.
- Period: the dates a number covers.
- Proposal: what the app suggests and you must check.
- Role: a group of people with the same rights.
- Rights: what a person may ask about.
- Saved word: what a phrase means for you, kept after your Yes.
- Table: a list of rows in a database.
- Update: the app reads the data again.

## When something does not work

Find the message. Do what is written after it.

- “No data connected yet.” An administrator connects data and builds. Others ask the administrator.
- “No data source connected.” See [connect your data](#connect-data).
- “The server could not be reached. Check its name, port and network access.” Check that the database file path is right. Then select “Test and save”.
- “This file path is not allowed. Choose a local file outside the app's protected folders.” Move the file to a normal folder on this computer and try again.
- “The table list could not be read. Check the connection and try again.” Open “Data sources” and select “Test again”.
- “The build did not finish.” Check the connection and the tables. Then select “Build the knowledge layer” again.
- “A build is already running.” Wait until it ends.
- “The proposal changed meanwhile, so nothing was confirmed. Open the page again and check the new proposal.” Open “Confirm data” again.
- “The data or the list changed meanwhile. Open the page again and decide on what it shows now.” Do as it says.
- “No data source is connected yet, so there is nothing to give rights to.” Connect and build first.
- “Some details are missing or not allowed. Check the form and try again.” Correct the form and send it again.
- “This change was not made. The user may not exist, the password may be too short, or it would block the last administrator.” Check the name and password. Keep one administrator active.
- “An update is already running. Wait for it to finish.” Wait for it.
- “Check the times (HH:MM), the hours (1 to 24) and choose at least one day, then try again.” Correct the schedule and select “Save”.
- “The model did not pass the connection check.” Pick another model file and test again.
- “This model file is not the one that passed the test: it changed, or it was never tested here. Choose it and press Test and use this AI.” Do as it says.
- “Questions are currently supported in English only. Please rephrase your question in English.” Ask in English.
- “You do not have permission to access the data required for this question.” Ask your administrator for the right.
- “The question could not be sent. Check that the app is still running, then try again.” Start the app again if it was closed.
- “Only an administrator can open this page.” Sign in as an administrator.

If an error box shows “Copy details for IT”, select it and send the text to your IT person.
