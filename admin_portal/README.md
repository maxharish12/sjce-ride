# Admin portal

[Open the admin portal](https://sjce-ride.vercel.app/admin) · [Project guide](../README.md) · [Student, teacher and driver code](../student_teacher_driver/)

## Find a screen

The six office screens share one HTML page. The navigation changes the active view in JavaScript.

| Task | Source |
| --- | --- |
| Edit sign-in, sidebar and page layout | [admin.html](frontend/admin.html) |
| Change fonts, colours or responsive layouts | [admin.css](frontend/admin.css) |
| Edit a dashboard or action | [admin.js](frontend/admin.js) — `dashboard()`, `fleet()`, `queries()`, `emergency()`, `delays()` and `review()` |
| Change office permissions, approvals or incident handling | [admin.py](admin.py) |
| Check permissions, notifications and handovers | [Admin tests](../tests/test_admin.py) |
| Provision an administrator | [Server setup](../shared/README.md) · [Account commands](../manage.py) |

## Administrator sign-in

The public deployment uses one pre-provisioned transport administrator. Open [/admin](https://sjce-ride.vercel.app/admin), enter the admin ID, college email, password and the six-digit time-based code from the enrolled authenticator. Wait for a new code if the last one was already used. Production setup is closed. Keep passwords and authenticator keys out of source control.

For isolated development, use the [local setup guide](../shared/README.md). The production permissions are documented in [the Supabase guide](../SUPABASE_SETUP.md).

## Manage transport

- **Add route** accepts an ordered pickup list with one stop per line in the format `Stop name | latitude | longitude`. End each list at the same campus. The first route sets the college and home departure times for the fleet. Reuse saved stops for overlapping routes.
- **Add bus** records a unique bus number and registration plate.
- **Add account** assigns a student or teacher to a route and pickup stop, or assigns a driver to a bus. Verify each person first. Use a register number, teacher ID or ten-digit driver phone number.
- Give the activation link privately to its intended recipient. It expires after 24 hours or one use. **Reissue activation link** invalidates any previous unused invitation.
- **Disable account** ends sessions and cancels outstanding pickups for the selected person. Complete or transfer a driver's active assignment before disabling access.

## Dashboard

- **Dashboard** shows active buses, GPS availability, pickups by route and stop, open tickets, incidents and pending applications. Counts come from this workspace. Assigned riders and hold confirmations cannot establish total bus occupancy.
- **Bus routes & timings** opens the same published morning timetable as the rider portals. Search by stop or code to see the boarding order, times and approximate route map. Use a timetable link in a live bus’s details to open a specific route.
- **Live Fleet Tracking** plots driver GPS updates up to 45 seconds old. Search the trip list, inspect a route and post announcements to that trip's driver and assigned riders.
- **Queries & Complaints** handles safety reviews, private responses, staff notes and resolutions. Filter by **Stop change** to see the requested route, stop, dates and duration. A super administrator can approve the exact request or decline it with a reason. A teacher’s first change appears under **Teacher stop update** and in Notifications. It needs no approval. Further changes during that period appear under **Stop change** for review. Same-day changes require the rider to clear any pending pickup. For students, both routes must also be idle. Future changes can be approved in advance. The regular stop resumes after the last day in India time. Older undated tickets retain the permanent reassignment flow.
- **Emergency Center** records acknowledgement, assistance, a replacement reservation and a confirmed handover. A dispatch sends an in-app request. Staff must coordinate the physical handover before confirming the change of bus and driver. Closing the incident requires a passenger safety confirmation. This app does not contact emergency services.
- **Delayed Buses** shows reported delays, optional duration in minutes, route history and rider updates. Timings are reported estimates. The app does not infer lateness from missing GPS fixes.

The dashboard refreshes every five seconds while visible and pauses during edits. The administrator has access to all sections, including the security log and stop change approvals.

## Office API

The [server](../server.py) checks the session and passes authorised operations to [admin.py](admin.py). All operations use JSON over POST.

| Endpoint | Purpose |
| --- | --- |
| `/api/admin-state` | Load records visible to the current office role |
| `/api/admin-case` | Update a ticket, delay or emergency and record the action |
| `/api/admin-account` | Approve or reject an application |
| `/api/admin-announce` | Send a message to a trip’s driver and assigned riders |
| `/api/admin-route`, `/api/admin-bus` | Add transport records |
| `/api/admin-enrol`, `/api/admin-reissue`, `/api/admin-disable` | Manage account access |

## Bus 2.0 dashboard

Super administrators and transport managers can open the following controls.

- **College calendar** sets regular departure, reporting and return times. Date overrides handle exams, working Saturdays, holidays or half days. Closing service cancels outstanding holds for that date. Active trips block same-day timetable edits.
- **Bus allocation** stores the planned route, permitted capacity, bay and optional coordinates. Spare bus suggestions consider current claims, replacement reservations and available drivers. The office decides which assignments to make. No trip is reassigned automatically.
- **Bus passes** lets super administrators update a rider’s official portrait, department, year or designation and validity date. Passes without an expiry date follow active transport enrolment. Use **Suspend pass** or **Lift suspension** to change pass status independently of account access. Renewal changes the date and leaves a suspension in place. Staff inspect the pass visually. Opening a pass does not record attendance or boarding.
- **Late arrivals** records the scheduled deadline at trip start and campus arrival when the driver or GPS marks the final stop. A delay of at least one full minute enters review. Verify the arrival and boarding records before approval. Only confirmed boardings receive a same-day record. A pickup request alone does not qualify.
- **Monthly report** includes recorded arrivals, request demand by route and direction, confirmed boardings by bus and incident resolution counts. Use Download CSV for spreadsheets. Current capacity is provided for reference.
- Three distinct overcrowding reporters on one trip flag the related cases as urgent. The rider-facing incident timeline excludes private staff notes. Dispatch can include an estimated arrival. Only confirmed transfers appear as completed handovers.
