SET search_path = benchbook;

-- A verified decision by oracle rerun also rests on the runs its baseline came from (rerun_check.baseline_runs, written
-- by the SDK since this revision): invalidating any of them flags the claim evidence_invalidated, as invalidating all
-- of its evidence does, so it leaves v_partition_best until a lead decides again (DECISIONS.md, "Rerun rule").
CREATE OR REPLACE VIEW v_claim_status AS
WITH last_dec AS (
  SELECT DISTINCT ON (project_id, target_id) project_id, target_id, new_status, oracle, decided_by,
         created_at, evidence_ids, oracle_detail
  FROM decisions WHERE target_type = 'claim'
  ORDER BY project_id, target_id, created_at DESC, id DESC
), inval AS (
  SELECT DISTINCT project_id, target_id AS id FROM decisions WHERE new_status = 'invalidated'
), ev AS (
  SELECT l.project_id, l.dst_id AS claim_id, l.relation,
         (l.src_type = 'experiment' AND i.id IS NOT NULL) AS invalid,
         coalesce(e.author, c.author, s.author, l.author) AS src_author
  FROM links l
  LEFT JOIN inval i ON i.project_id = l.project_id AND i.id = l.src_id
  LEFT JOIN experiments e ON l.src_type = 'experiment' AND e.project_id = l.project_id AND e.id = l.src_id
  LEFT JOIN claims c ON l.src_type = 'claim' AND c.project_id = l.project_id AND c.id = l.src_id
  LEFT JOIN sources s ON l.src_type = 'source' AND s.project_id = l.project_id AND s.id = l.src_id
  WHERE l.dst_type = 'claim' AND l.relation IN ('supports','refutes')
)
SELECT c.project_id, c.id, c.kind, c.statement, c.tags, c.author, c.task_id, c.created_at,
       coalesce(d.new_status, 'proposed') AS status,
       d.oracle AS last_oracle, d.decided_by AS last_decided_by, d.created_at AS decided_at,
       (SELECT count(*) FROM ev WHERE project_id = c.project_id AND claim_id = c.id
                               AND relation = 'supports' AND NOT invalid)::int AS n_support,
       (SELECT count(*) FROM ev WHERE project_id = c.project_id AND claim_id = c.id
                               AND relation = 'refutes' AND NOT invalid)::int AS n_refute,
       (SELECT count(DISTINCT src_author) FROM ev WHERE project_id = c.project_id AND claim_id = c.id
                                              AND relation = 'supports' AND NOT invalid)::int AS n_support_authors,
       CASE WHEN cardinality(d.evidence_ids) > 0 THEN
         NOT EXISTS (SELECT 1 FROM unnest(d.evidence_ids) AS evidence(id)
                     LEFT JOIN inval i ON i.project_id = c.project_id AND i.id = evidence.id WHERE i.id IS NULL)
       ELSE
         EXISTS (SELECT 1 FROM ev WHERE project_id = c.project_id AND claim_id = c.id
                                  AND relation = 'supports' AND invalid)
         AND NOT EXISTS (SELECT 1 FROM ev WHERE project_id = c.project_id AND claim_id = c.id
                                          AND relation = 'supports' AND NOT invalid)
       END
       OR (d.new_status = 'verified' AND d.oracle = 'rerun' AND EXISTS (
             SELECT 1 FROM jsonb_array_elements(
                      CASE WHEN jsonb_typeof(d.oracle_detail #> '{rerun_check,baseline_runs}') = 'array'
                           THEN d.oracle_detail #> '{rerun_check,baseline_runs}' ELSE '[]'::jsonb END) AS base(run)
             JOIN inval i ON i.project_id = c.project_id AND i.id::text = lower(base.run #>> '{}')
             WHERE jsonb_typeof(base.run) = 'string'))
       AS evidence_invalidated
FROM claims c LEFT JOIN last_dec d ON d.project_id = c.project_id AND d.target_id = c.id;
