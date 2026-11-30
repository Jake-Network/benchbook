-- Oracle 'environment': the run's environment spoiled the measurement (the machine slept, a usage limit, a network
-- error), as opposed to an evaluator bug. Since a same-seed run of an invalidated experiment is recorded as its repeat,
-- the cause decides what measuring it again means, so the decision records it. It only invalidates experiments: it
-- judges a run, never a claim, and the verified CHECK (non-LLM oracles) keeps it out of 'verified' as well.
SET search_path = benchbook;

ALTER TABLE decisions DROP CONSTRAINT decisions_oracle_check;
ALTER TABLE decisions ADD CONSTRAINT decisions_oracle_check CHECK (oracle IN
  ('metric','rerun','pytest','lean','human','llm_judge','none','environment'));
ALTER TABLE decisions ADD CONSTRAINT decisions_environment_check CHECK
  (oracle <> 'environment' OR target_type = 'experiment');
