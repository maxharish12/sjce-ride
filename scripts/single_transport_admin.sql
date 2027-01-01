-- One-time migration for the existing restricted production and preview roles.
-- Credentials and enrollment are provisioned separately by the database owner.
SET LOCAL search_path = sjce_ride, pg_catalog;

CREATE UNIQUE INDEX one_transport_admin_user ON users (role) WHERE role = 'admin';
CREATE UNIQUE INDEX one_transport_admin ON administrators ((1));
ALTER TABLE administrators ADD CONSTRAINT office_scope
  CHECK (scope = 'Super Administrator' AND secret IS NOT NULL);

-- The protected preview shares the fleet but must never impersonate the office.
REVOKE ALL ON administrators FROM sjce_preview_app;
DROP POLICY preview_backend ON administrators;
CREATE POLICY preview_non_admin ON users AS RESTRICTIVE FOR ALL TO sjce_preview_app
  USING (role <> 'admin') WITH CHECK (role <> 'admin');
CREATE POLICY preview_non_admin ON sessions AS RESTRICTIVE FOR ALL TO sjce_preview_app
  USING (EXISTS (SELECT 1 FROM users u WHERE u.id = sessions.uid AND u.role <> 'admin'))
  WITH CHECK (EXISTS (SELECT 1 FROM users u WHERE u.id = sessions.uid AND u.role <> 'admin'));
CREATE POLICY preview_non_admin ON auth_attempts AS RESTRICTIVE FOR ALL TO sjce_preview_app
  USING (key NOT LIKE 'login:admin:%') WITH CHECK (key NOT LIKE 'login:admin:%');

-- Permit production authentication, TOTP replay prevention and session checks.
CREATE POLICY office_identity ON users FOR SELECT TO sjce_ride_web
  USING (role='admin' AND active=1);
CREATE POLICY office_login ON auth_attempts FOR ALL TO sjce_ride_web
  USING (key LIKE 'login:admin:%') WITH CHECK (key LIKE 'login:admin:%');
GRANT SELECT, UPDATE (last_code) ON administrators TO sjce_ride_web;
CREATE POLICY office_verify ON administrators FOR SELECT TO sjce_ride_web
  USING (EXISTS (SELECT 1 FROM users u WHERE u.id=administrators.uid AND u.role='admin' AND u.active=1));
CREATE POLICY office_consume_code ON administrators FOR UPDATE TO sjce_ride_web
  USING (scope='Super Administrator') WITH CHECK (scope='Super Administrator');

-- Existing application checks validate the session and office role before setting
-- the transaction-local marker. Preserve the original rider and driver policies.
GRANT INSERT ON office_log TO sjce_ride_web;
GRANT UPDATE (backup,replacement,minutes,verified_by,verified_at,status,revision) ON case_state TO sjce_ride_web;
GRANT UPDATE (decision) ON stop_changes TO sjce_ride_web;
GRANT UPDATE (approved,reason) ON late_runs TO sjce_ride_web;
GRANT INSERT, UPDATE ON transport_network, bus_plans, pass_profiles TO sjce_ride_web;
GRANT INSERT, DELETE ON pass_suspensions TO sjce_ride_web;
GRANT INSERT, UPDATE, DELETE ON service_days TO sjce_ride_web;
-- Riders already update case urgency and drivers record actual arrival times.
-- Only the additional office columns require a verified office session.
CREATE FUNCTION sjce_ride.guard_office_fields() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog AS $guard$
BEGIN
  IF current_user='sjce_ride_web' AND
     current_setting('sjce.office',true) IS DISTINCT FROM 'verified' THEN
    RAISE EXCEPTION 'Office access required' USING ERRCODE='42501';
  END IF;
  RETURN NEW;
END
$guard$;
REVOKE ALL ON FUNCTION sjce_ride.guard_office_fields() FROM PUBLIC;
CREATE TRIGGER guard_case_update BEFORE UPDATE OF
  backup,replacement,minutes,verified_by,verified_at,status,revision ON case_state
  FOR EACH ROW EXECUTE FUNCTION sjce_ride.guard_office_fields();
CREATE TRIGGER guard_late_review BEFORE UPDATE OF approved,reason ON late_runs
  FOR EACH ROW EXECUTE FUNCTION sjce_ride.guard_office_fields();

DO $office$
DECLARE
  op record;
BEGIN
  FOR op IN SELECT * FROM (VALUES
    ('office_log','INSERT'), ('stop_changes','UPDATE'),
    ('transport_network','INSERT'), ('transport_network','UPDATE'),
    ('bus_plans','INSERT'), ('bus_plans','UPDATE'), ('pass_profiles','INSERT'),
    ('pass_profiles','UPDATE'), ('pass_suspensions','INSERT'), ('pass_suspensions','DELETE'),
    ('service_days','INSERT'), ('service_days','UPDATE'), ('service_days','DELETE')
  ) AS actions(tbl, verb) LOOP
    EXECUTE format(
      'CREATE POLICY %I ON sjce_ride.%I AS RESTRICTIVE FOR %s TO sjce_ride_web %s (current_setting(''sjce.office'',true) = ''verified'')',
      'office_' || lower(op.verb), op.tbl, op.verb,
      CASE WHEN op.verb='INSERT' THEN 'WITH CHECK' ELSE 'USING' END
    );
  END LOOP;
END
$office$;
