-- Additional ceilings and account preferences. Neither table grants money.
-- Run once as the schema administrator in the existing dispatch database.
CREATE TABLE IF NOT EXISTS public.fin_model_control (
    owner_id text NOT NULL,
    budget_id text NOT NULL,
    scope text NOT NULL CHECK (scope IN ('pool','member','thread','default')),
    target text NOT NULL CHECK (length(target)>0),
    revision bigint NOT NULL CHECK (revision>0),
    limit_micros bigint CHECK (limit_micros>=0),
    model text,
    actor text NOT NULL CHECK (length(actor)>0),
    changed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id,budget_id,scope,target,revision),
    FOREIGN KEY (owner_id,budget_id) REFERENCES public.fin_model_budget,
    CHECK ((scope='default' AND limit_micros IS NULL) OR (scope<>'default' AND model IS NULL))
);
ALTER TABLE public.fin_model_control ADD COLUMN IF NOT EXISTS reasoning_effort text;
REVOKE ALL ON public.fin_model_control FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='fin_model_worker') THEN
        GRANT SELECT,INSERT ON public.fin_model_control TO fin_model_worker;
    END IF;
END
$grant$;
