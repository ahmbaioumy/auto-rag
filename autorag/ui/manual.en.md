# Help

This page explains the buttons and messages in this version of the app.

[Administration](#administration) · [Asking](#asking) · [Glossary](#glossary) · [When something does not work](#when-something-does-not-work)

## Administration

### First steps for the admin

- Connect data: open Administration, then Data sources. Add a database connection. Enter its details and select “Test and save”. The app checks that the connection works and that its account cannot change data.
- Choose tables: open Choose tables. Select the connection, find the table names, tick the tables the app may read, then select “Save table choice”.
- Build: select “Build the knowledge layer” and wait for the ready message. The app reads the chosen tables and checks how their information fits together. If a build fails, the last complete knowledge layer stays in use when one is available.
- Confirm columns and links: open Confirm data. Review the columns and how tables are linked. A column is one kind of information in a table. A link tells the app how rows in two tables match. Check each proposal and select “Confirm this proposal” only when it is right. Users do not get new number answers from a proposal before you confirm it.
- Add users and rights: open Users and rights. Select “Create a user”, choose a role, and set a temporary password. Give each role access only to the data its users need. The user must change the temporary password at their first sign-in.
- Daily update: open Daily update and set a local time, or select “Update now”. If the computer is off at the chosen time, one update runs when the app starts again. The app cannot update while it is closed.
- AI model: this version has no model picker on an app page. The model is set in the app settings. If answers are unavailable, open Status and check the model connection, or ask the app administrator for help.

### Buttons you may see

Button: “Test and save”

Button: “Test again”

Button: “Save connection”

Button: “Search”

Button: “Select all shown”

Button: “Select none”

Button: “Save table choice”

Button: “Build the knowledge layer”

Button: “Stop after the current step”

Button: “Confirm this proposal”

Button: “Create a user”

Button: “Give a new temporary password”

Button: “Block a user”

Button: “Create a role”

Button: “Save”

Button: “Reset to default”

Button: “Update now”

Button: “Ask”

## Asking

Ask one clear question at a time. Name the figure and the period you mean. For example, if you need monthly sales, say which year you mean. Use the names your team uses for its figures.

The app may ask you to choose a meaning or add a detail before it can answer. Read the choices and select the one that matches your question. If none is right, make the question clearer and ask again.

“I did not answer” means the app could not safely give a number from the data and rights available. Read the message and any source details. Make the question more specific, or ask an administrator to check the data and your rights. A refusal is not a zero figure.

An answer may show Sources and “How I got this”. Open them to check which source and period the app used. If either is wrong, do not use the figure. Ask an administrator to check it.

<!-- JOINER: askplan:start -->
Coming later: before answering, the app will show “I read your question as … Right?” Check its reading and confirm it with a click before the app continues.
<!-- JOINER: askplan:end -->

## Glossary

- AI model: the app's answer tool. It does not receive the database password.
- Build: read the selected tables and prepare their information for questions.
- Column: one kind of information in a table, such as a date or amount.
- Confirm: approve a proposal after checking it.
- Figure: a named number the app can answer questions about.
- Link: a checked way for the app to match rows in two tables.
- Period: the dates covered by a figure.
- Proposal: a suggested meaning or link that an administrator must review.
- Reading: information the app has read from a connected source.
- Refresh: check a source again and update the app's data.
- Role: a named group of user rights.
- Rights: which data a person may ask the app about.
- Source: a connected database that the app can read.
- Table: a named group of rows in a database.
- Update: read the selected data again, at the set daily time or when an administrator selects “Update now”.

## When something does not work

- “The table list could not be read. Check the connection and try again.” The app could not get the table names. Open Data sources, check the saved connection, select “Test and save”, then select Search again.
- “The database name or user name and password were not accepted.” The saved sign-in details do not work. Check them with your database administrator, then select “Test and save”.
- “The server could not be reached. Check its name, port and network access.” The app cannot reach the database. Check those details with IT, then select “Test and save”.
- “The server certificate could not be trusted. Ask IT for the correct certificate file.” The app could not check the database's identity. Ask IT for the right certificate, then select “Test and save”.
- “This account may change data. The connection was refused; ask for a read-only account.” The account has more access than this app allows. Ask your database administrator for a read-only account, then select “Test and save”.
- “The build did not finish.” A read or check failed. Read the build status, check the connection and chosen tables, then select “Build the knowledge layer” again.
- “A build is already running.” Another build is in progress. Wait for its status to change before starting another build.
- “The proposal changed meanwhile, so nothing was confirmed. Open the page again and check the new proposal.” The data changed while the page was open. Open Confirm data, review the new proposal, then select “Confirm this proposal” if it is right.
- “An update is already running. Wait for it to finish.” Another update is in progress. Wait for the current update; Daily update shows its result when it is done.
- “The last update did not finish.” Read the reason on Daily update. Check the database connection, or open Confirm data if a table or column changed. Then select “Update now” when the problem is fixed.
- “No data source connected.” Open Data sources, add and test a database connection, choose tables, and build the knowledge layer.
- “No data source is connected yet, so there is nothing to give rights to.” Connect and build a data source before setting table rights. Open Data sources to begin.
- “Some details are missing or not allowed. Check the form and try again.” A user or role form is incomplete or uses a name the app cannot accept. Correct the fields and submit the form again.
- “This change was not made. The user may not exist, the password may be too short, or it would block the last administrator.” Check the user name and password, and keep at least one administrator active. Submit the change again after fixing the form.
- “Only an administrator can open this page.” Ask an administrator to check your account and rights.

<!-- JOINER: app-update2:start -->
Coming later: the app will support an hourly update as well as the daily update described above.
<!-- JOINER: app-update2:end -->
