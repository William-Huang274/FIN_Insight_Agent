-- Synthetic PostgreSQL CTEs. They shadow production tables without any writes.
WITH resource_organization(id,name) AS (VALUES (1,'org')),
organization_project(id,organization_id,name,description,archived,revision,created_at,updated_at)
 AS (VALUES (1,1,'project','',false,1,1,1)),
organization_member(organization_id,subject,active,role) AS
 (VALUES (1,'viewer',true,'member'),(1,'admin',true,'admin'),(1,'revoked',false,'admin'),(1,'outside',true,'member')),
organization_project_member(project_id,subject,role) AS
 (VALUES (1,'viewer','reader'),(1,'revoked','reader')),
resource_space(id,organization_id,kind,principal) AS
 (VALUES (1,1,'team',NULL::text),(2,1,'team',NULL),(3,1,'personal','viewer')),
space_member(space_id,subject) AS (VALUES (1,'viewer'),(1,'outside')),
resource_rows(id,space_id,active,revision,binding) AS
 (SELECT i,CASE i WHEN 4 THEN 2 WHEN 5 THEN 3 ELSE 1 END,i<>2,1,'{"version":1}'::jsonb
  FROM generate_series(1,5) i),
organization_project_resource(project_id,resource_id) AS (VALUES (1,1),(1,2),(1,4),(1,5)),
organization_research_draft(id,project_id) AS (SELECT i,1 FROM generate_series(1,12) i),
input_rows(draft_id,resource_id,space_id,resource_revision,binding) AS (
 -- Drafts 1, 2 and 3 each have one matching source subject to space access.
 SELECT * FROM (VALUES
  (1,1,1,1,'{"version":1.0}'::jsonb),(2,4,2,1,'{"version":1}'),(3,5,3,1,'{"version":1}'),
  (4,2,1,1,'{"version":1}'),(5,3,1,1,'{"version":1}'),(6,99,1,1,'{"version":1}'),
  (7,1,2,1,'{"version":1}'),(8,1,1,2,'{"version":1}'),(9,1,1,1,'{"version":2}'),
  (10,1,1,1,NULL),(11,4,2,1,'{"version":1}')) v
 UNION ALL
 -- One valid row cannot rescue an invalid second input. Draft 12 has none.
 SELECT i,1,1,1,'{"version":1}'::jsonb FROM generate_series(4,11) i
),
space_resource AS (SELECT *,sha256(jsonb_send(binding)) AS binding_fingerprint FROM resource_rows),
organization_research_input AS (SELECT *,sha256(jsonb_send(binding)) AS binding_fingerprint FROM input_rows),
