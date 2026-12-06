DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['app_rw','detector_rw','analyzer_ro','admin_ro','catalog_ro','create_api'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE 'DROP OWNED BY ' || quote_ident(r);
      EXECUTE 'DROP ROLE ' || quote_ident(r);
    END IF;
  END LOOP;
END $$;
