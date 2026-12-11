-- One line per finished gameweek: our projections against FPL's own forecast, on the projections
-- made before the deadline. Two groups: every player, and the players who actually played
-- (most players score 0 and are easy to predict, so "played" is the harder, fairer test).
-- mae = mean absolute error in points (lower is better); corr = correlation with the real points (higher is better)
with scored as (
    select * from {{ ref('mart_prediction_accuracy') }} where made_before_deadline and fpl is not null
)
select
    target_gw,
    grp                                                   as players,
    count(*)                                              as n,
    round(avg(error_ours), 2)                             as mae_ours,
    round(avg(error_fpl), 2)                              as mae_fpl,
    round(corr(ours, actual)::numeric, 3)                 as corr_ours,
    round(corr(fpl, actual)::numeric, 3)                  as corr_fpl,
    round(avg(ours), 2)                                   as mean_ours,
    round(avg(fpl), 2)                                    as mean_fpl,
    round(avg(actual), 2)                                 as mean_actual
from (
    select *, 'all players' as grp from scored
    union all
    select *, 'played' as grp from scored where minutes_played > 0
) t
group by target_gw, grp
