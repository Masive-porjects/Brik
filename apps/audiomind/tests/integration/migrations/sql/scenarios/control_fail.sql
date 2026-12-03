-- Scenario F: a controlled failure placed BETWEEN repository migrations by the
-- runner. It is not part of any migration and never edits one.
do $$
begin
    raise exception 'P12C controlled intermediate failure' using errcode = 'P0001';
end
$$;
