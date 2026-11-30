-- Recency-weighted form per player: every finished gameweek counts, recent ones more.
-- weight = 0.5 ^ ((last gameweek - gameweek) / half-life)
with last as (
    select distinct last_completed_gw from {{ ref('stg_gameweek_window') }}
),
pg as (
    select
        f.*,
        power(0.5, (l.last_completed_gw - f.gw)::numeric / {{ var('half_life_gws') }}) as w,
        l.last_completed_gw,
        (f.minutes > 0 and f.defensive_contribution >= r.defcon_threshold) as defcon_hit
    from {{ ref('fct_player_gameweek') }} f
    cross join last l
    join {{ ref('scoring_rules') }} r on r.position = f.position
    where f.gw <= l.last_completed_gw
),
agg as (
    select
        player_id,
        max(last_completed_gw) as last_completed_gw,
        sum(w)                                   as w_total,
        sum(w * minutes)                         as w_minutes,
        sum(w * (minutes > 0)::int)              as w_played,
        sum(w * defcon_hit::int)                 as w_defcon_hits,
        sum(w * expected_goals)                  as w_xg,
        sum(w * expected_assists)                as w_xa,
        sum(w * expected_goals_conceded)         as w_xgc,
        sum(w * saves)                           as w_saves,
        sum(w * bonus)                           as w_bonus,
        sum(w * yellow_cards)                    as w_yellow,
        sum(w * red_cards)                       as w_red,
        -- shown to managers next to the projection (survey: recent points are checked by 5 of 8)
        sum(event_points) filter (where gw > last_completed_gw - 3)              as points_last_3,
        sum(minutes)      filter (where gw > last_completed_gw - 3)              as minutes_last_3,
        sum(minutes)      filter (where gw between last_completed_gw - 5 and last_completed_gw - 3) as minutes_prev_3
    from pg
    group by player_id
)
select
    player_id,
    last_completed_gw,
    least(90, w_minutes / nullif(w_total, 0))                    as expected_minutes,
    case when w_minutes > 0 then w_xg     / w_minutes * 90 else 0 end as xg_per90,
    case when w_minutes > 0 then w_xa     / w_minutes * 90 else 0 end as xa_per90,
    case when w_minutes > 0 then w_xgc    / w_minutes * 90 else 0 end as xgc_per90,
    case when w_minutes > 0 then w_saves  / w_minutes * 90 else 0 end as saves_per90,
    case when w_minutes > 0 then w_bonus  / w_minutes * 90 else 0 end as bonus_per90,
    case when w_minutes > 0 then w_yellow / w_minutes * 90 else 0 end as yellow_per90,
    case when w_minutes > 0 then w_red    / w_minutes * 90 else 0 end as red_per90,
    coalesce(w_defcon_hits / nullif(w_played, 0), 0)            as defcon_hit_rate,
    coalesce(points_last_3, 0)  as points_last_3,
    coalesce(minutes_last_3, 0) as minutes_last_3,
    coalesce(minutes_prev_3, 0) as minutes_prev_3
from agg
