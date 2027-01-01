# PostgreSQL for SJCE Ride

The web server and Vercel API can use the same Supabase PostgreSQL database. Without a database URL, local installs use SQLite and the hosted app uses its existing private Blob snapshot. A configured PostgreSQL connection failure returns an error rather than switching databases.

## Public SJCE Ride deployment

The public Vercel project uses the existing private `sjce_ride` schema in **sjce ride data**.
Set `RIDE_PRODUCTION_DB_URL` only in the Production environment, as a sensitive server variable.
Use a dedicated runtime role and the Supabase transaction pooler. This mode skips schema
initialization, disables practice logins and first-admin setup, and checks the account and
transport tables on the health endpoint. The public app never provides a test OTP.

The protected integration deployment uses its own credential for the same records.
The [single administrator migration](scripts/single_transport_admin.sql) limits the production database to one office account. The preview shares rider and driver records, trips and routes. It cannot read the production administrator, authenticator key or office sessions. Do not run migrations or destructive
tests from the preview. Use a separate disposable database for automated integration tests.
Previous Blob snapshots remain separate. Switching back does not copy new changes into them.

## Choose the database

1. Install dependencies with `python -m pip install -r requirements.txt`. For local development, copy [.env.example](.env.example) to `.env`. Never commit the populated file.
2. Set `DATABASE_URL` or `SUPABASE_DB_URL` privately. For Vercel, use the Supabase transaction pooler connection string with TLS. The adapter disables automatic prepared statements for pooler compatibility.
3. Use a database role that can initialize and own the private `sjce_ride` schema. Keep this schema outside the Supabase Data API exposed schemas. The browser only calls SJCE Ride's authenticated server endpoints. Database credentials belong on the server.
4. Choose either a fresh installation or a migration before connecting users. The first server startup or hosted database request initializes the [schema](shared/schema.postgres.sql) under a transaction lock. Schema creation and the first migrated data copy use the same private namespace.

## Integration preview

Use the separate `sjce-ride-integeration` Vercel project for previews from the `integeration` branch. Set `RIDE_INTEGERATION_DB_URL` as a sensitive preview variable only. The preview expects a provisioned private `sjce_ride` schema, transport network and accounts. Its runtime role needs table data access and sequence usage, with no schema creation rights. The preview never runs schema initialization. Practice sign-in is disabled when this preview database is configured.

The protected preview shares the production accounts and transport network. To upgrade the original 16-table preview, run [the Bus 2.0 upgrade](scripts/upgrade_bus2_preview.sql) once in a transaction as the schema owner before deploying. It adds eight tables with row security and grants the existing preview role access. The preview health endpoint checks for an account and route configuration before reporting PostgreSQL ready. Other previews without this setting continue to use their isolated Blob store. Merging this code to main does not configure production. Keep the two runtime credentials separate and keep the preview access restricted.

### Testing registration

For the existing private preview, apply [the registration migration](scripts/signup_preview.sql) once as the schema owner. Use only synthetic, unclaimed roster records marked `test_only=1`. Provide the role, ID, name and a ten-digit fictional phone beginning with seven zeros. Riders need a route and stop already present in the network. Drivers use the phone as their ID and need an authorized bus.

Open **New user? Register** in the `integeration` preview. The screen displays a six-digit test code. It expires after five minutes or five failed attempts. A new request invalidates the previous code. After verification, choose Tamil or English to create a session. Registered IDs cannot be claimed again.

The simulated code does not verify phone ownership. Keep real phone numbers out of this preview. Production needs a trusted college roster and a real SMS verification provider before enabling self-registration.

## Fresh installation

Run `python server.py --open` after configuring a private `RIDE_SETUP_KEY` of at least 32 random characters. Set up the first administrator at [local setup](http://127.0.0.1:8765/admin#setup) and follow the [office guide](admin_portal/README.md). The database starts empty. Optional email registration requires the domain and SMTP settings in the [server guide](shared/README.md).

## Migrate SQLite records

The [migration tool](scripts/migrate_sqlite_to_postgres.py) expects a SQLite file. For an existing hosted installation, use a verified, decompressed export of the private college snapshot. A new local database will not contain hosted records. Store the file and backups outside the web roots.

1. Pause writes to the source during the final copy. Confirm the destination is a dedicated empty database.
2. Check the source and create a private backup. Change the path if you use a different database.

   ```sh
   python scripts/migrate_sqlite_to_postgres.py --sqlite data/college.sqlite3 --dry-run
   ```

3. With the destination URL configured in the migration environment, copy the data.

   ```sh
   python scripts/migrate_sqlite_to_postgres.py --sqlite data/college.sqlite3
   ```

4. Verify the counts and test a sign-in, a pickup, the fleet map and the Security Center before switching production traffic. The tool reads a consistent backup and checks foreign keys, row counts and generated IDs. It handles all 25 tables, including activation records, routes, lockouts and audit events. Older source tables can omit newly added columns. A nonempty target is refused by default. The optional `--allow-existing` skips conflicting rows and permits different counts. Use it only after reviewing conflicts.

## Vercel and rollback

Configure the database URL in the intended Vercel environment and redeploy after verification. [Vercel previews](shared/README.md#vercel-previews) without a dedicated database use isolated Blob storage. Production college requests use PostgreSQL when configured. The optional `RIDE_TRIAL` accounts still require a separate private Blob store token. Hosted `/api/health` identifies the configured backend. Confirm connectivity with an authenticated request.

Keep the source backup. To switch back, stop writes, reconcile any new PostgreSQL records, remove both database URL settings and restart or redeploy. Switching storage does not synchronize records. The commands `manage.py backup` and `verify-backup` are for SQLite files. Use PostgreSQL backup tools for PostgreSQL deployments.

## Tests

Run `python -m unittest -v` for ordinary tests. To include the migration and PostgreSQL workflow, set `TEST_DATABASE_URL` to a disposable empty PostgreSQL database. The test writes synthetic records and leaves them in that test database. Never point it at the college database.
