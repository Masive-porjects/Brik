-- Synthetic user/track/master rows whose masters.status is NULL, to observe
-- whether re-running migration 20261005220000 rewrites existing data.
insert into auth.users (id) values ('00000000-0000-4000-8000-00000000c001');
insert into public.tracks (id, user_id, status)
values ('00000000-0000-4000-8000-00000000c101', '00000000-0000-4000-8000-00000000c001', 'error');
insert into public.masters (id, track_id, user_id, storage_path, file_size_bytes, status)
values
  ('00000000-0000-4000-8000-00000000c201', '00000000-0000-4000-8000-00000000c101',
   '00000000-0000-4000-8000-00000000c001', 'p12c/synthetic-null-status.wav', 1, null),
  ('00000000-0000-4000-8000-00000000c202', '00000000-0000-4000-8000-00000000c101',
   '00000000-0000-4000-8000-00000000c001', 'p12c/synthetic-error-status.wav', 1, 'error');
