-- Install as the native graph schema owner in the graph database.
-- The installer grants only EXECUTE to the configured internal workbench login.
CREATE FUNCTION public.finsight_workspace_versions_v1(reader text, wanted jsonb)
RETURNS TABLE(tid uuid, requested uuid, checkpoint_id uuid, stamp text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT a.tid, a.requested, c.checkpoint_id,
    md5(concat_ws('/', t.xmin::text, c.xmin::text, c.ctid::text, w.version))
  FROM jsonb_to_recordset(wanted) AS a(tid uuid, requested uuid)
  JOIN public.thread t ON t.thread_id=a.tid AND t.metadata->>'owner_id'=reader
  LEFT JOIN LATERAL (
    SELECT p.checkpoint_id,p.xmin,p.ctid FROM public.checkpoints p
    WHERE p.thread_id=a.tid AND p.checkpoint_ns=''
      AND (a.requested IS NULL OR p.checkpoint_id=a.requested)
    ORDER BY p.checkpoint_id DESC LIMIT 1
  ) c ON true
  LEFT JOIN LATERAL (
    SELECT string_agg(x.xmin::text || '/' || x.ctid::text, ',' ORDER BY x.ctid) version
    FROM public.checkpoint_writes x
    WHERE x.thread_id=a.tid AND x.checkpoint_ns='' AND x.checkpoint_id=c.checkpoint_id
  ) w ON true
  WHERE (t.status::text <> 'busy' OR a.requested IS NOT NULL)
    AND (a.requested IS NULL OR c.checkpoint_id IS NOT NULL)
$$;
REVOKE ALL ON FUNCTION public.finsight_workspace_versions_v1(text,jsonb) FROM PUBLIC;
