-- Which gameweeks the projections are for, and which gameweeks feed the form.
--   upcoming: the next N gameweeks whose deadline has not passed yet
--   form:     only gameweeks FPL has marked finished (a half-played gameweek would distort it)
with last as (
    select max(gw) as last_completed_gw
    from {{ source('silver', 'gameweeks') }}
    where finished
),
upcoming as (
    select gw, deadline_time, row_number() over (order by gw) as horizon_index
    from {{ source('silver', 'gameweeks') }}
    where deadline_time > now()
)
select u.gw, u.deadline_time, u.horizon_index, l.last_completed_gw
from upcoming u
cross join last l
where u.horizon_index <= {{ var('horizon_gws') }}
