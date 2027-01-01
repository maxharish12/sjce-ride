# SJCE Ride

[Open student, teacher and driver portal](https://sjce-ride.vercel.app/) · [Open admin portal](https://sjce-ride.vercel.app/admin)

SJCE Ride helps students and teachers track their college bus and request a pickup at their assigned stop. Drivers see who is waiting. The transport office can monitor the fleet, respond to complaints and coordinate help during a delay or emergency.

## Bus 2.0

The links above open production. This branch has a separate preview. Use synthetic data for testing and keep real transport records in the college environment.

| Role | Where to look |
| --- | --- |
| Students and teachers | Home includes the route, reminders, walking time, bay map and service calendar. Open **Bus pass** to show your photo and ID, assigned bus, route, stop, validity, live IST clock and any approved late entry. Staff can check it visually. |
| Drivers | Ride retains the current trip and check-ins. Profile retains language and sound. The [Android driver build](mobile/README.md) adds optional background GPS. |
| Transport office | Dashboard includes calendar, allocation, passes, late arrival review and monthly CSV exports. See [office setup](admin_portal/README.md). |

### Daily journeys

- The calendar switches the default direction halfway between the scheduled departures in Indian Standard Time. An exam timetable changes that switch point. A manual choice lasts through the current timetable window. Holidays close pickup and trip starts.
- **Hold My Place** records a pickup request. The driver notification appears when the request joins a trip. A rider may check in before the driver starts. Check-in and boarding are separate, and requests do not reserve seats.
- **Ride** uses the bus plan. Drivers without a planned route must choose one before starting. The route selector still supports combined routes.
- **Bus allocation** flags demand at 90% of planned capacity. Before departure it compares requests with median confirmed boardings on the same weekday over the last four weeks, using history only after two completed runs. A spare is a recommendation for office review. No reassignment is automatic.
- **Monthly report** and its CSV include measured punctuality, route delays, missed pickups, crowding reports, first emergency response time and estimated daily utilisation. Capacity comes from current plans. Walk-on riders without a confirmed boarding are excluded.
- Choose Tamil on registration or from Profile. Operator-written notices and unlisted place names retain their original spelling. Voice playback depends on the device.

Teachers can select **Change stop** on Home or Support and choose a route, stop and dates. A change starting today opens the updated bus pass immediately. Future changes take effect on the selected start date. The office gets a **Teacher stop update** in Notifications and Queries, with no action required. Another change before the period ends requires super administrator approval. The current pass stays valid while a request is pending. An approved exception overrides the previous stop only on its approved dates. Cancel any outstanding pickup before changing today's stop.

Students can open **Trip change** on Home or Support, choose a route and a stop on that route, set the inclusive dates and enter a reason. A super administrator reviews the dates, destination and reason in **Queries & Complaints**. The bus pass shows the approved route, stop and date range during the change. The reason stays off the pass. Both trips use the approved stop through the last selected date (IST), then the regular stop returns automatically. Use enrolled accounts in the same workspace for this flow. Practice trips are isolated from the office.

The two portals share [campus rules](student_teacher_driver/campus.py). New tables are created at startup in SQLite and PostgreSQL. Take a backup before upgrading a real database. Preview office and practice data have separate Bus 2.0 storage paths.

## Where to find the code

| Portal | Screens and styles | Backend |
| --- | --- | --- |
| [**Student, teacher and driver**](student_teacher_driver/) | [Sign-in](student_teacher_driver/frontend/views/login.html) · [Rider home](student_teacher_driver/frontend/views/home.html) · [Driver home](student_teacher_driver/frontend/views/driver.html) · [JavaScript](student_teacher_driver/frontend/app.js) · [CSS](student_teacher_driver/frontend/app.css) | [ride.py](student_teacher_driver/ride.py) |
| [**Admin**](admin_portal/) | [Sign-in and dashboard](admin_portal/frontend/admin.html) · [JavaScript](admin_portal/frontend/admin.js) · [CSS](admin_portal/frontend/admin.css) | [admin.py](admin_portal/admin.py) |

Each portal folder has a screen-by-screen guide. Students and teachers share the rider screens. Driver screens live in the same folder. The admin portal has its own interface and permissions.

### Shared files

| If you want to… | Open |
| --- | --- |
| Add buses, routes, stops or schedules | [Manage transport](admin_portal/README.md) |
| Check how trips, pickup requests and reports are stored | [shared/schema.sql](shared/schema.sql) |
| Find fonts, images and maps | [shared/assets](shared/assets/) |
| Trace sign-in or an API request | [server.py](server.py) |
| Manage accounts and access | [manage.py](manage.py) · [Setup guide](shared/README.md) |
| Check the Vercel build and hosted API | [vercel.json](vercel.json) · [api/index.py](api/index.py) |
| Run or update tests | [tests](tests/) |

## First use

The [transport office](https://sjce-ride.vercel.app/admin) has one administrator. Enter the assigned admin ID, college email, password and current six-digit authenticator code. The production website does not accept administrator registration. See the [administrator guide](admin_portal/README.md).

Students, teachers and drivers use the [main sign-in page](https://sjce-ride.vercel.app/). All four portals share the same transport records.

## Run locally

Set up a separate local setup key using the [server guide](shared/README.md). Use Python 3.11 or newer with OpenSSL support. Install the portal dependencies with `python -m pip install -r requirements.txt` for passes, photos, push delivery and database support. For PostgreSQL, follow the [Supabase guide](SUPABASE_SETUP.md). Run from the repository root.

| Platform | Start the server |
| --- | --- |
| Windows | Double-click [Start-Windows.bat](Start-Windows.bat) or run `py -3 server.py --open` |
| macOS or Linux | Run `sh start.sh` or `python3 server.py --open` |

Open [student, teacher and driver sign-in](http://127.0.0.1:8765/) or [admin sign-in](http://127.0.0.1:8765/admin). Both use the same database, which defaults to local SQLite. Press Ctrl+C to stop the server.

Open [backend health](http://127.0.0.1:8765/api/health) to check that the local server can read its database. The portals send JSON objects to `POST /api/<action>`. For example, `POST /api/config` with `{}` returns the active mode. Sign-in returns a token that the portals send as `Authorization: Bearer <token>` for trip and office operations.

Run the automated tests with `python -m unittest -v`. The tests use isolated databases. For an optional four-role browser test with a local database, install Playwright and Chromium and run `python -m tests.browser_smoke`. Set `RIDE_TEST_CHROMIUM` to your executable if needed.

## Guides

- [Rider and driver screens, account activation, pickups and GPS](student_teacher_driver/README.md)
- [Admin screens, permissions and incident handling](admin_portal/README.md)
- [Database setup, private accounts and deployment](shared/README.md)

## College routes and tracking

Open **Bus routes & timings** on the sign-in screen or below the rider's map. The [2025–26 catalogue](shared/assets/sjce-routes.json) comes from the Department of Transport's four-page *Bus Route & Timings Schedules 2025-26*. Times are morning IST. The public map shows approximate routes and no vehicles. Signed-in riders see their assigned trip, drivers share GPS during a trip, and authorised fleet staff see active buses. The rider screen refreshes every three seconds and removes a vehicle when its fix is older than 45 seconds. Tap the location control to follow a bus and drag to stop following.

- The 57 routes with boarding points are available to the transport office, drivers and trip-change requests. E52, E78, E79, E80 and E95 have only a starting point. They appear in search until the office supplies a timetable.
- Confirm E11 at Jai Nagar and E42 at Karumpakkam. Their times run backwards in the PDF. The directory flags the printed values and the rider dashboard omits those times. E46 has no published campus time. E47 lists campus twice and displays it once.
- The timetable is a read-only overlay. Office routes and saved stop coordinates take priority. No bus, driver, rider or return time is inferred. Dated service overrides take priority over the published times.
- The PDF provides no coordinates or actual driven paths. Pins are approximate locality or landmark matches. Drivers should confirm arrivals while parked. Approximate pins do not trigger automatic arrival. Road lines are estimated morning driving paths, reversed for return previews. Dashes indicate stop order when a road path is unavailable. Verify stop pins and times with transport before operational use.
- Map sources include [UngalSoththu / ChennaiGTFS](https://github.com/ungalsoththu/ChennaiGTFS) for local stop references, [OSRM](https://project-osrm.org/) for driving estimates and [OpenFreeMap](https://openfreemap.org/) / OpenMapTiles for regional tiles. Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Derived geographic data is available here under [ODbL](https://opendatacommons.org/licenses/odbl/). Build paths using [build_schedule_paths.py](shared/build_schedule_paths.py). Regional fallback tiles use the existing campus renderer at zoom 9, x 369–370, y 236–238.
