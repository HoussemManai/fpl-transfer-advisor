-- Fixture difficulty per team for the next 6 gameweeks (for the fixture heatmap).
-- difficulty > 1: harder than an average match (strong attack and/or tight defence opponent).
with next6 as (
    select gw from {{ source('silver', 'gameweeks') }} where deadline_time > now() order by gw limit 6
),
fx as (
    select gw, home_team_code as team_code, away_team_code as opponent_code, true as is_home from {{ source('silver', 'fixtures') }}
    union all
    select gw, away_team_code, home_team_code, false from {{ source('silver', 'fixtures') }}
),
league as (select avg(xg_for_per_match) as avg_xg from {{ ref('int_team_strength') }})
select
    fx.gw, t.short_name as team, fx.team_code, o.short_name as opponent, fx.is_home,
    round(((s.xg_for_per_match / nullif(l.avg_xg, 0) + l.avg_xg / nullif(s.xg_against_per_match, 0)) / 2
           * case when fx.is_home then 1 / {{ var('home_factor') }} else {{ var('home_factor') }} end)::numeric, 2)
        as difficulty
from fx
join next6 n on n.gw = fx.gw
join {{ source('silver', 'teams') }} t on t.code = fx.team_code
join {{ source('silver', 'teams') }} o on o.code = fx.opponent_code
join {{ ref('int_team_strength') }} s on s.team_code = fx.opponent_code
cross join league l
